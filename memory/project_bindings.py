"""Persist which memory packs are active for a RoboViewer project."""

from __future__ import annotations

import json
import tempfile
import threading
from pathlib import Path
from typing import Any


class ProjectPackBindings:
    """JSON map of project_id -> pack id list."""

    def __init__(self, path: str | Path = "memory/packs/project_bindings.json") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def get(self, project_id: str) -> list[str] | None:
        """Return pack ids for a project, or None if the project has no binding."""
        data = self._read()
        if project_id not in data:
            return None
        values = data.get(project_id) or []
        return [str(item).strip() for item in values if str(item).strip()]

    def set(self, project_id: str, pack_ids: list[str]) -> list[str]:
        cleaned = [str(item).strip() for item in pack_ids if str(item).strip()]
        # de-dupe preserve order
        seen: set[str] = set()
        ordered: list[str] = []
        for pack_id in cleaned:
            if pack_id not in seen:
                seen.add(pack_id)
                ordered.append(pack_id)
        with self._lock:
            data = self._read()
            data[project_id] = ordered
            self._write(data)
        return ordered

    def _read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=str(self.path.parent), delete=False
        ) as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            tmp = handle.name
        Path(tmp).replace(self.path)
