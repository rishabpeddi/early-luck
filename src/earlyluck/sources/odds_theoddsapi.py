"""The Odds API (v4) adapter.

Cost notes (verify against the `x-requests-last` header, which is logged for every call):
- /events                 : free
- /scores (no daysFrom)   : 1 credit
- /events/{id}/odds       : roughly (#markets returned) x (#regions)
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import httpx

from earlyluck.config import Config
from earlyluck.sources.http import Fetched, fetch
from earlyluck.sources.odds_base import OddsEvent, PropQuote, parse_ts

PROVIDER = "theoddsapi"
KEY_ENV = "THE_ODDS_API_KEY"


class TheOddsApi:
    def __init__(self, cfg: Config, client: httpx.Client, api_key: str) -> None:
        self.cfg = cfg
        self.client = client
        self.key = api_key
        self.p = cfg.provider(PROVIDER)

    def _sport_key(self, sport: str) -> str:
        return self.cfg.sport(sport)["theoddsapi_sport_key"]

    def _get(self, sport: str, endpoint: str, path: str, params: dict[str, Any], tag: str = "") -> Fetched:
        res = fetch(
            self.cfg, self.client, provider=PROVIDER, sport=sport, endpoint=endpoint,
            url=f"{self.p['base_url']}{path}", params={"apiKey": self.key, **params}, tag=tag,
        )
        if res.status_code != 200:
            raise RuntimeError(f"The Odds API {endpoint} returned {res.status_code}: {res.body[:300]!r}")
        return res

    def events(self, sport: str) -> tuple[list[OddsEvent], Fetched]:
        res = self._get(sport, "events", f"/sports/{self._sport_key(sport)}/events", {"dateFormat": "iso"})
        return parse_events(res.json(), sport), res

    def scores(self, sport: str) -> tuple[list[dict[str, Any]], Fetched]:
        res = self._get(sport, "scores", f"/sports/{self._sport_key(sport)}/scores", {"dateFormat": "iso"})
        return res.json(), res

    def event_odds(self, sport: str, event_id: str, markets: list[str]) -> tuple[list[PropQuote], Fetched]:
        params = {
            "regions": ",".join(self.p["regions"]),
            "markets": ",".join(markets),
            "oddsFormat": self.p["odds_format"],
            "dateFormat": self.p["date_format"],
        }
        res = self._get(sport, "event_odds", f"/sports/{self._sport_key(sport)}/events/{event_id}/odds",
                        params, tag=event_id)
        return parse_event_odds(res.json(), res.captured_at), res


def parse_events(payload: list[dict[str, Any]], sport: str) -> list[OddsEvent]:
    return [
        OddsEvent(PROVIDER, e["id"], sport, e["home_team"], e["away_team"], parse_ts(e["commence_time"]))
        for e in payload
    ]


def live_event_ids(scores_payload: list[dict[str, Any]], now: dt.datetime) -> set[str]:
    """Events that have started and are not completed. `scores` is non-null once a game is underway."""
    out = set()
    for s in scores_payload:
        started = parse_ts(s.get("commence_time"))
        if s.get("completed") or started is None or started > now:
            continue
        if s.get("scores") is not None:
            out.add(s["id"])
    return out


def parse_event_odds(payload: dict[str, Any], captured_at: dt.datetime) -> list[PropQuote]:
    rows: list[PropQuote] = []
    for book in payload.get("bookmakers", []):
        book_ts = parse_ts(book.get("last_update"))
        for market in book.get("markets", []):
            market_ts = parse_ts(market.get("last_update")) or book_ts
            for o in market.get("outcomes", []):
                side = str(o.get("name", "")).lower()
                if side not in ("over", "under"):
                    continue
                rows.append(PropQuote(
                    book=book["key"], market=market["key"], player=o.get("description", ""),
                    side=side, line=o.get("point"), price_american=o.get("price"),
                    source_ts_utc=market_ts, book_ts_utc=book_ts, captured_at_utc=captured_at,
                ))
    return rows


class AsyncTheOddsApi:
    """Async client for the collector: every call goes through the shared rate limiter and credit budget."""

    def __init__(self, cfg: Config, client: httpx.AsyncClient, api_key: str, limiter, budget) -> None:
        self.cfg = cfg
        self.client = client
        self.key = api_key
        self.limiter = limiter
        self.budget = budget
        self.p = cfg.provider(PROVIDER)

    async def _get(self, sport: str, endpoint: str, path: str, params: dict[str, Any], tag: str = "",
                   costs_credits: bool = True) -> Fetched:
        from earlyluck.sources.http import afetch

        if costs_credits:
            self.budget.check()
        await self.limiter.acquire()
        res = await afetch(self.cfg, self.client, provider=PROVIDER, sport=sport, endpoint=endpoint,
                           url=f"{self.p['base_url']}{path}", params={"apiKey": self.key, **params}, tag=tag)
        self.budget.update(res.headers)
        if res.status_code != 200:
            raise RuntimeError(f"The Odds API {endpoint} returned {res.status_code}: {res.body[:300]!r}")
        return res

    async def events(self, sport: str) -> list[OddsEvent]:
        key = self.cfg.sport(sport)["theoddsapi_sport_key"]
        res = await self._get(sport, "events", f"/sports/{key}/events", {"dateFormat": "iso"}, costs_credits=False)
        return parse_events(res.json(), sport)

    async def event_odds(self, sport: str, event_id: str, markets: list[str], tag: str) -> tuple[list[PropQuote], Fetched]:
        key = self.cfg.sport(sport)["theoddsapi_sport_key"]
        params = {"regions": ",".join(self.p["regions"]), "markets": ",".join(markets),
                  "oddsFormat": self.p["odds_format"], "dateFormat": self.p["date_format"]}
        res = await self._get(sport, "event_odds", f"/sports/{key}/events/{event_id}/odds", params,
                              tag=f"{event_id}_{tag}")
        return parse_event_odds(res.json(), res.captured_at), res

    async def completed_event_ids(self, sport: str) -> set[str]:
        """Events the provider marks completed (costs 1 credit)."""
        key = self.cfg.sport(sport)["theoddsapi_sport_key"]
        res = await self._get(sport, "scores", f"/sports/{key}/scores", {"dateFormat": "iso", "daysFrom": 1})
        return {s["id"] for s in res.json() if s.get("completed")}
