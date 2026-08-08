"""Catalog of robot skills for the training sequence builder (selection-only)."""

from __future__ import annotations

from typing import Any

# Fixed catalog — no free text; UI appends these by id.
SKILL_CATALOG: list[dict[str, str]] = [
    {"id": "move_arm_joints", "label": "Move arm joints", "group": "motion"},
    {"id": "move_to_pose", "label": "Move to Cartesian pose", "group": "motion"},
    {"id": "move_translate", "label": "Relative translate (dx/dy/dz)", "group": "motion"},
    {"id": "move_to_zero", "label": "Move to zero / home joints", "group": "motion"},
    {"id": "move_to_saved_pose", "label": "Move to saved pose", "group": "motion"},
    {"id": "solve_ik", "label": "Solve IK (reachability)", "group": "motion"},
    {"id": "open_gripper", "label": "Open gripper", "group": "gripper"},
    {"id": "close_gripper", "label": "Close gripper", "group": "gripper"},
    {"id": "set_gripper_opening", "label": "Set gripper opening", "group": "gripper"},
    {"id": "get_joint_positions", "label": "Get joint positions", "group": "state"},
    {"id": "get_end_effector_pose", "label": "Get end-effector pose", "group": "state"},
    {"id": "list_saved_poses", "label": "List saved poses", "group": "state"},
    {"id": "save_current_pose", "label": "Save current pose", "group": "state"},
]


def list_skills() -> list[dict[str, Any]]:
    """Return a copy of the skill catalog for the API/UI."""
    return [dict(item) for item in SKILL_CATALOG]


def known_skill_ids() -> set[str]:
    return {item["id"] for item in SKILL_CATALOG}
