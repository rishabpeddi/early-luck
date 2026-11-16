"""Append-only raw storage.

Every API response body is written byte-for-byte (gzipped) and never modified. A sidecar
`.meta.json` holds the SHA-256 of the uncompressed body, capture time, request params (secrets
removed) and credit headers. The meta file is written *after* the body, so a body without a meta
file marks an interrupted write and is detectable.
"""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SECRET_PARAM_NAMES = {"apikey", "api_key", "key", "x-api-key"}


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def iso(ts: dt.datetime) -> str:
    return ts.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def redact(params: dict[str, Any]) -> dict[str, Any]:
    return {k: ("<redacted>" if k.lower() in SECRET_PARAM_NAMES else v) for k, v in params.items()}


def _safe(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", part).strip("-") or "x"


@dataclass(frozen=True)
class RawRecord:
    body_path: Path
    meta_path: Path
    body_sha256: str


def write_raw(
    root: Path,
    *,
    provider: str,
    sport: str,
    endpoint: str,
    body: bytes,
    captured_at: dt.datetime,
    url: str,
    params: dict[str, Any],
    status_code: int,
    headers: dict[str, str],
    tag: str = "",
) -> RawRecord:
    """Write one response. Never overwrites: an existing name gets a numeric suffix."""
    day_dir = root / _safe(provider) / _safe(sport) / captured_at.astimezone(dt.UTC).strftime("%Y-%m-%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    stamp = captured_at.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    stem = "_".join(p for p in (stamp, _safe(endpoint), _safe(tag) if tag else "") if p)

    body_sha = hashlib.sha256(body).hexdigest()
    for n in range(1000):
        name = stem if n == 0 else f"{stem}_{n}"
        body_path = day_dir / f"{name}.json.gz"
        try:
            with open(body_path, "xb") as fh:
                fh.write(gzip.compress(body, mtime=0))
            break
        except FileExistsError:
            continue
    else:  # pragma: no cover
        raise RuntimeError(f"could not find a free filename for {stem}")

    meta = {
        "provider": provider,
        "sport": sport,
        "endpoint": endpoint,
        "captured_at_utc": iso(captured_at),
        "url": url,
        "params": redact(params),
        "status_code": status_code,
        "headers": headers,
        "body_sha256": body_sha,
        "body_bytes": len(body),
    }
    meta_path = body_path.with_name(body_path.name.removesuffix(".json.gz") + ".meta.json")
    with open(meta_path, "x", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2, sort_keys=True)
    return RawRecord(body_path=body_path, meta_path=meta_path, body_sha256=body_sha)


def read_raw(body_path: Path) -> tuple[bytes, dict[str, Any]]:
    """Read a stored response and verify its checksum."""
    body = gzip.decompress(body_path.read_bytes())
    meta_path = body_path.with_name(body_path.name.removesuffix(".json.gz") + ".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if hashlib.sha256(body).hexdigest() != meta["body_sha256"]:
        raise ValueError(f"checksum mismatch for {body_path}")
    return body, meta


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
