"""Command-line entry point: `uv run earlyluck --help`."""

from __future__ import annotations

import csv
import datetime as dt
import json
from zoneinfo import ZoneInfo

import httpx
import typer

from earlyluck import verify as V
from earlyluck.collector.storage import utcnow, write_raw
from earlyluck.config import DERIVED_DIR, RAW_DIR, REPORTS_DIR, api_key, load_config
from earlyluck.mapping import map_window, mapping_report_md
from earlyluck.sources import odds_theoddsapi as toa
from earlyluck.sources.http import fetch
from earlyluck.sources.league_schedule import (
    fetch_nba_schedule_json,
    nba_season,
    parse_nba_schedule,
    parse_nfl_schedule,
)

app = typer.Typer(no_args_is_help=True, add_completion=False)
SPORTS = ("nba", "nfl")


def _sports(sport: list[str]) -> list[str]:
    for s in sport:
        if s not in SPORTS:
            raise typer.BadParameter(f"sport must be one of {SPORTS}")
    return sport


@app.command()
def verify(
    sport: list[str] = typer.Option(["nba", "nfl"], "--sport", "-s", help="nba and/or nfl (repeatable)"),
    provider: str = typer.Option("theoddsapi", help="theoddsapi | sportsgameodds"),
    polls: int = typer.Option(None, help="polls per event (default: prereg.yaml)"),
    interval: float = typer.Option(None, help="seconds between polls (default: prereg.yaml)"),
    max_events: int = typer.Option(None, help="live events per sport (default: prereg.yaml)"),
    allow_pregame: bool = typer.Option(False, help="if nothing is live, poll upcoming games (plumbing test only)"),
    all_markets: bool = typer.Option(False, help="also request secondary markets (costs more credits)"),
) -> None:
    """Poll live player props, save raw responses, and update reports/source_verification.md."""
    cfg = load_config()
    vc = cfg["verification"]
    if provider not in V.RUNNERS:
        raise typer.BadParameter(f"provider must be one of {sorted(V.RUNNERS)}")
    for s in _sports(sport):
        started = utcnow()
        snaps = V.RUNNERS[provider](
            cfg, s, polls=polls or vc["polls_per_event"], interval=interval or vc["poll_interval_seconds"],
            max_events=max_events or vc["max_live_events_per_sport"], allow_pregame=allow_pregame,
            all_markets=all_markets, log=typer.echo,
        )
        summary = V.summarize_run(provider, s, snaps, vc["pass_rules"], started, cfg.sha256)
        path = V.write_summary(summary)
        typer.echo(f"[{s}] verdict: {summary['verdict']}  -> {path}")
    report = V.rebuild_report(cfg)
    typer.echo(f"report: {report}")


@app.command("map")
def map_cmd(
    sport: list[str] = typer.Option(["nba", "nfl"], "--sport", "-s"),
    date: str = typer.Option(None, help="game-night date YYYY-MM-DD in prereg timezone_local (default: today)"),
) -> None:
    """Map league game IDs <-> The Odds API event IDs for one date (the /events call is free)."""
    cfg = load_config()
    tz = ZoneInfo(cfg["timezone_local"])
    day = dt.date.fromisoformat(date) if date else dt.datetime.now(tz).date()
    start = dt.datetime.combine(day, dt.time(0), tz).astimezone(dt.UTC)
    end = start + dt.timedelta(days=1)
    with httpx.Client(follow_redirects=True) as client:
        api = toa.TheOddsApi(cfg, client, api_key(toa.KEY_ENV))
        for s in _sports(sport):
            sc = cfg.sport(s)
            if s == "nba":
                body = fetch_nba_schedule_json(day)
                write_raw(RAW_DIR, provider="league", sport=s, endpoint="schedule", body=body,
                          captured_at=utcnow(), url=sc["schedule_source"], params={"season": nba_season(day)},
                          status_code=200, headers={})
                games = parse_nba_schedule(json.loads(body))
            else:
                sched = fetch(cfg, client, provider="league", sport=s, endpoint="schedule", url=sc["schedule_url"])
                if sched.status_code != 200:
                    typer.echo(f"[{s}] schedule fetch failed: HTTP {sched.status_code}", err=True)
                    raise typer.Exit(1)
                games = parse_nfl_schedule(sched.body.decode("utf-8"), sc["schedule_timezone"])
            events, _ = api.events(s)
            rows = map_window(s, events, games, cfg["mapping"]["start_time_tolerance_minutes"], start, end)

            md = REPORTS_DIR / "mapping" / f"{s}_{day}.md"
            md.parent.mkdir(parents=True, exist_ok=True)
            md.write_text(mapping_report_md(s, str(day), rows), encoding="utf-8")
            out = DERIVED_DIR / f"mapping_{s}_{day}.csv"
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["sport", "status", "odds_event_id", "league_game_id", "home", "away",
                            "odds_start_utc", "league_start_utc", "detail"])
                for r in rows:
                    w.writerow([r.sport, r.status, r.odds_event_id, r.league_game_id, r.home, r.away,
                                r.odds_start_utc, r.league_start_utc, r.detail])
            n_ok = sum(r.status == "matched" for r in rows)
            typer.echo(f"[{s}] {day}: {n_ok}/{len(rows)} matched -> {md}")


@app.command()
def collect(sport: list[str] = typer.Option(["nba", "nfl"], "--sport", "-s")) -> None:
    """Run the live collector service (runs until stopped; safe to restart at any time)."""
    import asyncio

    from earlyluck.collector.scheduler import Service
    from earlyluck.collector.singleton import AlreadyRunning, keep_awake, single_instance
    from earlyluck.config import STATE_DIR

    try:
        with single_instance(STATE_DIR / "collector.lock"), keep_awake():
            asyncio.run(Service(load_config(), _sports(sport)).run())
    except AlreadyRunning as e:
        typer.echo(f"collector already running ({e}); not starting a second copy", err=True)
        raise typer.Exit(3) from None
    except KeyboardInterrupt:
        typer.echo("stopped")


@app.command()
def plan(sport: list[str] = typer.Option(["nba", "nfl"], "--sport", "-s")) -> None:
    """Dry run: show which games the collector would track right now (no credits used)."""
    import asyncio

    from earlyluck.collector.context import Ctx
    from earlyluck.collector.scheduler import Service, plan_games

    cfg = load_config()
    tz = ZoneInfo(cfg["timezone_local"])

    async def go() -> None:
        svc = Service(cfg, _sports(sport))
        async with httpx.AsyncClient() as client:
            class _NoBudget:
                def check(self): ...
                def update(self, h): ...

            from earlyluck.collector.ratelimit import TokenBucket
            odds = toa.AsyncTheOddsApi(cfg, client, api_key(toa.KEY_ENV), TokenBucket(2, 2), _NoBudget())
            ctx = Ctx(cfg=cfg, odds=odds, pbp=None)  # type: ignore[arg-type]
            now = ctx.now()
            for s in svc.sports:
                games = await svc._league_games(client, s, now)
                events = await odds.events(s)
                planned, unmapped = plan_games(s, events, games, cfg["mapping"]["start_time_tolerance_minutes"], now,
                                               svc._lookback(s), dt.timedelta(hours=cfg["collector"]["lookahead_hours"]),
                                               svc.selected(s, games))
                typer.echo(f"[{s}] {len(planned)} games to track, {len(unmapped)} in window without an odds event")
                for g in sorted(planned, key=lambda g: g.start_utc):
                    typer.echo(f"   {g.start_utc.astimezone(tz):%a %H:%M} CT  {g.away}@{g.home}  {g.league_game_id}")
                for g in sorted(unmapped, key=lambda g: g.start_utc):
                    typer.echo(f"   (no odds event) {g.start_utc.astimezone(tz):%a %H:%M} CT  {g.away}@{g.home}")

    asyncio.run(go())


@app.command()
def status() -> None:
    """Show the heartbeat, credit use, and per-game progress from the state files."""
    from earlyluck.collector.health import read_heartbeat
    from earlyluck.config import STATE_DIR

    hb = read_heartbeat(STATE_DIR / "heartbeat.json")
    typer.echo(f"heartbeat: {json.dumps(hb) if hb else 'none'}")
    for p in sorted((STATE_DIR / "games").glob("*.json"), key=lambda p: p.stat().st_mtime)[-30:]:
        d = json.loads(p.read_text(encoding="utf-8"))
        steps = ", ".join(f"{k}={v.get('status')}" + (f"({v['polls']})" if "polls" in v else "")
                          for k, v in d["steps"].items() if not k.startswith("_"))
        typer.echo(f"{d['sport']}:{d['league_game_id']}  start {d['start_utc']}  {steps}")


@app.command()
def report() -> None:
    """Rebuild reports/source_verification.md from saved run summaries."""
    typer.echo(V.rebuild_report(load_config()))


if __name__ == "__main__":
    app()
