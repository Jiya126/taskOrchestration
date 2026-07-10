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
        rating = (human_feedback or {}).get("rating")

        parts = [f"{goal}: {'succeeded' if approved else 'failed'}"]
        if errors:
            parts.append(f"{len(errors)} error(s)")
        if rating:
            parts.append(f"human: {rating}")
        description = ", ".join(parts) + "."

        tags = set(MemoryStore._keywords(goal))
        for call in response.get("tool_calls", []) or []:
            if isinstance(call, dict) and call.get("name"):
                tags.add(str(call["name"]).lower())
        tags.add("success" if approved else "failure")
        if rating and rating != "good":
            tags.add("human-corrected")

        return description, sorted(tags)
