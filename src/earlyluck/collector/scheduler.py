"""The long-running collector service.

Every `refresh_minutes`: reload league schedules (cached), list odds events (free), map them, and
start a task for each mapped game in [now - game window, now + lookahead]. Each game task is
independent and supervised: if it crashes it is restarted and resumes from its state file.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import traceback
from collections.abc import Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx

from earlyluck.collector.budget import Budget, BudgetExceeded
from earlyluck.collector.context import Ctx, PlannedGame
from earlyluck.collector.health import Alerter, read_heartbeat, stale_games, write_heartbeat
from earlyluck.collector.nba_watcher import run_nba_game
from earlyluck.collector.nfl_poller import run_nfl_game
from earlyluck.collector.ratelimit import TokenBucket
from earlyluck.collector.state import load_state, state_path
from earlyluck.collector.storage import append_jsonl, iso, utcnow, write_raw
from earlyluck.config import LOG_DIR, RAW_DIR, STATE_DIR, Config, api_key
from earlyluck.mapping import MATCHED, map_events
from earlyluck.sources import odds_theoddsapi as toa
from earlyluck.sources.league_schedule import (
    LeagueGame,
    fetch_nba_schedule_json,
    fetch_nba_scoreboard_json,
    nba_season,
    parse_nba_schedule,
    parse_nba_scoreboard,
    parse_nfl_schedule,
)
from earlyluck.sources.nba_live import fetch_pbp
from earlyluck.sources.odds_base import OddsEvent

RUNNERS: dict[str, Callable[[Ctx, PlannedGame], Awaitable[None]]] = {"nba": run_nba_game, "nfl": run_nfl_game}
SCHEDULE_CACHE_HOURS = 6
RESTART_DELAY_SECONDS = 30


SLEEP_GAP_SLACK_SECONDS = 120


def detect_clock_gap(last_tick: dt.datetime, now: dt.datetime, check_seconds: float) -> float | None:
    """Seconds the process was frozen (e.g. laptop asleep) if wall time jumped well past one health tick."""
    elapsed = (now - last_tick).total_seconds()
    return elapsed if elapsed > check_seconds + SLEEP_GAP_SLACK_SECONDS else None


def select_per_night(games: list[LeagueGame], max_per_night: int | None, tz_name: str) -> set[str] | None:
    """Outcome-blind subsample: per local game-night, the `max_per_night` games with the lowest
    sha256(league_game_id). Computed over the full schedule so the choice never depends on mapping or timing."""
    if max_per_night is None:
        return None
    tz = ZoneInfo(tz_name)
    by_night: dict[dt.date, list[LeagueGame]] = {}
    for g in games:
        by_night.setdefault(g.start_utc.astimezone(tz).date(), []).append(g)
    out: set[str] = set()
    for night in by_night.values():
        night.sort(key=lambda g: hashlib.sha256(g.league_game_id.encode()).hexdigest())
        out.update(g.league_game_id for g in night[:max_per_night])
    return out


def plan_games(sport: str, events: list[OddsEvent], games: list[LeagueGame], tolerance_minutes: int,
               now: dt.datetime, lookback: dt.timedelta, lookahead: dt.timedelta, selected: set[str] | None = None,
               ) -> tuple[list[PlannedGame], list[LeagueGame]]:
    """Mapped games in the window, plus league games in the window that have no odds event (yet).
    If `selected` is given, only those league games are considered."""
    window = [g for g in games if now - lookback <= g.start_utc <= now + lookahead
              and (selected is None or g.league_game_id in selected)]
    rows, _ = map_events(sport, events, window, tolerance_minutes)
    by_id = {g.league_game_id: g for g in window}
    planned = [PlannedGame(sport, r.league_game_id, r.odds_event_id, r.home, r.away, by_id[r.league_game_id].start_utc)
               for r in rows if r.status == MATCHED]
    mapped = {p.league_game_id for p in planned}
    return planned, [g for g in window if g.league_game_id not in mapped]


class Service:
    def __init__(self, cfg: Config, sports: list[str]) -> None:
        self.cfg = cfg
        self.sports = sports
        self.cc = cfg["collector"]
        self.tasks: dict[str, asyncio.Task] = {}
        self.schedules: dict[str, tuple[dt.datetime, list[LeagueGame]]] = {}
        self.heartbeat_path = STATE_DIR / "heartbeat.json"

    async def _league_games(self, client: httpx.AsyncClient, sport: str, now: dt.datetime) -> list[LeagueGame]:
        cached = self.schedules.get(sport)
        if cached and now - cached[0] < dt.timedelta(hours=SCHEDULE_CACHE_HOURS):
            return cached[1]
        sc = self.cfg.sport(sport)
        if sport == "nba":
            day = now.date()
            try:
                body = await asyncio.to_thread(fetch_nba_schedule_json, day)
                write_raw(RAW_DIR, provider="league", sport=sport, endpoint="schedule", body=body, captured_at=utcnow(),
                          url=sc["schedule_source"], params={"season": nba_season(day)}, status_code=200, headers={})
                games = parse_nba_schedule(json.loads(body))
            except Exception as e:  # noqa: BLE001 - stats.nba.com often blocks cloud servers; the CDN does not
                body, url = await asyncio.to_thread(fetch_nba_scoreboard_json)
                write_raw(RAW_DIR, provider="league", sport=sport, endpoint="scoreboard", body=body, captured_at=utcnow(),
                          url=url, params={}, status_code=200, headers={})
                games = parse_nba_scoreboard(json.loads(body))
                append_jsonl(LOG_DIR / "collector_log.jsonl", {"ts_utc": iso(utcnow()), "level": "warn",
                             "event": "schedule_fallback", "sport": sport, "game_id": "",
                             "detail": {"error": repr(e)[:200], "games_today": len(games)}})
                # cache the fallback for 1 h only, so the season schedule is retried
                self.schedules[sport] = (now - dt.timedelta(hours=SCHEDULE_CACHE_HOURS - 1), games)
                return games
        else:
            r = await client.get(sc["schedule_url"], follow_redirects=True, timeout=60)
            r.raise_for_status()
            write_raw(RAW_DIR, provider="league", sport=sport, endpoint="schedule", body=r.content,
                      captured_at=utcnow(), url=sc["schedule_url"], params={}, status_code=r.status_code, headers={})
            games = parse_nfl_schedule(r.text, sc["schedule_timezone"])
        self.schedules[sport] = (now, games)
        return games

    def selected(self, sport: str, games: list[LeagueGame]) -> set[str] | None:
        return select_per_night(games, self.cc[sport].get("max_games_per_night"), self.cfg["timezone_local"])

    def _lookback(self, sport: str) -> dt.timedelta:
        hours = self.cc["nba"]["watch_max_hours"] if sport == "nba" else self.cc["nfl"]["window_max_hours"]
        return dt.timedelta(hours=hours)

    async def _refresh(self, ctx: Ctx, client: httpx.AsyncClient) -> None:
        now = ctx.now()
        for sport in self.sports:
            try:
                games = await self._league_games(client, sport, now)
                events = await ctx.odds.events(sport)
                ctx.listed_events[sport] = {e.event_id for e in events}
                if sport == "nfl" and any(k.startswith("nfl:") for k in ctx.health.active):
                    ctx.completed_events |= await ctx.odds.completed_event_ids(sport)
            except Exception as e:  # noqa: BLE001
                ctx.listed_events[sport] = None  # unknown: NFL pollers keep polling rather than stopping early
                ctx.log("refresh_fail", level="warn", sport=sport, error=repr(e)[:300])
                continue
            planned, unmapped = plan_games(sport, events, games, self.cfg["mapping"]["start_time_tolerance_minutes"],
                                           now, self._lookback(sport), dt.timedelta(hours=self.cc["lookahead_hours"]),
                                           self.selected(sport, games))
            for g in unmapped:
                if g.start_utc - now < dt.timedelta(hours=1):
                    ctx.log("unmapped_game", level="warn", sport=sport, game=g.league_game_id,
                            matchup=f"{g.away}@{g.home}", start_utc=iso(g.start_utc))
            for g in planned:
                t = self.tasks.get(g.key)
                if t is None or t.done():
                    if t is not None or self._already_final(g):
                        continue  # finished (or given up) this run; final games are not restarted
                    self.tasks[g.key] = asyncio.create_task(self._supervise(ctx, g), name=g.key)
                    ctx.log("game_scheduled", sport=sport, game=g.league_game_id, odds_event_id=g.odds_event_id,
                            matchup=f"{g.away}@{g.home}", start_utc=iso(g.start_utc))

    def _already_final(self, g: PlannedGame) -> bool:
        if not state_path(STATE_DIR, g.sport, g.league_game_id).exists():
            return False
        return load_state(STATE_DIR, g.sport, g.league_game_id, g.odds_event_id, iso(g.start_utc)).finished("final")

    async def _supervise(self, ctx: Ctx, g: PlannedGame) -> None:
        for attempt in range(self.cc["game_task_max_restarts"] + 1):
            try:
                await RUNNERS[g.sport](ctx, g)
                return
            except BudgetExceeded as e:
                ctx.alert("budget_stop", f"Collector stopped polling: {e}")
                ctx.log("budget_stop", level="error", sport=g.sport, game=g.league_game_id, error=str(e))
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                ctx.log("game_task_crash", level="error", sport=g.sport, game=g.league_game_id, attempt=attempt + 1,
                        error=repr(e)[:300], trace=traceback.format_exc()[-1500:])
                await ctx.sleep(RESTART_DELAY_SECONDS)
        ctx.alert(f"gave_up_{g.key}", f"Collector gave up on {g.key} after repeated crashes")

    async def _health_loop(self, ctx: Ctx, budget: Budget) -> None:
        hc = self.cc["health"]
        stale_after = dt.timedelta(minutes=hc["heartbeat_stale_minutes"])
        last_tick = ctx.now()
        while True:
            gap = detect_clock_gap(last_tick, ctx.now(), hc["check_seconds"])
            if gap is not None:  # the machine was asleep / suspended: an uptime gap, logged for the gate report
                ctx.log("system_sleep_suspected", level="error", gap_seconds=round(gap, 1),
                        from_utc=iso(last_tick), to_utc=iso(ctx.now()))
                ctx.alert("system_sleep", f"Collector was frozen for {gap / 60:.0f} min (laptop asleep?)")
            last_tick = ctx.now()
            write_heartbeat(ctx, self.heartbeat_path, budget)
            for key in stale_games(ctx, stale_after):
                ctx.alert(f"stale_{key}", f"No successful poll for {key} in {hc['heartbeat_stale_minutes']} min")
                ctx.log("stale_game", level="error", game=key)
            await ctx.sleep(hc["check_seconds"])

    async def run(self) -> None:
        key = api_key(toa.KEY_ENV)  # also loads .env (for NTFY_TOPIC)
        prev = read_heartbeat(self.heartbeat_path)
        async with httpx.AsyncClient() as client:
            ctx = Ctx(cfg=self.cfg, odds=None, pbp=fetch_pbp)  # type: ignore[arg-type]
            alerter = Alerter(ctx.log, self.cc["health"]["alert_repeat_minutes"], ctx.now)
            ctx.alert = alerter
            bc = self.cc["budget"]
            budget = Budget(bc["alert_used_shares"], bc["hard_stop_used_share"], alert=alerter)
            rl = self.cc["rate_limit"]
            ctx.odds = toa.AsyncTheOddsApi(self.cfg, client, key, TokenBucket(rl["requests_per_second"], rl["burst"]),
                                           budget)
            gap = None
            if prev and prev.get("ts_utc"):
                gap = (ctx.now() - dt.datetime.fromisoformat(prev["ts_utc"].replace("Z", "+00:00"))).total_seconds()
            ctx.log("service_start", sports=self.sports, config_sha256=self.cfg.sha256,
                    previous_heartbeat_utc=(prev or {}).get("ts_utc"), gap_seconds=gap,
                    previously_active=(prev or {}).get("active_games"))
            health = asyncio.create_task(self._health_loop(ctx, budget), name="health")
            try:
                while True:
                    await self._refresh(ctx, client)
                    await ctx.sleep(self.cc["refresh_minutes"] * 60)
            finally:
                health.cancel()
                for t in self.tasks.values():
                    t.cancel()
                ctx.log("service_stop")
