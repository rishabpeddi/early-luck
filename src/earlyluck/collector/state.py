"""Per-game progress file, so a restarted collector resumes instead of repeating or silently skipping steps.

Steps: pregame, q1_end, half (NBA) or inplay (NFL), final. Each step records a status:
  done | missed | failed | skipped | in_progress
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from earlyluck.collector.storage import iso, utcnow

TERMINAL = {"done", "missed", "failed", "skipped"}


@dataclass
class GameState:
    sport: str
    league_game_id: str
    odds_event_id: str
    start_utc: str
    steps: dict[str, dict[str, Any]] = field(default_factory=dict)
    path: Path | None = None

    @property
    def key(self) -> str:
        return f"{self.sport}:{self.league_game_id}"

    def status(self, step: str) -> str | None:
        return self.steps.get(step, {}).get("status")

    def finished(self, step: str) -> bool:
        return self.status(step) in TERMINAL

    def mark(self, step: str, status: str, **detail: Any) -> None:
        rec = self.steps.setdefault(step, {})
        rec.update({k: (iso(v) if hasattr(v, "astimezone") else v) for k, v in detail.items()})
        rec["status"] = status
        rec["updated_utc"] = iso(utcnow())
        self.save()

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = {k: v for k, v in asdict(self).items() if k != "path"}
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)  # atomic: a crash never leaves a half-written state file


def state_path(state_dir: Path, sport: str, league_game_id: str) -> Path:
    return state_dir / "games" / f"{sport}_{league_game_id}.json"


def load_state(state_dir: Path, sport: str, league_game_id: str, odds_event_id: str, start_utc: str) -> GameState:
    path = state_path(state_dir, sport, league_game_id)
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        st = GameState(**data)
        st.path = path
        if st.odds_event_id != odds_event_id:
            st.steps.setdefault("_notes", {}).setdefault("odds_event_id_changes", []).append(
                {"from": st.odds_event_id, "to": odds_event_id, "at": iso(utcnow())})
            st.odds_event_id = odds_event_id
            st.save()
        return st
    st = GameState(sport, league_game_id, odds_event_id, start_utc, path=path)
    st.save()
    return st
