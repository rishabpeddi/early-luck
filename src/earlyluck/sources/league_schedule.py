"""League schedules (the official side of the event mapping).

NBA: NBA.com static schedule JSON (tricodes + UTC tip times).
NFL: nflverse `games.csv` (nflverse game_id; kickoff given in US Eastern local time).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from earlyluck.sources.odds_base import parse_ts


@dataclass(frozen=True)
class LeagueGame:
    sport: str
    league_game_id: str
    home: str            # league abbreviation
    away: str
    start_utc: dt.datetime


def nba_season(day: dt.date) -> str:
    """NBA season label for a date, e.g. 2026-11-15 -> '2026-27'."""
    y = day.year if day.month >= 8 else day.year - 1
    return f"{y}-{(y + 1) % 100:02d}"


def fetch_nba_schedule_json(day: dt.date) -> bytes:
    """Season schedule via nba_api (the library the brief specifies for NBA data)."""
    import json

    from nba_api.stats.endpoints.scheduleleaguev2 import ScheduleLeagueV2

    return json.dumps(ScheduleLeagueV2(season=nba_season(day), timeout=30).get_dict()).encode("utf-8")


def parse_nba_schedule(payload: dict[str, Any]) -> list[LeagueGame]:
    out = []
    for day in payload["leagueSchedule"]["gameDates"]:
        for g in day["games"]:
            start = parse_ts(g.get("gameDateTimeUTC"))
            home = (g.get("homeTeam") or {}).get("teamTricode")
            away = (g.get("awayTeam") or {}).get("teamTricode")
            if start is None or not home or not away:
                continue
            out.append(LeagueGame("nba", str(g["gameId"]), home, away, start))
    return out


def parse_nfl_schedule(csv_text: str, schedule_tz: str) -> list[LeagueGame]:
    tz = ZoneInfo(schedule_tz)
    out = []
    for row in csv.DictReader(io.StringIO(csv_text)):
        if not row.get("gameday") or not row.get("gametime"):
            continue
        local = dt.datetime.fromisoformat(f"{row['gameday']}T{row['gametime']}").replace(tzinfo=tz)
        out.append(LeagueGame("nfl", row["game_id"], row["home_team"], row["away_team"], local.astimezone(dt.UTC)))
    return out


def fetch_nba_scoreboard_json() -> tuple[bytes, str]:
    """Today's NBA slate from the live CDN scoreboard (fallback when stats.nba.com blocks cloud IPs)."""
    from nba_api.live.nba.endpoints import scoreboard

    sb = scoreboard.ScoreBoard()
    return sb.get_response().encode("utf-8"), sb.get_request_url()


def parse_nba_scoreboard(payload: dict[str, Any]) -> list[LeagueGame]:
    out = []
    for g in payload["scoreboard"]["games"]:
        start = parse_ts(g.get("gameTimeUTC"))
        home = (g.get("homeTeam") or {}).get("teamTricode")
        away = (g.get("awayTeam") or {}).get("teamTricode")
        if start and home and away:
            out.append(LeagueGame("nba", str(g["gameId"]), home, away, start))
    return out
