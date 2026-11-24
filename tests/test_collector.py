"""Collector behaviour under a fake clock: bursts, resume after crash, missed checkpoints, NFL polling."""

import asyncio
import copy
import datetime as dt
import json
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from earlyluck.collector import scheduler as sched
from earlyluck.collector.budget import Budget, BudgetExceeded
from earlyluck.collector.context import Ctx, PlannedGame
from earlyluck.collector.health import stale_games
from earlyluck.collector.nba_watcher import run_nba_game
from earlyluck.collector.nfl_poller import run_nfl_game
from earlyluck.collector.ratelimit import TokenBucket
from earlyluck.collector.state import load_state
from earlyluck.config import Config, load_config
from earlyluck.sources.league_schedule import LeagueGame
from earlyluck.sources.nba_live import Pbp, period_boundary
from earlyluck.sources.odds_base import OddsEvent

UTC = dt.UTC
TIP = dt.datetime(2026, 11, 20, 1, 0, tzinfo=UTC)
M = dt.timedelta(minutes=1)


class Clock:
    def __init__(self, t: dt.datetime) -> None:
        self.t = t

    def now(self) -> dt.datetime:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.t += dt.timedelta(seconds=max(seconds, 0))
        await asyncio.sleep(0)


class FakeOdds:
    def __init__(self, clock: Clock, fail_tags: set[str] = frozenset()) -> None:
        self.clock = clock
        self.calls: list[tuple[dt.datetime, str, tuple[str, ...]]] = []
        self.fail_tags = fail_tags

    async def events(self, sport):
        return []

    async def event_odds(self, sport, event_id, markets, tag):
        self.calls.append((self.clock.now(), tag, tuple(markets)))
        self.clock.t += dt.timedelta(seconds=1)  # a call takes time
        if tag in self.fail_tags:
            raise RuntimeError("boom")
        return [SimpleNamespace(book="dk")], SimpleNamespace(headers={"x-requests-last": "1"})


def scripted_pbp(clock: Clock, *, q1_end=TIP + 30 * M, q2_first=TIP + 32.5 * M, half_end=TIP + 62 * M,
                 q3_first=TIP + 77 * M, game_end=TIP + 135 * M):
    """Play-by-play as the live feed would show it at the clock's current time."""
    events = [
        (TIP, {"period": 1, "actionType": "period", "subType": "start"}),
        (q1_end, {"period": 1, "actionType": "period", "subType": "end"}),
        (q2_first, {"period": 2, "actionType": "substitution", "subType": "out"}),
        (half_end, {"period": 2, "actionType": "period", "subType": "end"}),
        (q3_first, {"period": 3, "actionType": "period", "subType": "start"}),
        (game_end, {"period": 4, "actionType": "game", "subType": "end"}),
    ]

    async def pbp(game_id):
        now = clock.now()
        if now < TIP:
            return None
        acts = [dict(a, timeActual=t.isoformat().replace("+00:00", "Z")) for t, a in events if t <= now]
        return Pbp({"game": {"actions": acts}}, json.dumps(acts).encode(), "fake://pbp")

    return pbp


def paid_cfg() -> Config:
    """prereg.yaml with the paid-plan collector settings (the commented alternatives in the file)."""
    base = load_config()
    raw = copy.deepcopy(base.raw)
    nba, nfl = raw["collector"]["nba"], raw["collector"]["nfl"]
    nba["max_games_per_night"] = None
    nba["checkpoints"] = {
        "q1_end": {"period": 1, "schedule": [{"interval_seconds": 15, "duration_seconds": 180}]},
        "half": {"period": 2, "schedule": [{"interval_seconds": 15, "duration_seconds": 180},
                                           {"interval_seconds": 60, "duration_seconds": 900}]},
    }
    nfl["pregame_markets"] = ["player_reception_yds", "player_rush_yds", "player_pass_yds"]
    nfl["inplay_markets"] = ["player_reception_yds"]
    return Config(raw=raw, sha256=base.sha256, path=base.path)


def make_ctx(tmp_path, clock, odds, pbp=None, cfg=None) -> Ctx:
    return Ctx(cfg=cfg or paid_cfg(), odds=odds, pbp=pbp, now=clock.now, sleep=clock.sleep,
               raw_root=tmp_path / "raw", log_dir=tmp_path / "logs", state_dir=tmp_path / "state")


def log_events(tmp_path) -> list[dict]:
    p = tmp_path / "logs" / "collector_log.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


NBA = PlannedGame("nba", "0022600300", "ev-nba", "MIL", "ATL", TIP)
NFL = PlannedGame("nfl", "2026_11_KC_BUF", "ev-nfl", "BUF", "KC", TIP)


# ------------------------------------------------------------------ play-by-play parsing


def test_next_action_is_earliest_action_of_next_period_not_the_marker():
    acts = [
        {"period": 1, "actionType": "period", "subType": "end", "timeActual": "2026-11-16T02:34:10.757Z"},
        {"period": 2, "actionType": "substitution", "subType": "out", "timeActual": "2026-11-16T02:36:59.353Z"},
        {"period": 2, "actionType": "period", "subType": "start", "timeActual": "2026-11-16T02:36:59.373Z"},
    ]
    b = period_boundary(acts, 1)
    assert b.end_utc == dt.datetime(2026, 11, 16, 2, 34, 10, 757000, tzinfo=UTC)
    assert b.next_action_utc == dt.datetime(2026, 11, 16, 2, 36, 59, 353000, tzinfo=UTC)
    assert period_boundary(acts, 2).end_utc is None


# ------------------------------------------------------------------ NBA watcher


def test_nba_full_game(tmp_path):
    clock = Clock(TIP - 60 * M)
    odds = FakeOdds(clock)
    ctx = make_ctx(tmp_path, clock, odds, scripted_pbp(clock))
    asyncio.run(run_nba_game(ctx, NBA))

    tags = [t for _, t, _ in odds.calls]
    assert tags[0] == "pregame"
    pre_t = odds.calls[0][0]
    assert pre_t == TIP - 15 * M
    q1 = [c for c in odds.calls if c[1].startswith("q1_end")]
    half = [c for c in odds.calls if c[1].startswith("half")]
    # Q1: first poll within one PBP interval (10 s) of the period end; stops once Q2 action seen.
    assert TIP + 30 * M <= q1[0][0] <= TIP + 30 * M + dt.timedelta(seconds=12)
    assert all(t < TIP + 32.5 * M + dt.timedelta(seconds=20) for t, _, _ in q1)
    assert 9 <= len(q1) <= 12
    # Q1 polls are ~15 s apart
    gaps = [(b[0] - a[0]).total_seconds() for a, b in zip(q1, q1[1:], strict=False)]
    assert all(14 <= g <= 17 for g in gaps)
    # Halftime: 12 polls at 15 s (3 min), then 60 s polls until Q3 seen at +15 min.
    assert 20 <= len(half) <= 26
    st = load_state(ctx.state_dir, "nba", NBA.league_game_id, NBA.odds_event_id, "")
    assert st.status("pregame") == "done"
    assert st.status("q1_end") == "done" and st.steps["q1_end"]["stopped"] == "next_period_seen"
    assert st.status("half") == "done"
    assert st.status("final") == "done"
    # raw PBP saved at each boundary + final
    saved = sorted(p.name for p in (tmp_path / "raw").rglob("*.json.gz"))
    assert any("q1_end_end" in n for n in saved) and any("q1_end_next" in n for n in saved)
    assert any("_final" in n for n in saved)
    assert not ctx.health.active  # deregistered at the end


def test_nba_restart_mid_burst_does_not_repoll_after_break(tmp_path):
    """Simulated crash during the Q1 burst: on restart after Q2 began, the burst is closed, not re-polled."""
    clock = Clock(TIP + 33 * M)  # Q2 already under way
    st = load_state(tmp_path / "state", "nba", NBA.league_game_id, NBA.odds_event_id, TIP.isoformat())
    st.mark("pregame", "done")
    st.mark("q1_end", "in_progress", polls=3)
    odds = FakeOdds(clock)
    ctx = make_ctx(tmp_path, clock, odds, scripted_pbp(clock))
    asyncio.run(run_nba_game(ctx, NBA))

    assert not any(t.startswith("q1_end") for _, t, _ in odds.calls)
    assert not any(t == "pregame" for _, t, _ in odds.calls)  # no duplicate pregame
    st = load_state(ctx.state_dir, "nba", NBA.league_game_id, NBA.odds_event_id, "")
    assert st.steps["q1_end"]["stopped"] == "break_ended_while_down"
    assert st.steps["q1_end"]["polls"] == 3
    assert st.status("half") == "done"
    assert any(e["event"] == "burst_interrupted" for e in log_events(tmp_path))


def test_nba_late_start_logs_missed_steps(tmp_path):
    clock = Clock(TIP + 40 * M)
    odds = FakeOdds(clock)
    ctx = make_ctx(tmp_path, clock, odds, scripted_pbp(clock))
    asyncio.run(run_nba_game(ctx, NBA))
    st = load_state(ctx.state_dir, "nba", NBA.league_game_id, NBA.odds_event_id, "")
    assert st.status("pregame") == "missed"
    assert st.status("q1_end") == "missed"
    assert st.status("half") == "done"
    events = {e["event"] for e in log_events(tmp_path)}
    assert {"missed_pregame", "missed_checkpoint"} <= events


def test_nba_failed_polls_are_logged_and_burst_continues(tmp_path):
    clock = Clock(TIP - 20 * M)
    odds = FakeOdds(clock, fail_tags={"q1_end_000"})
    ctx = make_ctx(tmp_path, clock, odds, scripted_pbp(clock))
    asyncio.run(run_nba_game(ctx, NBA))
    fails = [e for e in log_events(tmp_path) if e["event"] == "poll_fail"]
    assert len(fails) >= 1
    st = load_state(ctx.state_dir, "nba", NBA.league_game_id, NBA.odds_event_id, "")
    assert st.status("q1_end") == "done" and st.steps["q1_end"]["polls"] >= 8


# ------------------------------------------------------------------ NFL poller


def test_nfl_polls_until_completed(tmp_path):
    clock = Clock(TIP - 30 * M)
    odds = FakeOdds(clock)
    ctx = make_ctx(tmp_path, clock, odds)
    ctx.listed_events["nfl"] = {"ev-nfl"}

    async def go():
        task = asyncio.create_task(run_nfl_game(ctx, NFL))
        while clock.now() < TIP + 60 * M:
            await asyncio.sleep(0)
        ctx.completed_events.add("ev-nfl")
        await task

    asyncio.run(go())
    pre = [c for c in odds.calls if c[1] == "pregame"]
    assert len(pre) == 1 and set(pre[0][2]) == {"player_reception_yds", "player_rush_yds", "player_pass_yds"}
    inplay = [c for c in odds.calls if c[1].startswith("inplay")]
    assert inplay[0][0] == TIP and all(c[2] == ("player_reception_yds",) for c in inplay)
    gaps = {(b[0] - a[0]).total_seconds() for a, b in zip(inplay, inplay[1:], strict=False)}
    assert gaps == {90.0}
    assert 39 <= len(inplay) <= 42
    st = load_state(ctx.state_dir, "nfl", NFL.league_game_id, NFL.odds_event_id, "")
    assert st.steps["inplay"]["stopped"] == "event_completed" and st.status("final") == "done"


def test_nfl_resume_continues_poll_numbering(tmp_path):
    clock = Clock(TIP + 30 * M)
    st = load_state(tmp_path / "state", "nfl", NFL.league_game_id, NFL.odds_event_id, TIP.isoformat())
    st.mark("pregame", "done")
    st.mark("inplay", "in_progress", polls=15, last_poll_utc=TIP + 21 * M)
    odds = FakeOdds(clock)
    ctx = make_ctx(tmp_path, clock, odds)
    ctx.listed_events["nfl"] = {"ev-nfl"}

    async def go():
        task = asyncio.create_task(run_nfl_game(ctx, NFL))
        while clock.now() < TIP + 35 * M:
            await asyncio.sleep(0)
        ctx.listed_events["nfl"] = set()  # delisted
        await task

    asyncio.run(go())
    assert odds.calls[0][1] == "inplay_0015"  # numbering continues, no duplicate file names
    assert any(e["event"] == "inplay_resumed" for e in log_events(tmp_path))


# ------------------------------------------------------------------ supervisor


def test_one_game_crashing_does_not_stop_another(tmp_path, monkeypatch):
    clock = Clock(TIP)
    ctx = make_ctx(tmp_path, clock, FakeOdds(clock))
    runs = {"nba": 0, "nfl": 0}

    async def flaky(ctx, g):
        runs["nba"] += 1
        if runs["nba"] < 3:
            raise RuntimeError("crash")

    async def steady(ctx, g):
        runs["nfl"] += 1

    monkeypatch.setitem(sched.RUNNERS, "nba", flaky)
    monkeypatch.setitem(sched.RUNNERS, "nfl", steady)
    svc = sched.Service(paid_cfg(), ["nba", "nfl"])

    async def go():
        await asyncio.gather(svc._supervise(ctx, NBA), svc._supervise(ctx, NFL))

    asyncio.run(go())
    assert runs == {"nba": 3, "nfl": 1}
    crashes = [e for e in log_events(tmp_path) if e["event"] == "game_task_crash"]
    assert len(crashes) == 2


def test_budget_stop_ends_task_without_restart(tmp_path, monkeypatch):
    clock = Clock(TIP)
    ctx = make_ctx(tmp_path, clock, FakeOdds(clock))
    alerts = []
    ctx.alert = lambda k, m: alerts.append(k)
    calls = []

    async def broke(ctx, g):
        calls.append(1)
        raise BudgetExceeded("over")

    monkeypatch.setitem(sched.RUNNERS, "nba", broke)
    asyncio.run(sched.Service(load_config(), ["nba"])._supervise(ctx, NBA))
    assert calls == [1] and alerts == ["budget_stop"]


# ------------------------------------------------------------------ planning


def test_plan_games_window():
    now = TIP
    ev = [OddsEvent("theoddsapi", "e1", "nba", "Milwaukee Bucks", "Atlanta Hawks", TIP + 10 * M),
          OddsEvent("theoddsapi", "e2", "nba", "Boston Celtics", "Dallas Mavericks", TIP + 30 * 60 * M)]
    games = [LeagueGame("nba", "g1", "MIL", "ATL", TIP),
             LeagueGame("nba", "g2", "BOS", "DAL", TIP + 30 * 60 * M),   # beyond 18 h lookahead
             LeagueGame("nba", "g3", "NYK", "TOR", TIP + 60 * M)]        # in window, no odds event yet
    planned, unmapped = sched.plan_games("nba", ev, games, 180, now, dt.timedelta(hours=4.5), dt.timedelta(hours=18))
    assert [p.league_game_id for p in planned] == ["g1"]
    assert [g.league_game_id for g in unmapped] == ["g3"]


# ------------------------------------------------------------------ health, rate limit, budget


def test_stale_games():
    clock = Clock(TIP)
    ctx = Ctx(cfg=load_config(), odds=None, pbp=None, now=clock.now)  # type: ignore[arg-type]
    ctx.health.active = {"nba:a", "nba:b", "nba:c"}
    ctx.health.ok("nba:a", TIP - 2 * M)
    ctx.health.ok("nba:b", TIP - 6 * M)
    assert stale_games(ctx, 5 * M) == ["nba:b", "nba:c"]


def test_token_bucket_spaces_requests():
    t = [0.0]

    async def fake_sleep(s):
        t[0] += s

    async def go():
        b = TokenBucket(2.0, 2, clock=lambda: t[0], sleep=fake_sleep)
        stamps = []
        for _ in range(6):
            await b.acquire()
            stamps.append(t[0])
        return stamps

    stamps = asyncio.run(go())
    assert stamps[:2] == [0.0, 0.0]               # burst capacity
    assert stamps[2:] == pytest.approx([0.5, 1.0, 1.5, 2.0])  # then 2 per second


def test_budget_alerts_once_per_threshold_and_hard_stop():
    alerts = []
    b = Budget([0.7, 0.9], 0.98, alert=lambda k, m: alerts.append(k))
    b.check()  # unknown usage: allowed
    b.update({"x-requests-used": "600", "x-requests-remaining": "400"})
    assert alerts == []
    b.update({"x-requests-used": "720", "x-requests-remaining": "280"})
    b.update({"x-requests-used": "730", "x-requests-remaining": "270"})
    assert alerts == ["budget_0.7"]
    b.update({"x-requests-used": "985", "x-requests-remaining": "15"})
    assert alerts == ["budget_0.7", "budget_0.9"]
    with pytest.raises(BudgetExceeded):
        b.check()
    b.update({"x-requests-used": "3", "x-requests-remaining": "19997"})  # new billing period
    b.check()


# ------------------------------------------------------------------ free-tier settings (current prereg.yaml)


def test_free_tier_nba_q1_only_at_30s(tmp_path):
    clock = Clock(TIP - 20 * M)
    odds = FakeOdds(clock)
    ctx = make_ctx(tmp_path, clock, odds, scripted_pbp(clock), cfg=load_config())
    asyncio.run(run_nba_game(ctx, NBA))
    tags = [t for _, t, _ in odds.calls]
    assert tags[0] == "pregame"
    q1 = [c for c in odds.calls if c[1].startswith("q1_end")]
    assert 5 <= len(q1) <= 6                       # 2.5-min break at 30 s
    assert not any(t.startswith("half") for t in tags)
    assert len(odds.calls) <= 7                    # ~7 credits per game


def test_free_tier_nfl_pregame_only(tmp_path):
    clock = Clock(TIP - 30 * M)
    odds = FakeOdds(clock)
    ctx = make_ctx(tmp_path, clock, odds, cfg=load_config())
    asyncio.run(run_nfl_game(ctx, NFL))
    assert [(t, m) for _, t, m in odds.calls] == [("pregame", ("player_reception_yds",))]
    st = load_state(ctx.state_dir, "nfl", NFL.league_game_id, NFL.odds_event_id, "")
    assert st.status("inplay") == "skipped" and st.status("final") == "done"
    assert not ctx.health.active


def test_select_per_night_is_deterministic_and_per_night():
    nights = [TIP + dt.timedelta(days=d, minutes=30 * i) for d in range(3) for i in range(7)]
    games = [LeagueGame("nba", f"00226{n:05d}", "MIL", "ATL", t) for n, t in enumerate(nights)]
    a = sched.select_per_night(games, 2, "America/Chicago")
    b = sched.select_per_night(list(reversed(games)), 2, "America/Chicago")
    assert a == b and len(a) == 6
    tz = ZoneInfo("America/Chicago")
    per_night = {}
    for g in games:
        if g.league_game_id in a:
            per_night.setdefault(g.start_utc.astimezone(tz).date(), 0)
            per_night[g.start_utc.astimezone(tz).date()] += 1
    assert set(per_night.values()) == {2}
    assert sched.select_per_night(games, None, "America/Chicago") is None


def test_single_instance_lock_blocks_second_collector(tmp_path):
    from earlyluck.collector.singleton import AlreadyRunning, single_instance

    lock = tmp_path / "collector.lock"
    with single_instance(lock):
        with pytest.raises(AlreadyRunning):
            with single_instance(lock):
                pass
    with single_instance(lock):  # released once the first holder exits
        pass


class SleepyClock(Clock):
    """Wall clock that jumps forward once, as when a laptop sleeps through a long asyncio sleep."""

    def __init__(self, t, jump_at, jump_to):
        super().__init__(t)
        self.jump_at, self.jump_to, self.jumped = jump_at, jump_to, False

    async def sleep(self, seconds):
        await super().sleep(seconds)
        if not self.jumped and self.t >= self.jump_at:
            self.t, self.jumped = self.jump_to, True


def test_pregame_not_taken_after_start_when_laptop_slept(tmp_path):
    """Regression (2026-11-23): woke after tip and recorded an in-game snapshot as 'pregame'."""
    clock = SleepyClock(TIP - 6 * 60 * M, jump_at=TIP - 5 * 60 * M, jump_to=TIP + 150 * M)
    odds = FakeOdds(clock)
    ctx = make_ctx(tmp_path, clock, odds, cfg=load_config())
    asyncio.run(run_nfl_game(ctx, NFL))
    assert odds.calls == []
    st = load_state(ctx.state_dir, "nfl", NFL.league_game_id, NFL.odds_event_id, "")
    assert st.status("pregame") == "missed"


def test_sleep_until_rechecks_wall_clock_in_chunks(tmp_path):
    clock = SleepyClock(TIP, jump_at=TIP + 1 * M, jump_to=TIP + 300 * M)
    ctx = make_ctx(tmp_path, clock, FakeOdds(clock))
    asyncio.run(ctx.sleep_until(TIP + 120 * M))
    assert clock.now() == TIP + 300 * M   # returned right after the jump, didn't keep sleeping


def test_detect_clock_gap():
    assert sched.detect_clock_gap(TIP, TIP + dt.timedelta(seconds=61), 60) is None
    assert sched.detect_clock_gap(TIP, TIP + 6 * 60 * M, 60) == 6 * 3600
