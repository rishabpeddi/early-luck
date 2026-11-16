"""NBA live play-by-play (nba_api live endpoints) and checkpoint detection.

Observed on 2026-11-15 (OKC @ SAC): period boundaries appear as actionType="period" with
subType "start"/"end"; the first action of the next period can be stamped *before* its
"period start" marker (substitutions), so `next_action_utc` is the earliest timeActual of any
action in the next period, not the marker. Before tip the endpoint returns an empty body.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass
from typing import Any

from earlyluck.sources.odds_base import parse_ts


@dataclass(frozen=True)
class PeriodBoundary:
    period: int
    end_utc: dt.datetime | None          # timeActual of the period-end action
    next_action_utc: dt.datetime | None  # earliest timeActual of any action in period + 1


def period_boundary(actions: list[dict[str, Any]], period: int) -> PeriodBoundary:
    end = None
    nxt = None
    for a in actions:
        ts = parse_ts(a.get("timeActual"))
        if ts is None:
            continue
        p = a.get("period")
        if p == period and a.get("actionType") == "period" and a.get("subType") == "end":
            end = ts if end is None else min(end, ts)
        elif p == period + 1:
            nxt = ts if nxt is None else min(nxt, ts)
    return PeriodBoundary(period, end, nxt)


def game_over(actions: list[dict[str, Any]]) -> bool:
    return any(a.get("actionType") == "game" and a.get("subType") == "end" for a in actions)


@dataclass(frozen=True)
class Pbp:
    payload: dict[str, Any]
    raw: bytes            # response body exactly as received (saved to raw storage)
    url: str


def _fetch_pbp_sync(game_id: str) -> Pbp | None:
    from nba_api.live.nba.endpoints import playbyplay

    try:
        pb = playbyplay.PlayByPlay(game_id)
        return Pbp(pb.get_dict(), pb.get_response().encode("utf-8"), pb.get_request_url())
    except ValueError:  # JSONDecodeError: feed not published yet (before tip)
        return None


async def fetch_pbp(game_id: str) -> Pbp | None:
    """Full live play-by-play, or None if the game has no feed yet."""
    return await asyncio.to_thread(_fetch_pbp_sync, game_id)


def actions_of(pbp: Pbp | None) -> list[dict[str, Any]]:
    return (((pbp.payload if pbp else None) or {}).get("game") or {}).get("actions") or []
