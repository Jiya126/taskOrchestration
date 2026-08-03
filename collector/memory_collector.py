"""Pipeline 2: assemble and persist one MemoryBundle per orchestrated run.

Everything except ``human_feedback`` is captured automatically from the
orchestrator's ``RunContext`` and public ``result`` dict.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from collector.describer import DeterministicDescriber
from collector.feedback_prompter import NoopFeedbackPrompter
from agents.robot_contracts import lesson_from_review
from memory.bundle import MemoryBundle
from memory.bundle_store import BundleStore


@dataclass
class MemoryCollector:
    """Collect context/response/results + human feedback into one bundle."""

    bundle_store: BundleStore
    feedback_prompter: Any = field(default_factory=NoopFeedbackPrompter)
    describer: Any = field(default_factory=DeterministicDescriber)

    def collect(self, run_context: Any, result: dict[str, Any]) -> MemoryBundle:
        """Assemble a bundle from a completed run and write it to the store."""
        draft = result.get("draft", {}) or {}
        review = result.get("review", {}) or {}

        context = {
            "goal": getattr(run_context, "goal", result.get("goal", "")),
            "normalized_brief": getattr(run_context, "normalized_brief", ""),
            "task_graph": result.get("task_graph", {}),
            "injected_memory_ids": list(getattr(run_context, "injected_memory_ids", [])),
            "robot_config_digest": dict(getattr(run_context, "robot_config_digest", {})),
        }

        response = {
            "instruction_sent": draft.get("instruction", draft.get("goal", "")),
            "attempts": int(result.get("attempts", 1)),
            "tool_calls": draft.get("tool_calls", []) or [],
            "transcript": draft.get("transcript", []) or [],
        }

        results = {
            "tool_results": draft.get("tool_results", []) or [],
            "tool_errors": draft.get("tool_errors", []) or [],
            "verdict": {
                "approved": bool(review.get("approved", False)),
                "score": int(review.get("score", 0)),
                "feedback": list(review.get("feedback", [])),
                "failure_type": review.get("failure_type"),
                "required_tools": list(review.get("required_tools", []) or []),
                "actual_tools": list(review.get("actual_tools", []) or []),
                "observations": dict(review.get("observations", {}) or {}),
                "lesson": lesson_from_review(review),
                "recommended_next_instruction": review.get("recommended_next_instruction", ""),
            },
            "telemetry": list(getattr(run_context, "telemetry", [])),
        }

        human_feedback = self.feedback_prompter.request(run_context)
        lesson = _build_lesson(draft, review, results)
        description, tags = self.describer.summarize(context, response, results, human_feedback)

        run_record = result.get("run_record", {}) or {}
        provenance = {
            "trace_id": getattr(run_context, "trace_id", ""),
            "structured_run_id": result.get("structured_run_id", ""),
            "run_record_id": run_record.get("run_id", ""),
            "event_count": len(result.get("event_log", [])),
            "source": "auto",
        }

        bundle = MemoryBundle(
            context=context,
            response=response,
            results=results,
            lesson=lesson,
            human_feedback=human_feedback,
            provenance=provenance,
            description=description,
            tags=tags,
            tenant_id=getattr(run_context, "tenant_id", ""),
        )
        self.bundle_store.write(bundle)
        return bundle


def _build_lesson(
    draft: dict[str, Any],
    review: dict[str, Any],
    results: dict[str, Any],
) -> dict[str, Any]:
    """Build a compact, reusable lesson alongside the raw run bundle."""
    approved = bool(review.get("approved", False))
    failure_type = review.get("failure_type")
    observations = dict(review.get("observations", {}) or draft.get("observations", {}) or {})
    outcome = "success" if approved else "failure"
    if observations.get("gripper_mode") == "logical":
        outcome = "logical-only" if approved else outcome
    return {
        "intent": dict(draft.get("intent", {}) or {}),
        "outcome": outcome,
        "required_tools": list(review.get("required_tools", []) or draft.get("expected_tools", []) or []),
        "actual_tools": list(review.get("actual_tools", []) or draft.get("actual_tools", []) or []),
        "observations": observations,
        "failure_type": failure_type,
        "lesson": lesson_from_review(review),
        "recommended_next_instruction": review.get("recommended_next_instruction", ""),
        "tool_errors": list(results.get("tool_errors", []) or []),
    }
