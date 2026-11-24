"""Everything a game task needs, injected so tests can swap in fakes and a fake clock."""

from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from earlyluck.collector.storage import append_jsonl, iso, utcnow, write_raw
from earlyluck.config import LOG_DIR, RAW_DIR, STATE_DIR, Config
from earlyluck.sources.odds_base import OddsEvent, PropQuote


class OddsClient(Protocol):
    async def events(self, sport: str) -> list[OddsEvent]: ...
    async def event_odds(self, sport: str, event_id: str, markets: list[str], tag: str) -> tuple[list[PropQuote], Any]: ...


@dataclass(frozen=True)
class PlannedGame:
    sport: str
    league_game_id: str
    odds_event_id: str
    home: str
    away: str
    start_utc: dt.datetime

    @property
    def key(self) -> str:
        return f"{self.sport}:{self.league_game_id}"


@dataclass
class Health:
    last_ok_utc: dt.datetime | None = None
    last_ok_by_game: dict[str, dt.datetime] = field(default_factory=dict)
    active: set[str] = field(default_factory=set)

    def ok(self, game_key: str, now: dt.datetime) -> None:
        self.last_ok_utc = now
        self.last_ok_by_game[game_key] = now


@dataclass
class Ctx:
    cfg: Config
    odds: OddsClient
    pbp: Callable[[str], Awaitable[Any]]   # game_id -> sources.nba_live.Pbp | None
    now: Callable[[], dt.datetime] = utcnow
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    raw_root: Path = RAW_DIR
    log_dir: Path = LOG_DIR
    state_dir: Path = STATE_DIR
    health: Health = field(default_factory=Health)
    listed_events: dict[str, set[str] | None] = field(default_factory=dict)   # sport -> odds event ids (None = unknown)
    completed_events: set[str] = field(default_factory=set)                   # odds event ids marked completed
    alert: Callable[[str, str], None] = lambda key, msg: None

    def log(self, event: str, *, level: str = "info", sport: str = "", game: str = "", **detail: Any) -> None:
        append_jsonl(self.log_dir / "collector_log.jsonl", {
            "ts_utc": iso(self.now()), "level": level, "event": event, "sport": sport, "game_id": game,
            "detail": detail,
        })

    async def sleep_until(self, t: dt.datetime, chunk_seconds: float = 30.0) -> None:
        """Sleep until wall-clock time `t`, in short chunks. A single long sleep is timed on a clock that can
        stop while the laptop sleeps, so after waking it could overshoot by hours; chunks re-check the wall clock."""
        while (delay := (t - self.now()).total_seconds()) > 0:
            await self.sleep(min(delay, chunk_seconds))

    def save_pbp(self, sport: str, game_id: str, pbp: Any, tag: str) -> None:
        """Save a live play-by-play response byte-for-byte (`pbp` is a sources.nba_live.Pbp)."""
        if pbp is None:
            return
        write_raw(self.raw_root, provider="nba_live", sport=sport, endpoint="playbyplay", body=pbp.raw,
                  captured_at=self.now(), url=pbp.url, params={"game_id": game_id},
                  status_code=200, headers={}, tag=f"{game_id}_{tag}")
