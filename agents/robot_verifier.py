"""Robot state verifier agent.

Drop-in replacement for :class:`agents.reviewer.ReviewerAgent`. Instead of
critiquing prose, it judges whether the robot execution produced by
:class:`agents.robot_executor.RobotExecutorAgent` actually succeeded, and emits
the dict shape the swarm's retry loop depends on::

    review(draft) -> {"approved": bool, "score": int, "feedback": list[str]}

The orchestrator (``orchestration.swarm.SwarmOrchestrator._run_retry_loop``)
appends ``feedback`` to the recalled-feedback list before retrying, so any issue
reported here is fed back into the next execution instruction.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RobotStateVerifierAgent:
    """Verify a robot execution draft and return actionable feedback."""

    name: str = "RobotStateVerifierAgent"

    def review(self, draft: dict[str, Any]) -> dict[str, Any]:
        """Approve only when at least one skill ran and no skill errored."""
        tool_calls = draft.get("tool_calls", []) or []
        tool_results = draft.get("tool_results", []) or []
        tool_errors = draft.get("tool_errors", []) or []

        # A skill executed if it was requested (ai tool_call) or returned a
        # result (ToolMessage); either is sufficient evidence of robot activity.
        action_count = max(len(tool_calls), len(tool_results))

        feedback: list[str] = []
        score = 10

        if action_count == 0:
            feedback.append(
                "No robot tools were called. Decompose the goal into concrete "
                "motion / gripper / state actions and invoke the matching skill."
            )
            score -= 6

        for error in tool_errors:
            feedback.append(f"A robot skill failed: {error}. Adjust parameters and retry.")
            score -= 4

        if not feedback:
            feedback.append(
                f"Execution succeeded: {action_count} robot action(s) ran with no errors."
            )

        score = max(0, min(10, score))
        approved = not tool_errors and action_count > 0

        return {
            "approved": approved,
            "score": score,
            "feedback": feedback,
        }
