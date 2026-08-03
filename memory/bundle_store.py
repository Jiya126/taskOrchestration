"""Discrete on-disk store for :class:`memory.bundle.MemoryBundle` records.

Layout:
    <root>/<bundle_id>.json   one file per bundle (atomic write)
    <root>/index.json         lightweight rows for retrieval/ranking

Also implements the existing :class:`memory.base.MemoryBackend` interface so it
can be dropped into ``SwarmOrchestrator`` alongside/behind the current store.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterator

from memory.base import MemoryBackend
from memory.bundle import MemoryBundle
from memory.memory_store import MemoryStore


class BundleStore(MemoryBackend):
    """Persist memory bundles as discrete JSON files plus a shared index."""

    def __init__(self, root: str | Path = "memory/bundles") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / "index.json"
        # ponytail: one process-wide lock + whole-index rewrite is O(n) per
        # write. Fine for a prototype's bundle counts; upgrade path is an
        # append-only index or SQLite if this ever gets hot.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Core bundle API
    # ------------------------------------------------------------------
    def write(self, bundle: MemoryBundle) -> Path:
        """Atomically persist a bundle and upsert its index row."""
        path = self._bundle_path(bundle.bundle_id)
        with self._lock:
            self._atomic_write_json(path, bundle.to_dict())
            rows = [row for row in self._read_index() if row["bundle_id"] != bundle.bundle_id]
            rows.append(bundle.index_row())
            self._atomic_write_json(self.index_path, rows)
        return path

    def read(self, bundle_id: str) -> MemoryBundle:
        """Load one bundle by id."""
        raw = self._bundle_path(bundle_id).read_text(encoding="utf-8")
        return MemoryBundle.from_dict(json.loads(raw))

    def iter_index(self) -> Iterator[dict[str, Any]]:
        """Yield index rows (newest last, insertion order)."""
        with self._lock:
            rows = self._read_index()
        yield from rows

    def search(
        self,
        tags: list[str] | None = None,
        keywords: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Return index rows matching any given tag or keyword, newest first."""
        want_tags = {t.lower() for t in (tags or [])}
        want_words = MemoryStore._keywords(keywords or "")
        matches: list[dict[str, Any]] = []
        with self._lock:
            rows = self._read_index()
        for row in reversed(rows):
            row_tags = {str(t).lower() for t in row.get("tags", [])}
            row_words = MemoryStore._keywords(str(row.get("description", "")))
            if (want_tags & row_tags) or (want_words & (row_words | row_tags)):
                matches.append(row)
            if len(matches) >= limit:
                break
        return matches

    def delete(self, bundle_id: str) -> None:
        """Remove a bundle file and its index row (memory is reversible)."""
        with self._lock:
            self._bundle_path(bundle_id).unlink(missing_ok=True)
            rows = [row for row in self._read_index() if row["bundle_id"] != bundle_id]
            self._atomic_write_json(self.index_path, rows)

    # ------------------------------------------------------------------
    # MemoryBackend interface (drop-in behind the current store)
    # ------------------------------------------------------------------
    def append_memory(self, entry: dict[str, Any]) -> None:
        """Wrap a legacy ``{goal, reviewer_feedback, ...}`` entry into a bundle."""
        goal = str(entry.get("goal", ""))
        feedback = [str(item) for item in entry.get("reviewer_feedback", [])]
        approved = bool(entry.get("approved", False))
        bundle = MemoryBundle(
            context={"goal": goal},
            response={},
            results={
                "verdict": {
                    "approved": approved,
                    "score": int(entry.get("score", 0)),
                    "feedback": feedback,
                    "failure_type": entry.get("failure_type"),
                    "required_tools": list(entry.get("required_tools", []) or []),
                    "actual_tools": list(entry.get("actual_tools", []) or []),
                    "recommended_next_instruction": entry.get("recommended_next_instruction", ""),
                }
            },
            lesson={
                "intent": dict(entry.get("intent", {}) or {}),
                "outcome": "success" if approved else "failure",
                "required_tools": list(entry.get("required_tools", []) or []),
                "actual_tools": list(entry.get("actual_tools", []) or []),
                "failure_type": entry.get("failure_type"),
                "recommended_next_instruction": entry.get("recommended_next_instruction", ""),
            },
            provenance={"source": "legacy_append_memory"},
            description=goal,
            tags=sorted(MemoryStore._keywords(goal)),
        )
        self.write(bundle)

    def recall_feedback(self, goal: str, limit: int = 3) -> list[str]:
        """Recall verifier feedback + human notes from keyword-matched bundles."""
        recalled: list[str] = []
        for row in self.search(keywords=goal, limit=limit):
            bundle = self.read(row["bundle_id"])
            verdict = bundle.results.get("verdict", {})
            recalled.extend(str(item) for item in verdict.get("feedback", []))
            note = (bundle.human_feedback or {}).get("note")
            if note:
                recalled.append(f"Human note: {note}")
            if len(recalled) >= limit:
                break
        return recalled[:limit]

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _bundle_path(self, bundle_id: str) -> Path:
        return self.root / f"{bundle_id}.json"

    def _read_index(self) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            return []
        raw = self.index_path.read_text(encoding="utf-8").strip() or "[]"
        return json.loads(raw)

    def _atomic_write_json(self, path: Path, payload: Any) -> None:
        """Write JSON via temp file + os.replace so readers never see partials."""
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.write("\n")
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise
