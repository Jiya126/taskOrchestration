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
    metadata: dict[str, Any]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "KnowledgeRecord":
        return cls(
            record_id=str(data["id"]),
            kind=str(data.get("kind", "fact")),
            triggers=[str(item).lower() for item in data.get("triggers", [])],
            facts=[str(item) for item in data.get("facts", [])],
            metadata=dict(data.get("metadata", {})),
        )


class KnowledgeGraphStore:
    """Retrieve graph facts by deterministic trigger overlap."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        raw = self.path.read_text(encoding="utf-8")
        data = json.loads(raw)
        records = data.get("records")
        if not isinstance(records, list):
            raise ValueError("Knowledge graph JSON must contain a 'records' list.")
        self.records = [KnowledgeRecord.from_dict(record) for record in records]

    @classmethod
    def default(cls) -> "KnowledgeGraphStore":
        """Load the built-in robot knowledge graph."""
        return cls(Path(__file__).with_name("robot_knowledge.json"))

    def search(self, query: MemoryQuery, limit: int = 8) -> list[RetrievedMemory]:
        """Return graph facts relevant to the parsed goal."""
        items: list[RetrievedMemory] = []
        goal_text = query.goal.lower()
        for record in self.records:
            score = self._score_record(query, goal_text, record)
            if score <= 0:
                continue
            for fact in record.facts:
                items.append(
                    RetrievedMemory(
                        text=fact,
                        source=f"graph:{record.kind}",
                        score=score + self._fact_bonus(query, fact),
                        reason=f"matched graph record {record.record_id}",
                        metadata={"record_id": record.record_id, **record.metadata},
                    )
                )
        return sorted(items, key=lambda item: (-item.score, item.text))[:limit]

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
