"""Deterministic description/tag generation for memory bundles.

No LLM by default, matching the repo philosophy: descriptions are templated
from goal + verdict + errors + human rating so they are stable and testable.
"""

from __future__ import annotations

from typing import Any

from memory.memory_store import MemoryStore


class DeterministicDescriber:
    """Build ``description``/``tags`` from bundle fields via templating."""

    def summarize(
        self,
        context: dict[str, Any],
        response: dict[str, Any],
        results: dict[str, Any],
        human_feedback: dict[str, Any] | None,
    ) -> tuple[str, list[str]]:
        """Return ``(description, tags)`` for a bundle."""
        goal = str(context.get("goal", "")).strip() or "(no goal)"
        verdict = results.get("verdict", {})
        approved = bool(verdict.get("approved", False))
        errors = results.get("tool_errors", []) or []
        failure_type = verdict.get("failure_type")
        required_tools = verdict.get("required_tools", []) or []
        actual_tools = verdict.get("actual_tools", []) or []
        rating = (human_feedback or {}).get("rating")

        parts = [f"{goal}: {'succeeded' if approved else 'failed'}"]
        if failure_type:
            parts.append(str(failure_type))
        if actual_tools:
            parts.append("tools: " + ", ".join(str(item) for item in actual_tools))
        elif required_tools:
            parts.append("required: " + ", ".join(str(item) for item in required_tools))
        if errors:
            parts.append(f"{len(errors)} error(s)")
        if rating:
            parts.append(f"human: {rating}")
        description = ", ".join(parts) + "."

        tags = set(MemoryStore._keywords(goal))
        for call in response.get("tool_calls", []) or []:
            if isinstance(call, dict) and call.get("name"):
                tags.add(str(call["name"]).lower())
        for tool in [*required_tools, *actual_tools]:
            tags.add(str(tool).lower())
        if failure_type:
            tags.add(str(failure_type).lower())
        tags.add("success" if approved else "failure")
        if rating and rating != "good":
            tags.add("human-corrected")

        return description, sorted(tags)
