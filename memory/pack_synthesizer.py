"""Deterministic synthesizer: training MCQ feedback → pack knowledge.json."""

from __future__ import annotations

import re
from typing import Any


def synthesize_pack_knowledge(
    steps: list[dict[str, Any]],
    *,
    application: str = "custom",
    pack_id: str = "",
    pack_name: str = "",
    building_description: str = "",
    goals: list[str] | None = None,
) -> dict[str, Any]:
    """Build a knowledge graph payload from labeled training steps + pack context.

    Each step is expected to contain:
      goal, actual_tools, preferred_tools, tools_correct,
      outcome (yes|partial|no), response_accuracy
    """
    records: list[dict[str, Any]] = []
    context_record = _context_record(
        pack_id=pack_id,
        pack_name=pack_name,
        application=application,
        building_description=building_description,
        goals=goals or [],
    )
    if context_record is not None:
        records.append(context_record)

    for index, step in enumerate(steps):
        goal = str(step.get("goal") or "").strip()
        if not goal:
            continue
        preferred = _clean_tools(step.get("preferred_tools") or [])
        actual = _clean_tools(step.get("actual_tools") or [])
        tools_correct = bool(step.get("tools_correct", False))
        if tools_correct and not preferred:
            preferred = list(actual)
        if not preferred:
            continue

        avoid = _avoid_tools(actual, preferred)
        outcome = str(step.get("outcome") or "partial").strip().lower()
        weak = outcome in {"partial", "no"}
        triggers = _triggers_from_goal(goal)
        record_id = f"pack.{pack_id or 'training'}.step{index + 1}"
        sequence = " → ".join(preferred)
        facts = [
            (
                f'For goals like "{_short_goal(goal)}", call tools in order: '
                f"{sequence}."
            )
        ]
        if weak:
            facts.append(
                f'Prior run for "{_short_goal(goal)}" was marked {outcome}; '
                "prefer the listed tool sequence strictly."
            )

        records.append(
            {
                "id": record_id,
                "kind": "workflow",
                "triggers": triggers,
                "facts": facts,
                "tool_options": {
                    "roboviewer": list(preferred),
                    "lerobot": list(preferred),
                },
                "metadata": {
                    "category": "do",
                    "application": application,
                    "pack_id": pack_id,
                    "preferred_tools": preferred,
                    "avoid_tools": avoid,
                    "outcome": outcome,
                    "tools_correct": tools_correct,
                    "goal": goal,
                },
            }
        )
        if avoid:
            records.append(
                {
                    "id": f"{record_id}.avoid",
                    "kind": "workflow_avoid",
                    "triggers": triggers,
                    "facts": [
                        f'Avoid: {", ".join(avoid)} when handling "{_short_goal(goal)}".'
                    ],
                    "tool_options": {},
                    "metadata": {
                        "category": "avoid",
                        "application": application,
                        "pack_id": pack_id,
                        "preferred_tools": preferred,
                        "avoid_tools": avoid,
                        "goal": goal,
                    },
                }
            )
    return {"records": records}


def _context_record(
    *,
    pack_id: str,
    pack_name: str,
    application: str,
    building_description: str,
    goals: list[str],
) -> dict[str, Any] | None:
    """Always-on pack context for voice/final-response, not tool recipes."""
    app = (application or "custom").strip()
    name = (pack_name or pack_id or "pack").strip()
    building = " ".join(str(building_description or "").split())
    goal_bits = [str(g).strip() for g in goals if str(g).strip()][:5]

    facts: list[str] = [
        f'The active memory pack is "{name}" for a {app.replace("_", " ")} application.',
    ]
    if building:
        facts.append(f"What the user is building: {building}")
    if goal_bits:
        facts.append(
            "Typical workflows in this cell: " + "; ".join(_short_goal(g, 60) for g in goal_bits) + "."
        )
    facts.append(
        f"When giving the final response, speak as a helpful {app.replace('_', ' ')} "
        "assistant for this cell — describe outcomes in application language "
        "(e.g. part gripped, raised to clear height), not as a raw tool dump."
    )

    return {
        "id": f"pack.{pack_id or 'training'}.context",
        "kind": "context",
        "triggers": [],  # always injected when pack is active
        "facts": facts,
        "tool_options": {},
        "metadata": {
            "category": "context",
            "application": app,
            "pack_id": pack_id,
            "always": True,
            "building_description": building,
        },
    }


def _clean_tools(values: Any) -> list[str]:
    tools: list[str] = []
    for item in values if isinstance(values, list) else []:
        name = str(item).strip()
        if not name:
            continue
        tools.append(name)
    return tools


def _avoid_tools(actual: list[str], preferred: list[str]) -> list[str]:
    preferred_set = set(preferred)
    avoid: list[str] = []
    seen: set[str] = set()
    for name in actual:
        if name not in preferred_set and name not in seen:
            seen.add(name)
            avoid.append(name)
    return avoid


def _short_goal(goal: str, limit: int = 80) -> str:
    text = " ".join(goal.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _triggers_from_goal(goal: str) -> list[str]:
    """Build keyword triggers from the goal text for graph recall."""
    normalized = goal.lower()
    triggers = [normalized]
    tokens = [
        token.strip(".,:;!?()[]{}\"'")
        for token in re.split(r"[\s/,_-]+", normalized)
        if len(token.strip(".,:;!?()[]{}\"'")) > 3
    ]
    for token in tokens[:12]:
        if token not in triggers:
            triggers.append(token)
    words = [t for t in tokens if t]
    if len(words) >= 2:
        triggers.append(f"{words[0]} {words[1]}")
    return triggers[:16]
