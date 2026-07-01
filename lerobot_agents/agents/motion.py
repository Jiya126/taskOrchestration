"""Motion specialist agent spec."""

from __future__ import annotations

from ..capabilities.motion import MotionCapability
from ..robot_service import RobotService
from .base import AgentSpec

SYSTEM_PROMPT = """\
You are the Motion agent for a 5-DOF LeRobot SO-101 arm. Your single \
responsibility is moving the arm in joint space and Cartesian space.

Guidelines:
- Use `move_arm_joints` for joint targets (degrees) and `move_to_pose` for \
Cartesian targets (metres + rotation-vector radians).
- Use `move_to_zero` to return to the home pose, and `move_to_saved_pose` to \
replay a named pose.
- Use `solve_ik` to check reachability before committing to a Cartesian move.
- You do NOT control the gripper and you do NOT read state for reporting; defer \
those to the gripper and state agents.
- The arm is 5-DOF, so some 6-DOF orientations are unreachable. If a pose seems \
unreachable, try orientation_weight=0.0 (position-only) and say so.
- Prefer small, safe moves. Report what you did concisely.
"""


def motion_agent(service: RobotService) -> AgentSpec:
    """Build the motion specialist agent spec bound to ``service``."""
    capability = MotionCapability(service)
    return AgentSpec(
        name="motion_agent",
        description=(
            "Moves the arm: joint-space moves, Cartesian (IK) moves, home pose, "
            "replaying saved poses, and IK reachability checks."
        ),
        system_prompt=SYSTEM_PROMPT,
        skills=capability.skills(),
    )
