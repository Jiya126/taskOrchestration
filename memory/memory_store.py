"""JSON-backed memory store for reviewer feedback."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Generic English words carry no topical signal, so matching on them makes
# unrelated goals look similar (e.g. "make robot stand" vs "make a landing
# page"). Robot-meaningful verbs like move/open/take are deliberately absent.
STOPWORDS: frozenset[str] = frozenset(
    {
        "about", "after", "again", "also", "another", "been", "before", "being",
        "both", "cannot", "could", "does", "doing", "done", "each", "else",
        "every", "from", "have", "having", "here", "into", "just", "like",
        "make", "made", "making", "more", "most", "must", "only", "other",
        "please", "same", "should", "some", "such", "than", "that", "their",
        "them", "then", "there", "these", "they", "this", "those", "very",
        "what", "when", "where", "which", "while", "will", "with", "without",
        "would", "your", "yours",
    }
)


class MemoryStore:
    """Persist and recall reviewer feedback in a JSON file."""

    def __init__(self, path: str | Path) -> None:
        """Initialize a memory store at the given path."""
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("[]\n", encoding="utf-8")

    def read_all(self) -> list[dict[str, Any]]:
        """Read all memory entries from disk."""
        raw = self.path.read_text(encoding="utf-8").strip() or "[]"
        data = json.loads(raw)
        if not isinstance(data, list):
            raise ValueError("Memory store must contain a JSON list.")
        return data

    def append(self, entry: dict[str, Any]) -> None:
        """Append one entry to memory."""
        entries = self.read_all()
        entries.append(entry)
        self.path.write_text(json.dumps(entries, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def recall_feedback(self, goal: str, limit: int = 3) -> list[str]:
        """Recall recent feedback with simple keyword overlap against the goal."""
        goal_terms = self._keywords(goal)
        recalled: list[str] = []
        for entry in reversed(self.read_all()):
            if goal_terms & self._keywords(str(entry.get("goal", ""))):
                recalled.extend(str(item) for item in entry.get("reviewer_feedback", []))
            if len(recalled) >= limit:
                break
        return recalled[:limit]

    @staticmethod
    def _keywords(text: str) -> set[str]:
        """Extract simple deterministic keywords from text."""
        tokens = {token.strip(".,:;!?()[]{}\"'").lower() for token in text.split() if len(token) > 3}
        return tokens - STOPWORDS
