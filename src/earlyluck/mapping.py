"""Deterministic league-game <-> odds-event mapping.

Rule (from prereg.yaml `mapping`): an odds event maps to a league game iff the home and away
abbreviations are equal and start times differ by at most `start_time_tolerance_minutes`.
Exactly one candidate -> `matched`. Anything else is reported for manual review, never guessed.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass

from earlyluck.sources.league_schedule import LeagueGame
from earlyluck.sources.odds_base import OddsEvent
from earlyluck.sources.teams import to_abbr

MATCHED = "matched"
UNKNOWN_TEAM = "unknown_team_name"
NO_CANDIDATE = "no_league_game"
AMBIGUOUS = "ambiguous"
LEAGUE_ONLY = "no_odds_event"


@dataclass(frozen=True)
class MappingRow:
    sport: str
    status: str
    odds_event_id: str | None
    league_game_id: str | None
    home: str | None
    away: str | None
    odds_start_utc: dt.datetime | None
    league_start_utc: dt.datetime | None
    detail: str = ""


def map_events(
    sport: str, events: Iterable[OddsEvent], games: Iterable[LeagueGame], tolerance_minutes: int
) -> tuple[list[MappingRow], set[str]]:
    """Returns (rows, league_game_ids that were matched)."""
    games = list(games)
    tol = dt.timedelta(minutes=tolerance_minutes)
    rows: list[MappingRow] = []
    used: set[str] = set()
    for ev in sorted(events, key=lambda e: (e.commence_time_utc, e.event_id)):
        home, away = to_abbr(sport, ev.home_team), to_abbr(sport, ev.away_team)
        if home is None or away is None:
            bad = [n for n, a in ((ev.home_team, home), (ev.away_team, away)) if a is None]
            rows.append(MappingRow(sport, UNKNOWN_TEAM, ev.event_id, None, home, away, ev.commence_time_utc, None,
                                   f"unrecognized: {bad}"))
            continue
        cands = [g for g in games if g.home == home and g.away == away
                 and abs(g.start_utc - ev.commence_time_utc) <= tol]
        if len(cands) == 1:
            g = cands[0]
            used.add(g.league_game_id)
            rows.append(MappingRow(sport, MATCHED, ev.event_id, g.league_game_id, home, away,
                                   ev.commence_time_utc, g.start_utc))
        elif not cands:
            rows.append(MappingRow(sport, NO_CANDIDATE, ev.event_id, None, home, away, ev.commence_time_utc, None))
        else:
            rows.append(MappingRow(sport, AMBIGUOUS, ev.event_id, None, home, away, ev.commence_time_utc, None,
                                   f"candidates: {[g.league_game_id for g in cands]}"))
    return rows, used


def map_window(
    sport: str, events: Iterable[OddsEvent], games: Iterable[LeagueGame], tolerance_minutes: int,
    start_utc: dt.datetime, end_utc: dt.datetime,
) -> list[MappingRow]:
    """Map odds events starting in [start, end) and list league games in that window with no odds event."""
    in_win = [e for e in events if start_utc <= e.commence_time_utc < end_utc]
    games = list(games)
    rows, used = map_events(sport, in_win, games, tolerance_minutes)
    for g in sorted(games, key=lambda g: g.start_utc):
        if start_utc <= g.start_utc < end_utc and g.league_game_id not in used:
            rows.append(MappingRow(sport, LEAGUE_ONLY, None, g.league_game_id, g.home, g.away, None, g.start_utc))
    return rows


def mapping_report_md(sport: str, date_label: str, rows: list[MappingRow]) -> str:
    def fmt(ts: dt.datetime | None) -> str:
        return ts.strftime("%Y-%m-%d %H:%MZ") if ts else ""

    counts: dict[str, int] = {}
    for r in rows:
        counts[r.status] = counts.get(r.status, 0) + 1
    lines = [f"# Event mapping — {sport.upper()} — {date_label}", "",
             "| status | count |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in sorted(counts.items())]
    review = [r for r in rows if r.status != MATCHED]
    lines += ["", f"## Needs manual review ({len(review)})", ""]
    if review:
        lines += ["| status | odds_event_id | league_game_id | home | away | odds start | league start | detail |",
                  "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {r.status} | {r.odds_event_id or ''} | {r.league_game_id or ''} | {r.home or ''} | "
                  f"{r.away or ''} | {fmt(r.odds_start_utc)} | {fmt(r.league_start_utc)} | {r.detail} |"
                  for r in review]
    else:
        lines.append("None.")
    lines += ["", "## Matched", "", "| odds_event_id | league_game_id | away @ home | start (league) | Δ min |",
              "|---|---|---|---|---|"]
    for r in rows:
        if r.status == MATCHED:
            delta = (r.odds_start_utc - r.league_start_utc).total_seconds() / 60
            lines.append(f"| {r.odds_event_id} | {r.league_game_id} | {r.away} @ {r.home} | "
                         f"{fmt(r.league_start_utc)} | {delta:+.0f} |")
    return "\n".join(lines) + "\n"
