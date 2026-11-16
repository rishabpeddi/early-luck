"""SportsGameOdds (v2) adapter — BACKUP provider.

UNVERIFIED: the field names below follow SportsGameOdds' public docs as best understood and have
not yet been checked against a real response. Raw responses are always saved, so if parsing is
wrong the data is not lost; fix `parse_events_odds` against a saved file before trusting it.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import httpx

from earlyluck.config import Config
from earlyluck.sources.http import Fetched, fetch
from earlyluck.sources.odds_base import OddsEvent, PropQuote, parse_ts

PROVIDER = "sportsgameodds"
KEY_ENV = "SPORTSGAMEODDS_API_KEY"


class SportsGameOdds:
    def __init__(self, cfg: Config, client: httpx.Client, api_key: str) -> None:
        self.cfg = cfg
        self.client = client
        self.key = api_key
        self.p = cfg.provider(PROVIDER)

    def live_events(self, sport: str) -> tuple[dict[str, Any], Fetched]:
        league = self.cfg.sport(sport)["sportsgameodds_league_id"]
        res = fetch(
            self.cfg, self.client, provider=PROVIDER, sport=sport, endpoint="events_live",
            url=f"{self.p['base_url']}/events", params={"leagueID": league, "live": "true", "oddsAvailable": "true"},
            headers={"x-api-key": self.key},
        )
        if res.status_code != 200:
            raise RuntimeError(f"SportsGameOdds events returned {res.status_code}: {res.body[:300]!r}")
        return res.json(), res


def parse_events(payload: dict[str, Any], sport: str) -> list[OddsEvent]:
    out = []
    for e in payload.get("data", []):
        teams = e.get("teams", {})
        out.append(OddsEvent(
            PROVIDER, e["eventID"], sport,
            teams.get("home", {}).get("names", {}).get("long", ""),
            teams.get("away", {}).get("names", {}).get("long", ""),
            parse_ts(e.get("status", {}).get("startsAt")),
        ))
    return out


def parse_events_odds(payload: dict[str, Any], stat_id: str, captured_at: dt.datetime) -> dict[str, list[PropQuote]]:
    """Return {eventID: [PropQuote]} for full-game over/under player props on `stat_id`."""
    out: dict[str, list[PropQuote]] = {}
    for e in payload.get("data", []):
        players = e.get("players", {}) or {}
        rows: list[PropQuote] = []
        for odd in (e.get("odds") or {}).values():
            if odd.get("statID") != stat_id or odd.get("betTypeID") != "ou" or odd.get("periodID") != "game":
                continue
            entity = odd.get("statEntityID", "")
            if entity in ("all", "home", "away"):
                continue  # team/game totals, not player props
            side = odd.get("sideID")
            if side not in ("over", "under"):
                continue
            name = (players.get(entity) or {}).get("name", entity)
            for book, b in (odd.get("byBookmaker") or {}).items():
                if b.get("available") is False:
                    continue
                line = b.get("overUnder")
                price = b.get("odds")
                ts = parse_ts(b.get("lastUpdatedAt"))
                rows.append(PropQuote(
                    book=book, market=stat_id, player=name, side=side,
                    line=float(line) if line not in (None, "") else None,
                    price_american=float(price) if price not in (None, "") else None,
                    source_ts_utc=ts, book_ts_utc=ts, captured_at_utc=captured_at,
                ))
        out[e["eventID"]] = rows
    return out
