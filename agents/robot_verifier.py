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

from agents.robot_contracts import (
    actual_tool_names,
    classify_tool,
    expected_tools_for_intent,
    gripper_state_satisfies,
    parse_observations,
    parse_robot_intent,
    required_tool_was_called,
    tool_classes,
)


@dataclass(frozen=True)
class RobotStateVerifierAgent:
    """Verify a robot execution draft and return actionable feedback."""

    name: str = "RobotStateVerifierAgent"

    def review(self, draft: dict[str, Any]) -> dict[str, Any]:
        """Approve only when tool evidence satisfies the requested robot goal."""
        tool_calls = draft.get("tool_calls", []) or []
        tool_results = draft.get("tool_results", []) or []
        tool_errors = draft.get("tool_errors", []) or []
        intent = draft.get("intent") or parse_robot_intent(str(draft.get("goal", "")))
        expected_tools = draft.get("expected_tools") or expected_tools_for_intent(intent)
        actual_tools = draft.get("actual_tools") or actual_tool_names(tool_calls, tool_results)
        classes = draft.get("tool_classes") or tool_classes(actual_tools)
        observations = draft.get("observations") or parse_observations(tool_results)

        feedback: list[str] = []
        warnings: list[str] = []
        score = 10
        failure_type = ""
        lesson = ""
        expected_satisfied = required_tool_was_called(expected_tools, actual_tools)

        if not actual_tools:
            feedback.append(
                "No robot tools were called. Decompose the goal into concrete "
                "motion / gripper / state actions and invoke the matching skill."
            )
            failure_type = "no_tools_called"
            lesson = "No tools ran; call the tool that directly matches the robot goal."
            score -= 7

        for error in tool_errors:
            tool_name = _tool_name_from_error(error)
            if (
                tool_name
                and classify_tool(tool_name) == "planning"
                and expected_satisfied
                and any(classify_tool(name) == "action" for name in actual_tools)
            ):
                warnings.append(
                    f"Ignored non-fatal planning tool failure after action success: {error}."
                )
                score -= 1
                continue
            feedback.append(f"A robot skill failed: {error}. Adjust parameters and retry.")
            failure_type = failure_type or "tool_error"
            lesson = f"Resolve tool error before retrying: {error}"
            score -= 4

        if expected_tools and not expected_satisfied:
            feedback.append(
                "Goal requested one of "
                f"{expected_tools}, but actual tools were {actual_tools or ['(none)']}."
            )
            failure_type = failure_type or "missing_required_tool"
            lesson = (
                f"For this goal, call one of {expected_tools}; "
                "state reads alone are not success for action goals."
            )
            score -= 5

        action_requested = intent.get("action") in {"close", "open", "move", "home", "save"}
        action_tools = [name for name in actual_tools if classes.get(name) == "action"]
        if action_requested and not action_tools:
            feedback.append(
                f"Only non-action tools ran ({actual_tools or ['none']}); "
                "the requested robot action was not executed."
            )
            failure_type = failure_type or "observation_only"
            lesson = "Do not approve action goals when only observation tools ran."
            score -= 5

        gripper_ok = gripper_state_satisfies(intent, observations)
        if gripper_ok is False:
            feedback.append(
                f"Observed gripper={observations.get('gripper')}; "
                f"this does not satisfy requested action '{intent.get('action')}'."
            )
            failure_type = failure_type or "state_mismatch"
            lesson = "Verify gripper state after gripper actions before reporting success."
            score -= 5

        if not feedback:
            feedback.append(_success_feedback(intent, actual_tools, observations))
            feedback.extend(warnings)
            lesson = _success_lesson(intent, actual_tools, observations)

        score = max(0, min(10, score))
        approved = not failure_type and bool(actual_tools)

        return {
            "approved": approved,
            "score": score,
            "feedback": feedback,
            "failure_type": failure_type or None,
            "required_tools": expected_tools,
            "actual_tools": actual_tools,
            "observations": observations,
            "lesson": lesson,
            "recommended_next_instruction": _recommended_next_instruction(
                intent,
                expected_tools,
                failure_type,
            ),
        }


def _success_feedback(
    intent: dict[str, Any],
    actual_tools: list[str],
    observations: dict[str, Any],
) -> str:
    if intent.get("target") == "gripper" and "gripper" in observations:
        mode = observations.get("gripper_mode", "observed")
        return (
            f"Verified {mode} gripper state: gripper={observations['gripper']:.2f} "
            f"after tool(s): {', '.join(actual_tools)}."
        )
    return f"Verified requested goal with tool(s): {', '.join(actual_tools)}."


def _tool_name_from_error(error: str) -> str:
    if error.startswith("[") and "]" in error:
        return error[1 : error.index("]")]
    return ""


def _success_lesson(
    intent: dict[str, Any],
    actual_tools: list[str],
    observations: dict[str, Any],
) -> str:
    if intent.get("target") == "gripper":
        return (
            f"For {intent.get('action')} gripper goals, use {', '.join(actual_tools)} "
            "and verify the gripper state afterwards."
        )
    return f"Successful tool pattern for this goal: {', '.join(actual_tools)}."


def _recommended_next_instruction(
    intent: dict[str, Any],
    expected_tools: list[str],
    failure_type: str,
) -> str:
    if not failure_type:
        return ""
    if intent.get("target") == "gripper" and intent.get("action") in {"open", "close"} and expected_tools:
        return (
            f"Call {expected_tools[0]}, then call get_joint_positions and verify "
            "the gripper value matches the requested open/close state."
        )
    if intent.get("action") in {"move", "home"} and expected_tools:
        return (
            f"Call {expected_tools[0]}, then call get_end_effector_pose or "
            "get_joint_positions to verify the requested motion completed."
        )
    if expected_tools:
        return f"Retry by calling one of the required tool(s): {', '.join(expected_tools)}."
    return "Retry with a concrete robot tool call and verify the resulting state."
