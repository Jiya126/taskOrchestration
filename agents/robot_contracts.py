"""Shared robot intent, tool, and observation helpers.

The executor, verifier, and memory pipeline all need the same vocabulary for
what a goal asked for, which tool class ran, and what state was observed.
Keeping that here prevents each stage from inventing slightly different rules.
"""

from __future__ import annotations

import re
from typing import Any

ACTION_TOOLS = {
    "move_arm_joints",
    "move_to_pose",
    "move_translate",
    "move_to_zero",
    "move_to_saved_pose",
    "open_gripper",
    "close_gripper",
    "set_gripper_opening",
    "save_current_pose",
}
OBSERVATION_TOOLS = {
    "get_joint_positions",
    "get_end_effector_pose",
    "list_saved_poses",
}
PLANNING_TOOLS = {"solve_ik"}


def parse_robot_intent(goal: str) -> dict[str, Any]:
    """Parse the small set of robot intents this orchestrator can verify."""
    normalized = " ".join(goal.lower().strip().split())
    tokens = set(_tokens(normalized))
    action = _first(tokens, ("close", "open", "move", "read", "report", "save", "go"))
    target = _first(
        tokens,
        ("gripper", "arm", "robot", "pose", "joint", "tcp", "state", "home"),
    )
    direction = _first(tokens, ("up", "down", "left", "right", "forward", "back"))
    distance = _distance(normalized)
    if "home" in tokens and action in {None, "go", "move"}:
        action = "home"
        target = "arm"
    if target is None and "gripper" in tokens:
        target = "gripper"
    return {
        "goal": goal,
        "action": action,
        "target": target,
        "direction": direction,
        "distance": distance,
    }


def classify_tool(name: str) -> str:
    """Return action/observation/planning/unknown for one tool name."""
    if name in ACTION_TOOLS:
        return "action"
    if name in OBSERVATION_TOOLS:
        return "observation"
    if name in PLANNING_TOOLS:
        return "planning"
    return "unknown"


def expected_tools_for_intent(intent: dict[str, Any]) -> list[str]:
    """Return tools that can satisfy the parsed goal intent."""
    action = intent.get("action")
    target = intent.get("target")
    direction = intent.get("direction")

    if target == "gripper" and action == "close":
        return ["close_gripper", "set_gripper_opening"]
    if target == "gripper" and action == "open":
        return ["open_gripper", "set_gripper_opening"]
    if action == "home":
        return ["move_to_zero", "move_to_saved_pose"]
    if action == "move" or direction:
        return ["move_translate", "move_to_pose", "move_arm_joints", "move_to_saved_pose"]
    if action in {"read", "report"} or target in {"state", "joint", "pose", "tcp"}:
        return ["get_joint_positions", "get_end_effector_pose", "list_saved_poses"]
    if action == "save":
        return ["save_current_pose"]
    return []


def actual_tool_names(tool_calls: list[dict[str, Any]], tool_results: list[dict[str, Any]]) -> list[str]:
    """Return deduped tool names in the order they appeared."""
    names: list[str] = []
    seen: set[str] = set()
    for item in [*tool_calls, *tool_results]:
        name = str(item.get("name", "")).strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def tool_classes(names: list[str]) -> dict[str, str]:
    """Classify a set of tool names."""
    return {name: classify_tool(name) for name in names}


def parse_observations(tool_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract simple state facts from human-readable tool result strings."""
    observations: dict[str, Any] = {}
    for item in tool_results:
        name = str(item.get("name", ""))
        content = str(item.get("content", ""))
        lower = content.lower()

        if name == "get_joint_positions" or "current joints:" in lower:
            joints = _parse_assignments(content)
            if joints:
                observations["joints"] = joints
                if "gripper" in joints:
                    observations["gripper"] = joints["gripper"]

        if name == "get_end_effector_pose" or "end-effector pose" in lower:
            tcp = _parse_assignments(content)
            if tcp:
                observations["tcp"] = tcp

        if "gripper closed" in lower:
            observations["gripper"] = 0.0
            observations["gripper_mode"] = "logical"
        elif "gripper opened" in lower:
            observations["gripper"] = 100.0
            observations["gripper_mode"] = "logical"
        else:
            match = re.search(r"gripper\s*(?:set to|=)\s*(-?\d+(?:\.\d+)?)", lower)
            if match:
                observations["gripper"] = float(match.group(1))
                observations.setdefault("gripper_mode", "logical")

        if name == "move_translate" or "translated by" in lower:
            observations["motion"] = content
            delta = _parse_assignments(content)
            if delta:
                observations["delta"] = delta

    return observations


def required_tool_was_called(expected_tools: list[str], actual_tools: list[str]) -> bool:
    """True when any expected tool appears in actual tools."""
    return not expected_tools or bool(set(expected_tools) & set(actual_tools))


def gripper_state_satisfies(intent: dict[str, Any], observations: dict[str, Any]) -> bool | None:
    """Return True/False for known gripper state, or None if not observed."""
    if intent.get("target") != "gripper" or intent.get("action") not in {"open", "close"}:
        return None
    if "gripper" not in observations:
        return None
    value = float(observations["gripper"])
    if intent.get("action") == "close":
        return value <= 10.0
    return value >= 90.0


def lesson_from_review(review: dict[str, Any]) -> str:
    """Return the most reusable lesson text from a verifier review."""
    lesson = str(review.get("lesson", "")).strip()
    if lesson:
        return lesson
    feedback = [str(item).strip() for item in review.get("feedback", []) if str(item).strip()]
    return feedback[0] if feedback else ""


def _tokens(text: str) -> list[str]:
    return [
        token.strip(".,:;!?()[]{}\"'")
        for token in text.replace("-", " ").split()
        if token.strip(".,:;!?()[]{}\"'")
    ]


def _first(tokens: set[str], candidates: tuple[str, ...]) -> str | None:
    for candidate in candidates:
        if candidate in tokens:
            return candidate
    return None


def _distance(text: str) -> str | None:
    match = re.search(r"\b\d+(?:\.\d+)?\s*(?:mm|cm|m|deg|degree|degrees)\b", text)
    return match.group(0).replace(" ", "") if match else None


def _parse_assignments(text: str) -> dict[str, float]:
    values: dict[str, float] = {}
    for name, raw in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?\d+(?:\.\d+)?)", text):
        values[name] = float(raw)
    return values
