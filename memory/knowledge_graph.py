"""Small JSON-backed knowledge graph for robot memory retrieval."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from memory.memory_store import MemoryStore
from memory.retrieval import MemoryQuery, RetrievedMemory


@dataclass(frozen=True)
class KnowledgeRecord:
    """One graph neighborhood that can be recalled as facts."""

    record_id: str
    kind: str
    triggers: list[str]
    facts: list[str]
    facts_by_backend: dict[str, list[str]]
    tool_options: dict[str, list[str]]
    metadata: dict[str, Any]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "KnowledgeRecord":
        return cls(
            record_id=str(data["id"]),
            kind=str(data.get("kind", "fact")),
            triggers=[str(item).lower() for item in data.get("triggers", [])],
            facts=[str(item) for item in data.get("facts", [])],
            facts_by_backend=_normalize_backend_map(data.get("facts_by_backend", {})),
            tool_options=_normalize_backend_map(data.get("tool_options", {})),
            metadata=dict(data.get("metadata", {})),
        )


class KnowledgeGraphStore:
    """Retrieve graph facts by deterministic trigger overlap."""

    def __init__(self, path: str | Path, *, backend: str | None = None) -> None:
        self.path = Path(path)
        self.backend = _normalize_backend(backend)
        raw = self.path.read_text(encoding="utf-8")
        data = json.loads(raw)
        records = data.get("records")
        if not isinstance(records, list):
            raise ValueError("Knowledge graph JSON must contain a 'records' list.")
        self.records = [KnowledgeRecord.from_dict(record) for record in records]

    @classmethod
    def default(cls, *, backend: str | None = None) -> "KnowledgeGraphStore":
        """Load the built-in robot knowledge graph."""
        return cls(Path(__file__).with_name("robot_knowledge.json"), backend=backend)

    def search(self, query: MemoryQuery, limit: int = 8) -> list[RetrievedMemory]:
        """Return graph facts relevant to the parsed goal."""
        items: list[RetrievedMemory] = []
        goal_text = query.goal.lower()
        for record in self.records:
            if not self._supports_backend(record):
                continue
            score = self._score_record(query, goal_text, record)
            if score <= 0:
                continue
            tools = self._tools_for_backend(record)
            for fact in self._facts_for_backend(record):
                items.append(
                    RetrievedMemory(
                        text=fact,
                        source=f"graph:{record.kind}",
                        score=score + self._fact_bonus(query, fact),
                        reason=f"matched graph record {record.record_id}",
                        metadata={
                            "record_id": record.record_id,
                            "kind": record.kind,
                            "tools": tools,
                            **record.metadata,
                        },
                    )
                )
        return sorted(items, key=lambda item: (-item.score, item.text))[:limit]

    def _supports_backend(self, record: KnowledgeRecord) -> bool:
        """Return True when a record applies to the active backend."""
        if self.backend is None:
            return True
        if record.tool_options and self.backend not in record.tool_options:
            return False
        if record.facts_by_backend and not record.facts and self.backend not in record.facts_by_backend:
            return False
        return True

    def _facts_for_backend(self, record: KnowledgeRecord) -> list[str]:
        """Return common facts plus active-backend facts."""
        facts = list(record.facts)
        if self.backend is not None:
            facts.extend(record.facts_by_backend.get(self.backend, []))
        elif record.facts_by_backend:
            for values in record.facts_by_backend.values():
                facts.extend(values)
        return facts

    def _tools_for_backend(self, record: KnowledgeRecord) -> list[str]:
        """Return tool names valid for the active backend."""
        if self.backend is None:
            tools: list[str] = []
            for values in record.tool_options.values():
                for tool in values:
                    if tool not in tools:
                        tools.append(tool)
            return tools
        return list(record.tool_options.get(self.backend, []))

    @staticmethod
    def _score_record(query: MemoryQuery, goal_text: str, record: KnowledgeRecord) -> float:
        score = 0.0
        trigger_terms = set()
        trigger_keywords = set()
        for trigger in record.triggers:
            trigger_terms.update(
                token.strip(".,:;!?()[]{}\"'")
                for token in trigger.replace("-", " ").split()
                if token.strip(".,:;!?()[]{}\"'")
            )
            trigger_keywords.update(MemoryStore._keywords(trigger))
            if trigger and trigger in goal_text:
                score += 18.0

        score += 8.0 * len(query.keywords & trigger_keywords)
        score += 4.0 * len(query.terms & trigger_terms)
        if query.action and query.action in trigger_terms:
            score += 5.0
        if query.target and query.target in trigger_terms:
            score += 5.0
        if query.direction and query.direction in trigger_terms:
            score += 6.0
        if query.error_terms and query.error_terms & trigger_terms:
            score += 8.0
        return score

    @staticmethod
    def _fact_bonus(query: MemoryQuery, fact: str) -> float:
        fact_terms = {
            token.strip(".,:;!?()[]{}\"'").lower()
            for token in fact.replace("-", " ").split()
            if token.strip(".,:;!?()[]{}\"'")
        }
        return 2.0 * len(query.terms & fact_terms)


def _normalize_backend_map(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        return {}
    normalized: dict[str, list[str]] = {}
    for backend, raw_items in value.items():
        backend_name = _normalize_backend(str(backend))
        if backend_name is None:
            continue
        if isinstance(raw_items, str):
            items = [raw_items]
        elif isinstance(raw_items, list):
            items = raw_items
        else:
            items = []
        normalized[backend_name] = [str(item) for item in items]
    return normalized


def _normalize_backend(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    return normalized or None
