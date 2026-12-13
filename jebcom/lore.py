"""Small true facts about parts and worlds for idle chatter (see lore.yaml). Editable while running."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import yaml

log = logging.getLogger("jebcom.lore")
LORE_PATH = Path(__file__).resolve().parent.parent / "lore.yaml"


class Lore:
    def __init__(self, path: Path = LORE_PATH):
        self.path = Path(path)
        self._mtime: Optional[float] = None
        self._parts: list = []
        self._worlds: dict = {}

    def _load(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            self._parts, self._worlds, self._mtime = [], {}, None
            return
        if mtime == self._mtime:
            return
        self._mtime = mtime
        try:
            data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
            parts = []
            for row in data.get("parts") or []:
                words = [str(w).lower() for w in row.get("match") or [] if str(w).strip()]
                line = str(row.get("line") or "").strip()
                if words and line:
                    parts.append((words, line))
            self._parts = parts
            self._worlds = {str(k): str(v).strip() for k, v in (data.get("worlds") or {}).items() if str(v).strip()}
        except (OSError, yaml.YAMLError, AttributeError, TypeError):
            log.warning("Could not read %s; no lore this time", self.path.name)
            self._parts, self._worlds = [], {}

    def part_notes(self, titles: list, used: set) -> list:
        """[(part title, line)] for parts on the ship whose line has not been used yet."""
        self._load()
        out, seen = [], set(used)
        for title in titles:
            low = title.lower()
            for words, line in self._parts:
                if line not in seen and any(w in low for w in words):
                    seen.add(line)
                    out.append((title, line))
        return out

    def world_note(self, name: str) -> Optional[str]:
        self._load()
        return self._worlds.get(name)
