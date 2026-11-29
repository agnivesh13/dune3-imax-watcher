"""Small JSON-backed store so alerts survive container restarts and aren't repeated."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


class State:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict = {"alerts": {}, "last_heartbeat": 0, "blocked_streak": 0}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass  # corrupt state: start fresh rather than crash

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def last_alert(self, key: str) -> float:
        return float(self.data["alerts"].get(key, 0))

    def mark_alert(self, key: str) -> None:
        self.data["alerts"][key] = time.time()
        self.save()
