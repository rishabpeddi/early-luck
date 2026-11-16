"""Load prereg.yaml and compute its hash. The only place rules come from."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
PREREG_PATH = REPO_ROOT / "prereg" / "prereg.yaml"
DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
LOG_DIR = DATA_DIR / "logs"
DERIVED_DIR = DATA_DIR / "derived"
STATE_DIR = DATA_DIR / "state"
REPORTS_DIR = REPO_ROOT / "reports"

REQUIRED_KEYS = {"version", "timezone_local", "sports", "providers", "http", "mapping", "verification", "collector"}


def hash_bytes(raw: bytes) -> str:
    """SHA-256 with line endings normalized, so Windows checkouts hash the same as Linux CI."""
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


@dataclass(frozen=True)
class Config:
    raw: dict[str, Any]
    sha256: str
    path: Path

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    def sport(self, sport: str) -> dict[str, Any]:
        try:
            return self.raw["sports"][sport]
        except KeyError as e:
            raise ValueError(f"unknown sport {sport!r}; expected one of {sorted(self.raw['sports'])}") from e

    def provider(self, name: str) -> dict[str, Any]:
        return self.raw["providers"][name]


def load_config(path: Path = PREREG_PATH) -> Config:
    raw_bytes = path.read_bytes()
    data = yaml.safe_load(raw_bytes)
    missing = REQUIRED_KEYS - set(data)
    if missing:
        raise ValueError(f"prereg.yaml is missing sections: {sorted(missing)}")
    return Config(raw=data, sha256=hash_bytes(raw_bytes), path=path)


def api_key(env_var: str) -> str:
    """Read a secret from the environment or the gitignored .env file."""
    load_dotenv(REPO_ROOT / ".env")
    value = os.environ.get(env_var, "").strip()
    if not value:
        raise RuntimeError(f"{env_var} is not set. Copy .env.example to .env and add your key.")
    return value
