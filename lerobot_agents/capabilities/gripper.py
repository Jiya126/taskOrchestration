"""Gripper capability: open, close, and set the gripper opening.

Framework-agnostic. Owns grasping only; arm motion belongs to MotionCapability.
"""

from __future__ import annotations

from ..robot_service import RobotService
from .base import Capability, Skill, safe


class GripperCapability(Capability):
    """Control the parallel gripper (0 = closed, 100 = fully open)."""

    def __init__(self, service: RobotService):
        self.service = service

    def open_gripper(self) -> str:
        """Open the gripper fully (opening = 100)."""
        self.service.set_gripper(100.0)
        return "Gripper opened (100)."

    def close_gripper(self) -> str:
        """Close the gripper fully (opening = 0)."""
        self.service.set_gripper(0.0)
        return "Gripper closed (0)."

    def set_gripper_opening(self, opening: float) -> str:
        """Set the gripper to a specific opening.

        Args:
            opening: Target opening from 0 (closed) to 100 (fully open).
        """
        self.service.set_gripper(opening)
        return f"Gripper set to {max(0.0, min(100.0, opening)):.0f}."

    def skills(self) -> list[Skill]:
        return [
            Skill("open_gripper", _doc(self.open_gripper), safe(self.open_gripper)),
            Skill("close_gripper", _doc(self.close_gripper), safe(self.close_gripper)),
            Skill(
                "set_gripper_opening",
                _doc(self.set_gripper_opening),
                safe(self.set_gripper_opening),
            ),
        ]


def _doc(func) -> str:
    return (func.__doc__ or "").strip().split("\n")[0]
