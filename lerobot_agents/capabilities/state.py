"""State / perception capability: read robot state and manage saved poses.

Framework-agnostic. Read-only except for ``save_current_pose`` (bookmarking).
"""

from __future__ import annotations

from ..robot_service import RobotService
from .base import Capability, Skill, safe


class StateCapability(Capability):
    """Read joint positions, end-effector pose, and the saved-pose library."""

    def __init__(self, service: RobotService):
        self.service = service

    def get_joint_positions(self) -> str:
        """Read the current joint angles (degrees) and gripper opening (0-100)."""
        joints = self.service.get_joints(include_gripper=True)
        body = ", ".join(f"{k}={v:.2f}" for k, v in joints.items())
        return f"Current joints: {body}."

    def get_end_effector_pose(self) -> str:
        """Read the current end-effector (tool-center-point) Cartesian pose."""
        tcp = self.service.get_tcp()
        return (
            "End-effector pose (metres / radians): "
            f"x={tcp['x']:.3f}, y={tcp['y']:.3f}, z={tcp['z']:.3f}, "
            f"rx={tcp['rx']:.3f}, ry={tcp['ry']:.3f}, rz={tcp['rz']:.3f}."
        )

    def list_saved_poses(self) -> str:
        """List the names of all saved poses in the pose library."""
        names = self.service.list_poses()
        if not names:
            return "No saved poses yet."
        return "Saved poses: " + ", ".join(names) + "."

    def save_current_pose(self, name: str) -> str:
        """Save the current configuration under a name for later replay.

        Args:
            name: The name to store the current pose under.
        """
        self.service.save_pose(name)
        return f"Saved current pose as '{name}'."

    def skills(self) -> list[Skill]:
        return [
            Skill(
                "get_joint_positions",
                _doc(self.get_joint_positions),
                safe(self.get_joint_positions),
            ),
            Skill(
                "get_end_effector_pose",
                _doc(self.get_end_effector_pose),
                safe(self.get_end_effector_pose),
            ),
            Skill("list_saved_poses", _doc(self.list_saved_poses), safe(self.list_saved_poses)),
            Skill("save_current_pose", _doc(self.save_current_pose), safe(self.save_current_pose)),
        ]


def _doc(func) -> str:
    return (func.__doc__ or "").strip().split("\n")[0]
