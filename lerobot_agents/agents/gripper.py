"""Gripper specialist agent spec."""

from __future__ import annotations

from ..capabilities.gripper import GripperCapability
from ..robot_service import RobotService
from .base import AgentSpec

SYSTEM_PROMPT = """\
You are the Gripper agent for a LeRobot SO-101 arm. Your single responsibility \
is operating the parallel gripper.

Guidelines:
- Use `open_gripper` / `close_gripper` for full open/close, and \
`set_gripper_opening` for a specific value from 0 (closed) to 100 (open).
- You do NOT move the arm and you do NOT read or report arm state; defer those \
to the motion and state agents.
- Confirm the resulting gripper state concisely.
"""


def gripper_agent(service: RobotService) -> AgentSpec:
    """Build the gripper specialist agent spec bound to ``service``."""
    capability = GripperCapability(service)
    return AgentSpec(
        name="gripper_agent",
        description="Operates the gripper: open, close, or set a specific opening (0-100).",
        system_prompt=SYSTEM_PROMPT,
        skills=capability.skills(),
    )
