"""Motion capability: move the arm in joint space and Cartesian space.

Framework-agnostic. Each skill returns a human-readable string. The gripper is
deliberately *not* controlled here; that belongs to the gripper capability.
"""

from __future__ import annotations

from ..robot_service import RobotService
from .base import Capability, Skill, safe

_ARM_JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll"]


class MotionCapability(Capability):
    """Joint-space and Cartesian-space motion for the 5-DOF arm."""

    def __init__(self, service: RobotService):
        self.service = service

    # -- skills -------------------------------------------------------------
    def move_arm_joints(
        self,
        shoulder_pan: float | None = None,
        shoulder_lift: float | None = None,
        elbow_flex: float | None = None,
        wrist_flex: float | None = None,
        wrist_roll: float | None = None,
    ) -> str:
        """Move one or more arm joints to absolute angles in degrees.

        Only the joints you pass are moved; omit a joint to leave it unchanged.

        Args:
            shoulder_pan: Target angle (deg) for the base rotation joint.
            shoulder_lift: Target angle (deg) for the shoulder lift joint.
            elbow_flex: Target angle (deg) for the elbow joint.
            wrist_flex: Target angle (deg) for the wrist pitch joint.
            wrist_roll: Target angle (deg) for the wrist roll joint.
        """
        targets = {
            "shoulder_pan": shoulder_pan,
            "shoulder_lift": shoulder_lift,
            "elbow_flex": elbow_flex,
            "wrist_flex": wrist_flex,
            "wrist_roll": wrist_roll,
        }
        targets = {k: v for k, v in targets.items() if v is not None}
        if not targets:
            return "No joints specified; nothing to move."
        sent = self.service.move_to_joints(targets)
        return f"Moved arm joints to: {_fmt(sent)} (degrees)."

    def move_to_pose(
        self,
        x: float,
        y: float,
        z: float,
        rx: float = 0.0,
        ry: float = 0.0,
        rz: float = 0.0,
        orientation_weight: float = 1.0,
    ) -> str:
        """Move the end-effector to a Cartesian pose using inverse kinematics.

        Args:
            x: Target X position in metres.
            y: Target Y position in metres.
            z: Target Z position in metres.
            rx: Orientation rotation-vector X component (radians).
            ry: Orientation rotation-vector Y component (radians).
            rz: Orientation rotation-vector Z component (radians).
            orientation_weight: 1.0 to match orientation, 0.0 for position-only.
        """
        sent = self.service.move_to_pose(
            [x, y, z, rx, ry, rz], orientation_weight=orientation_weight
        )
        return f"Moved to pose ({x:.3f}, {y:.3f}, {z:.3f}); joints now {_fmt(sent)}."

    def move_to_zero(self) -> str:
        """Move every arm joint to 0 degrees (the calibration/home pose)."""
        self.service.move_to_zero(include_gripper=False)
        return "Moved arm to the all-zero home pose."

    def move_to_saved_pose(self, name: str) -> str:
        """Replay a previously saved named pose in joint space.

        Args:
            name: The name of the saved pose to replay.
        """
        self.service.move_to_saved_pose(name)
        return f"Moved to saved pose '{name}'."

    def solve_ik(
        self,
        x: float,
        y: float,
        z: float,
        rx: float = 0.0,
        ry: float = 0.0,
        rz: float = 0.0,
        orientation_weight: float = 1.0,
    ) -> str:
        """Compute joint angles for a Cartesian pose WITHOUT moving the arm.

        Args:
            x: Target X position in metres.
            y: Target Y position in metres.
            z: Target Z position in metres.
            rx: Orientation rotation-vector X component (radians).
            ry: Orientation rotation-vector Y component (radians).
            rz: Orientation rotation-vector Z component (radians).
            orientation_weight: 1.0 to match orientation, 0.0 for position-only.
        """
        joints = self.service.solve_ik(
            [x, y, z, rx, ry, rz], orientation_weight=orientation_weight
        )
        return f"IK solution (degrees): {_fmt(joints)}."

    def skills(self) -> list[Skill]:
        return [
            Skill("move_arm_joints", _doc(self.move_arm_joints), safe(self.move_arm_joints)),
            Skill("move_to_pose", _doc(self.move_to_pose), safe(self.move_to_pose)),
            Skill("move_to_zero", _doc(self.move_to_zero), safe(self.move_to_zero)),
            Skill(
                "move_to_saved_pose",
                _doc(self.move_to_saved_pose),
                safe(self.move_to_saved_pose),
            ),
            Skill("solve_ik", _doc(self.solve_ik), safe(self.solve_ik)),
        ]


def _fmt(joints: dict[str, float]) -> str:
    return ", ".join(f"{k}={v:.2f}" for k, v in joints.items())


def _doc(func) -> str:
    return (func.__doc__ or "").strip().split("\n")[0]
