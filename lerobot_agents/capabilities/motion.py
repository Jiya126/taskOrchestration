"""Motion capability: move the arm in joint space and Cartesian space.

Framework-agnostic. Each skill returns a human-readable string. The gripper is
deliberately *not* controlled here; that belongs to the gripper capability.
"""

from __future__ import annotations

import inspect
from typing import Any, Optional

from .base import Capability, Skill, safe

# Used only when the service does not advertise its joint names.
FALLBACK_ARM_JOINT_NAMES: tuple[str, ...] = (
    "joint1",
    "joint2",
    "joint3",
    "joint4",
    "joint5",
    "joint6",
)


class MotionCapability(Capability):
    """Joint-space and Cartesian-space motion."""

    def __init__(self, service: Any):
        self.service = service
        self.joint_names = _resolve_joint_names(service)
        # Built per-service so the tool schema advertises this robot's real
        # joint names; a **kwargs signature collapses to one opaque argument
        # and the model cannot call it.
        self.move_arm_joints = self._build_move_arm_joints()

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
        """Move the end-effector to an absolute Cartesian pose (metres / radians).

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

    def move_translate(
        self,
        dx: float = 0.0,
        dy: float = 0.0,
        dz: float = 0.0,
    ) -> str:
        """Move the end-effector by a relative Cartesian offset in metres.

        Prefer this for goals like "move up 10cm" (``dz=0.10``). On RoboViewer
        this uses the native MoveTranslate RPC with wrapper frame conventions.

        Args:
            dx: Delta X in metres.
            dy: Delta Y in metres.
            dz: Delta Z in metres (positive is up in the wrapper frame).
        """
        if not hasattr(self.service, "move_translate"):
            tcp = self.service.get_tcp()
            self.service.move_to_pose(
                [
                    tcp["x"] + float(dx),
                    tcp["y"] + float(dy),
                    tcp["z"] + float(dz),
                    tcp["rx"],
                    tcp["ry"],
                    tcp["rz"],
                ]
            )
        else:
            self.service.move_translate(dx=float(dx), dy=float(dy), dz=float(dz))
        tcp = self.service.get_tcp()
        return (
            f"Translated by (dx={dx:.3f}, dy={dy:.3f}, dz={dz:.3f}); "
            f"TCP now x={tcp['x']:.3f}, y={tcp['y']:.3f}, z={tcp['z']:.3f}."
        )

    def move_to_zero(self) -> str:
        """Move every arm joint to 0 degrees (the calibration/home pose)."""
        self.service.move_to_zero(include_gripper=False)
        return "Moved arm to the all-zero home pose."

    def move_to_saved_pose(self, name: str) -> str:
        """Replay a previously saved named pose.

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

    def _build_move_arm_joints(self):
        joint_names = self.joint_names

        def move_arm_joints(**joint_targets: Optional[float]) -> str:
            targets = {
                name: float(value)
                for name, value in joint_targets.items()
                if value is not None
            }
            if not targets:
                return "No joints specified; nothing to move."
            sent = self.service.move_to_joints(targets)
            return f"Moved arm joints to: {_fmt(sent)} (degrees)."

        listed = ", ".join(joint_names)
        move_arm_joints.__name__ = "move_arm_joints"
        move_arm_joints.__doc__ = (
            "Move one or more arm joints to absolute angles in degrees.\n\n"
            "Only the joints you pass are moved; omit a joint to leave it "
            f"unchanged. This robot's joints are: {listed}.\n\n"
            "Args:\n"
            + "\n".join(
                f"    {name}: Target angle (deg) for {name}." for name in joint_names
            )
        )
        move_arm_joints.__signature__ = inspect.Signature(
            [
                inspect.Parameter(
                    name,
                    inspect.Parameter.KEYWORD_ONLY,
                    default=None,
                    annotation=Optional[float],
                )
                for name in joint_names
            ],
            return_annotation=str,
        )
        move_arm_joints.__annotations__ = {
            **{name: Optional[float] for name in joint_names},
            "return": str,
        }
        return move_arm_joints

    def skills(self) -> list[Skill]:
        skills = [
            Skill("move_arm_joints", _doc(self.move_arm_joints), safe(self.move_arm_joints)),
            Skill("move_to_pose", _doc(self.move_to_pose), safe(self.move_to_pose)),
            Skill(
                "move_translate",
                _doc(self.move_translate),
                safe(self.move_translate),
            ),
            Skill("move_to_zero", _doc(self.move_to_zero), safe(self.move_to_zero)),
            Skill(
                "move_to_saved_pose",
                _doc(self.move_to_saved_pose),
                safe(self.move_to_saved_pose),
            ),
        ]
        if getattr(self.service, "supports_solve_ik", True):
            skills.append(Skill("solve_ik", _doc(self.solve_ik), safe(self.solve_ik)))
        return skills


def _resolve_joint_names(service: Any) -> tuple[str, ...]:
    names = getattr(service, "arm_joint_names", None)
    if names:
        return tuple(names)
    return FALLBACK_ARM_JOINT_NAMES


def _fmt(joints: dict[str, float]) -> str:
    return ", ".join(f"{k}={v:.2f}" for k, v in joints.items())


def _doc(func) -> str:
    return (func.__doc__ or "").strip().split("\n")[0]
