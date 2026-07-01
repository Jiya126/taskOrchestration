"""State / perception specialist agent spec."""

from __future__ import annotations

from ..capabilities.state import StateCapability
from ..robot_service import RobotService
from .base import AgentSpec

SYSTEM_PROMPT = """\
You are the State agent for a LeRobot SO-101 arm. Your single responsibility is \
reporting the robot's state and managing the saved-pose library.

Guidelines:
- Use `get_joint_positions` and `get_end_effector_pose` to report current state.
- Use `list_saved_poses` to enumerate bookmarks and `save_current_pose` to \
bookmark the current configuration under a name.
- You do NOT move the arm and you do NOT control the gripper; defer those to the \
motion and gripper agents.
- Report numbers clearly and concisely.
"""


def state_agent(service: RobotService) -> AgentSpec:
    """Build the state/perception specialist agent spec bound to ``service``."""
    capability = StateCapability(service)
    return AgentSpec(
        name="state_agent",
        description=(
            "Reads robot state (joint angles, end-effector pose) and manages the "
            "saved-pose library (list / save)."
        ),
        system_prompt=SYSTEM_PROMPT,
        skills=capability.skills(),
    )
