"""Provider-neutral shapes for odds data."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass


@dataclass(frozen=True)
class OddsEvent:
    provider: str
    event_id: str
    sport: str
    home_team: str          # provider's display name
    away_team: str
    commence_time_utc: dt.datetime


@dataclass(frozen=True)
class PropQuote:
    """One side of one player-prop line at one book, as seen in one snapshot."""

    book: str
    market: str
    player: str
    side: str               # "over" | "under"
    line: float | None
    price_american: float | None
    source_ts_utc: dt.datetime | None   # most specific provider timestamp (market-level if present, else book-level)
    book_ts_utc: dt.datetime | None
    captured_at_utc: dt.datetime


def parse_ts(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(dt.UTC)
