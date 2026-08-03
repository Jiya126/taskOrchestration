"""Memory agent for recalling and storing reviewer feedback."""

from dataclasses import dataclass
from typing import Any

from agents.robot_contracts import lesson_from_review
from memory.memory_store import MemoryStore
from memory.retrieval import MemoryContextPack, MemoryRetrievalRouter


@dataclass
class MemoryAgent:
    """Agent wrapper around the JSON-backed memory store."""

    store: MemoryStore
    retriever: MemoryRetrievalRouter | None = None
    name: str = "MemoryAgent"

    def __post_init__(self) -> None:
        """Default to hybrid retrieval while preserving the old store API."""
        if self.retriever is None:
            self.retriever = MemoryRetrievalRouter(
                legacy_store=self.store,
                bundle_store=self.store if _looks_like_bundle_store(self.store) else None,
            )

    def recall(self, goal: str) -> list[str]:
        """Recall previous reviewer feedback relevant to the goal."""
        if self.retriever is not None:
            return self.retriever.recall_feedback(goal)
        return self.store.recall_feedback(goal)

    def recall_context(self, goal: str) -> MemoryContextPack:
        """Return structured retrieval context for agents that can consume it."""
        if self.retriever is None:
            self.retriever = MemoryRetrievalRouter(legacy_store=self.store)
        return self.retriever.retrieve(goal)

    def recall_instruction_lines(self, goal: str) -> list[str]:
        """Return grouped, instruction-ready memory lines for planner/executor."""
        return self.recall_context(goal).to_instruction_lines()

    def remember(self, goal: str, review: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
        """Store reviewer feedback and final draft information."""
        feedback = [
            str(item)
            for item in review.get("feedback", [])
            if not _is_generic_success(str(item))
        ]
        lesson = lesson_from_review(review)
        if lesson and not _is_generic_success(lesson) and lesson not in feedback:
            feedback.append(lesson)
        recommended = str(review.get("recommended_next_instruction", "")).strip()
        if recommended and recommended not in feedback:
            feedback.append(recommended)
        entry = {
            "goal": goal,
            "reviewer_feedback": feedback,
            "approved": bool(review.get("approved", False)),
            "score": int(review.get("score", 0)),
            "draft_artifact_type": str(draft.get("artifact_type", "unknown")),
            "intent": dict(draft.get("intent", {}) or {}),
            "required_tools": list(review.get("required_tools", []) or draft.get("expected_tools", []) or []),
            "actual_tools": list(review.get("actual_tools", []) or draft.get("actual_tools", []) or []),
            "failure_type": review.get("failure_type"),
            "recommended_next_instruction": recommended,
        }
        if hasattr(self.store, "append"):
            self.store.append(entry)
        else:
            self.store.append_memory(entry)
        return entry


def _looks_like_bundle_store(store: Any) -> bool:
    """Avoid importing BundleStore just to detect the optional richer backend."""
    return hasattr(store, "iter_index") and hasattr(store, "read")


def _is_generic_success(text: str) -> bool:
    lowered = text.lower().strip()
    return lowered.startswith("execution succeeded") or lowered.startswith("completed ")
