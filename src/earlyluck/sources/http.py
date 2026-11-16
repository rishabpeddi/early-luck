"""Shared HTTP fetch (sync and async): retries with exponential backoff + jitter, raw capture of every response."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from earlyluck.collector.storage import RawRecord, append_jsonl, iso, redact, utcnow, write_raw
from earlyluck.config import LOG_DIR, RAW_DIR, Config

RETRY_STATUS = {429, 500, 502, 503, 504}
# Response headers worth keeping (credit accounting, rate limits). Everything else is dropped.
KEEP_HEADER_PREFIXES = ("x-requests", "x-ratelimit", "ratelimit", "retry-after", "date", "content-type")


@dataclass
class Fetched:
    status_code: int
    body: bytes
    headers: dict[str, str]
    captured_at: dt.datetime
    raw: RawRecord | None

    def json(self) -> Any:
        return json.loads(self.body)


def _kept_headers(headers: httpx.Headers) -> dict[str, str]:
    return {k.lower(): v for k, v in headers.items() if k.lower().startswith(KEEP_HEADER_PREFIXES)}


def _backoff(cfg: Config, attempt: int, resp: httpx.Response | None) -> float:
    wait = cfg["http"]["backoff_base_seconds"] * (2**attempt) * (0.5 + random.random())
    if resp is not None and resp.headers.get("retry-after", "").isdigit():
        wait = max(wait, float(resp.headers["retry-after"]))
    return wait


def _log_retry(log_dir: Path, provider: str, endpoint: str, attempt: int, resp, exc) -> None:
    append_jsonl(log_dir / "collector_log.jsonl", {
        "ts_utc": iso(utcnow()), "level": "warn", "event": "http_retry", "provider": provider,
        "endpoint": endpoint, "attempt": attempt + 1,
        "detail": f"status={resp.status_code}" if resp is not None else repr(exc),
    })


def _record(resp: httpx.Response, *, provider, sport, endpoint, params, tag, save, raw_root, log_dir) -> Fetched:
    captured_at = utcnow()
    kept = _kept_headers(resp.headers)
    raw = None
    if save:
        raw = write_raw(
            raw_root, provider=provider, sport=sport, endpoint=endpoint, body=resp.content,
            captured_at=captured_at, url=str(resp.url.copy_with(query=None)), params=params,
            status_code=resp.status_code, headers=kept, tag=tag,
        )
    append_jsonl(log_dir / "credit_log.jsonl", {
        "ts_utc": iso(captured_at), "provider": provider, "sport": sport, "endpoint": endpoint,
        "params": redact(params), "status": resp.status_code,
        "cost": kept.get("x-requests-last"), "used": kept.get("x-requests-used"),
        "remaining": kept.get("x-requests-remaining"),
    })
    return Fetched(resp.status_code, resp.content, kept, captured_at, raw)


def fetch(
    cfg: Config, client: httpx.Client, *, provider: str, sport: str, endpoint: str, url: str,
    params: dict[str, Any] | None = None, headers: dict[str, str] | None = None, tag: str = "",
    save: bool = True, raw_root: Path = RAW_DIR, log_dir: Path = LOG_DIR,
) -> Fetched:
    params = params or {}
    resp, exc = None, None
    for attempt in range(cfg["http"]["max_retries"] + 1):
        try:
            resp, exc = client.get(url, params=params, headers=headers, timeout=cfg["http"]["timeout_seconds"]), None
        except httpx.HTTPError as e:
            resp, exc = None, e
        if (resp is not None and resp.status_code not in RETRY_STATUS) or attempt == cfg["http"]["max_retries"]:
            break
        _log_retry(log_dir, provider, endpoint, attempt, resp, exc)
        time.sleep(_backoff(cfg, attempt, resp))
    if resp is None:
        raise RuntimeError(f"{provider} {endpoint} failed after retries: {exc!r}")
    return _record(resp, provider=provider, sport=sport, endpoint=endpoint, params=params, tag=tag,
                   save=save, raw_root=raw_root, log_dir=log_dir)


async def afetch(
    cfg: Config, client: httpx.AsyncClient, *, provider: str, sport: str, endpoint: str, url: str,
    params: dict[str, Any] | None = None, headers: dict[str, str] | None = None, tag: str = "",
    save: bool = True, raw_root: Path = RAW_DIR, log_dir: Path = LOG_DIR,
) -> Fetched:
    params = params or {}
    resp, exc = None, None
    for attempt in range(cfg["http"]["max_retries"] + 1):
        try:
            resp = await client.get(url, params=params, headers=headers, timeout=cfg["http"]["timeout_seconds"])
            exc = None
        except httpx.HTTPError as e:
            resp, exc = None, e
        if (resp is not None and resp.status_code not in RETRY_STATUS) or attempt == cfg["http"]["max_retries"]:
            break
        _log_retry(log_dir, provider, endpoint, attempt, resp, exc)
        await asyncio.sleep(_backoff(cfg, attempt, resp))
    if resp is None:
        raise RuntimeError(f"{provider} {endpoint} failed after retries: {exc!r}")
    return _record(resp, provider=provider, sport=sport, endpoint=endpoint, params=params, tag=tag,
                   save=save, raw_root=raw_root, log_dir=log_dir)
