"""MemoryBundle: one self-describing record of a single task execution.

The bundle is the single data contract shared by the collector (writes) and
the future injector (reads). Stored as one JSON file per bundle so records are
diff-able, portable, and individually deletable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

SCHEMA_VERSION = 1


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class MemoryBundle:
    """One discrete, self-describing memory of a single task execution."""

    context: dict[str, Any]
    response: dict[str, Any]
    results: dict[str, Any]
    lesson: dict[str, Any] = field(default_factory=dict)
    human_feedback: dict[str, Any] | None = None
    provenance: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    tags: list[str] = field(default_factory=list)
    tenant_id: str = ""
    bundle_id: str = field(default_factory=lambda: str(uuid4()))
    schema_version: int = SCHEMA_VERSION
    created_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain JSON-compatible dict."""
        return {
            "bundle_id": self.bundle_id,
            "schema_version": self.schema_version,
            "created_at": self.created_at,
            "tenant_id": self.tenant_id,
            "description": self.description,
            "tags": list(self.tags),
            "context": self.context,
            "response": self.response,
            "results": self.results,
            "lesson": dict(self.lesson),
            "human_feedback": self.human_feedback,
            "provenance": self.provenance,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MemoryBundle":
        """Deserialize from a dict produced by :meth:`to_dict`."""
        return cls(
            bundle_id=str(data["bundle_id"]),
            schema_version=int(data.get("schema_version", SCHEMA_VERSION)),
            created_at=str(data["created_at"]),
            tenant_id=str(data.get("tenant_id", "")),
            description=str(data.get("description", "")),
            tags=list(data.get("tags", [])),
            context=dict(data.get("context", {})),
            response=dict(data.get("response", {})),
            results=dict(data.get("results", {})),
            lesson=dict(data.get("lesson", {})),
            human_feedback=data.get("human_feedback"),
            provenance=dict(data.get("provenance", {})),
        )

    def index_row(self) -> dict[str, Any]:
        """Lightweight row for ``index.json`` so ranking never opens every file."""
        verdict = self.results.get("verdict", {}) if isinstance(self.results, dict) else {}
        human = self.human_feedback or {}
        return {
            "bundle_id": self.bundle_id,
            "description": self.description,
            "tags": list(self.tags),
            "created_at": self.created_at,
            "tenant_id": self.tenant_id,
            "approved": bool(verdict.get("approved", False)),
            "human_rating": human.get("rating"),
            "lesson_type": self.lesson.get("failure_type") or self.lesson.get("outcome"),
        }
