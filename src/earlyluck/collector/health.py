"""Heartbeat file + alerts.

Alerts always go to collector_log. If NTFY_TOPIC is set in .env, they are also pushed to
https://ntfy.sh/<topic> (free phone push). The alert channel is the owner's choice; nothing is
sent anywhere unless that variable is set.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import httpx

from earlyluck.collector.context import Ctx
from earlyluck.collector.storage import iso


class Alerter:
    def __init__(self, ctx_log, repeat_minutes: float, now) -> None:
        self.log = ctx_log
        self.repeat = dt.timedelta(minutes=repeat_minutes)
        self.now = now
        self.last_sent: dict[str, dt.datetime] = {}
        self.topic = os.environ.get("NTFY_TOPIC", "").strip()

    def __call__(self, key: str, message: str) -> None:
        now = self.now()
        if key in self.last_sent and now - self.last_sent[key] < self.repeat:
            return
        self.last_sent[key] = now
        self.log("alert", level="error", key=key, message=message)
        if self.topic:
            try:
                httpx.post(f"https://ntfy.sh/{self.topic}", content=message.encode("utf-8"),
                           headers={"Title": "early-luck collector"}, timeout=10)
            except httpx.HTTPError as e:
                self.log("alert_send_fail", level="warn", error=repr(e)[:200])


def stale_games(ctx: Ctx, stale_after: dt.timedelta) -> list[str]:
    """Active games with no successful poll (odds or play-by-play) within `stale_after`."""
    now = ctx.now()
    out = []
    for key in sorted(ctx.health.active):
        last = ctx.health.last_ok_by_game.get(key)
        if last is None or now - last > stale_after:
            out.append(key)
    return out


def write_heartbeat(ctx: Ctx, path: Path, budget=None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "ts_utc": iso(ctx.now()),
        "last_ok_utc": iso(ctx.health.last_ok_utc) if ctx.health.last_ok_utc else None,
        "active_games": sorted(ctx.health.active),
        "credits_used": getattr(budget, "used", None),
        "credits_remaining": getattr(budget, "remaining", None),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_heartbeat(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None
