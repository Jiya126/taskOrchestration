"""Single owner of the robot hardware.

`RobotService` is the one and only object allowed to touch the arm. It wraps a
single :class:`lerobot_sdk.LeRobotArm`, serializes every access behind a lock
(the Feetech bus is physically serial, so this protects packet integrity), and
offers a ``dry_run`` simulation mode for safe agent development.

This module is framework-agnostic: it has no LangChain/LangGraph imports and can
be driven directly from any custom orchestration. It returns typed data and
raises normal exceptions; turning those into LLM-friendly strings is the job of
the :mod:`lerobot_agents.capabilities` layer.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Optional

from lerobot_sdk import ALL_JOINTS, ARM_JOINTS, GRIPPER_JOINT, LeRobotArm, TCPPose
from lerobot_sdk.exceptions import KinematicsUnavailableError

from .config import RobotConfig


class RobotService:
    """Thread-safe, single-owner facade over a LeRobotArm.

    Use :meth:`instance` to obtain the process-wide singleton, or construct one
    directly for tests.
    """

    _singleton: Optional["RobotService"] = None
    _singleton_lock = threading.Lock()

    def __init__(self, config: RobotConfig):
        self.config = config
        self._lock = threading.RLock()
        self._connected = False

        # The arm object is created eagerly (this does NOT open the serial port;
        # only .connect() does). In dry-run we still build it so kinematics
        # (forward/inverse) remain available without hardware.
        self._arm = LeRobotArm(
            port=config.port,
            robot_id=config.robot_id,
            robot_type=config.robot_type,
            max_relative_target=config.max_relative_target,
        )

        # Simulated joint state for dry-run mode (degrees; gripper 0-100).
        self._sim: dict[str, float] = {name: 0.0 for name in ALL_JOINTS}

        # Telemetry ring: commanded-vs-achieved per motion, drained per run.
        # In dry-run delta is 0 unless a safety clamp fires; real deltas
        # appear on hardware.
        self._telemetry: list[dict] = []

    # ------------------------------------------------------------------
    # Singleton helpers
    # ------------------------------------------------------------------
    @classmethod
    def instance(cls, config: Optional[RobotConfig] = None) -> "RobotService":
        """Return the process-wide singleton, creating it on first call."""
        with cls._singleton_lock:
            if cls._singleton is None:
                if config is None:
                    config = RobotConfig()
                cls._singleton = cls(config)
            return cls._singleton

    @classmethod
    def reset_instance(cls) -> None:
        """Drop the singleton (mainly for tests)."""
        with cls._singleton_lock:
            if cls._singleton is not None:
                cls._singleton.disconnect()
            cls._singleton = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    @property
    def dry_run(self) -> bool:
        return self.config.dry_run

    @property
    def arm_joint_names(self) -> tuple[str, ...]:
        return tuple(ARM_JOINTS)

    @property
    def is_connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        """Open the hardware connection (no-op in dry-run)."""
        with self._lock:
            if self._connected:
                return
            if not self.config.dry_run:
                self._arm.connect()
            self._connected = True

    def disconnect(self) -> None:
        with self._lock:
            if self._connected and not self.config.dry_run:
                self._arm.disconnect()
            self._connected = False

    def _require_connected(self) -> None:
        if not self._connected:
            raise RuntimeError(
                "RobotService is not connected. Call connect() first "
                "(or use the CLI which connects automatically)."
            )

    # ------------------------------------------------------------------
    # Safety
    # ------------------------------------------------------------------
    def _sanitize_targets(self, targets: dict[str, float]) -> dict[str, float]:
        """Clamp/validate joint targets before they reach hardware."""
        unknown = set(targets) - set(ALL_JOINTS)
        if unknown:
            raise ValueError(f"Unknown joint name(s): {sorted(unknown)}")

        limit = abs(self.config.joint_limit_deg)
        clean: dict[str, float] = {}
        for name, value in targets.items():
            value = float(value)
            if name == GRIPPER_JOINT:
                value = max(0.0, min(100.0, value))
            else:
                value = max(-limit, min(limit, value))
            clean[name] = value
        return clean

    # ------------------------------------------------------------------
    # State readers
    # ------------------------------------------------------------------
    def get_joints(self, include_gripper: bool = True) -> dict[str, float]:
        with self._lock:
            self._require_connected()
            if self.config.dry_run:
                names = ALL_JOINTS if include_gripper else ARM_JOINTS
                return {name: self._sim[name] for name in names}
            return self._arm.get_joints(include_gripper=include_gripper)

    def get_tcp(self) -> dict[str, float]:
        with self._lock:
            self._require_connected()
            if self.config.dry_run:
                # Forward kinematics works without hardware (needs placo + URDF).
                import numpy as np

                q = np.array([self._sim[name] for name in ARM_JOINTS], dtype=float)
                t = self._arm.kinematics.forward_kinematics(q)
                return TCPPose.from_matrix(t).to_dict()
            return self._arm.get_tcp().to_dict()

    # ------------------------------------------------------------------
    # Motion
    # ------------------------------------------------------------------
    def move_to_joints(self, targets: dict[str, float], *, wait: bool = True) -> dict[str, float]:
        with self._lock:
            self._require_connected()
            goal = self._sanitize_targets(targets)
            if self.config.dry_run:
                self._sim.update(goal)
                achieved = dict(goal)
            else:
                achieved = self._arm.move_to_joints(goal, wait=wait)
            self._record_telemetry("move_to_joints", targets, achieved)
            return achieved

    def _record_telemetry(
        self,
        skill: str,
        commanded: dict[str, float],
        achieved: dict[str, float],
    ) -> None:
        """Record commanded-vs-achieved for one motion (caller holds the lock)."""
        self._telemetry.append(
            {
                "skill": skill,
                "commanded": {name: float(value) for name, value in commanded.items()},
                "achieved": dict(achieved),
                "delta": {
                    name: float(achieved[name]) - float(value)
                    for name, value in commanded.items()
                    if name in achieved
                },
                "ts": datetime.now(timezone.utc).isoformat(),
            }
        )

    def drain_telemetry(self) -> list[dict]:
        """Return and clear all telemetry recorded since the last drain."""
        with self._lock:
            drained = self._telemetry
            self._telemetry = []
            return drained

    def set_gripper(self, opening: float, *, wait: bool = True) -> dict[str, float]:
        return self.move_to_joints({GRIPPER_JOINT: opening}, wait=wait)

    def move_to_zero(self, *, include_gripper: bool = True, wait: bool = True) -> dict[str, float]:
        target = {name: 0.0 for name in ARM_JOINTS}
        if include_gripper:
            target[GRIPPER_JOINT] = 0.0
        return self.move_to_joints(target, wait=wait)

    def move_to_pose(
        self,
        pose: list[float],
        *,
        gripper: float | None = None,
        orientation_weight: float = 1.0,
        wait: bool = True,
    ) -> dict[str, float]:
        with self._lock:
            self._require_connected()
            if self.config.dry_run:
                joints = self._solve_ik_locked(pose, orientation_weight=orientation_weight)
                if gripper is not None:
                    joints[GRIPPER_JOINT] = gripper
                return self.move_to_joints(joints, wait=wait)
            return self._arm.move_to_pose(
                pose, gripper=gripper, orientation_weight=orientation_weight, wait=wait
            )

    def solve_ik(self, pose: list[float], *, orientation_weight: float = 1.0) -> dict[str, float]:
        with self._lock:
            self._require_connected()
            return self._solve_ik_locked(pose, orientation_weight=orientation_weight)

    def _solve_ik_locked(self, pose: list[float], *, orientation_weight: float) -> dict[str, float]:
        import numpy as np

        target_matrix = self._arm._coerce_pose(pose).to_matrix()
        q_current = np.array([self._sim[name] for name in ARM_JOINTS], dtype=float)
        if not self.config.dry_run:
            q_current = self._arm.get_joint_array()
        q_target = self._arm.kinematics.inverse_kinematics(
            q_current, target_matrix, orientation_weight=orientation_weight
        )
        return {name: float(q_target[i]) for i, name in enumerate(ARM_JOINTS)}

    # ------------------------------------------------------------------
    # Pose library
    # ------------------------------------------------------------------
    def save_pose(self, name: str) -> None:
        with self._lock:
            self._require_connected()
            if self.config.dry_run:
                from lerobot_sdk.pose_store import SavedPose

                tcp = None
                try:
                    tcp = self.get_tcp()
                except KinematicsUnavailableError:
                    tcp = None
                self._arm.poses.save(
                    SavedPose(
                        name=name,
                        joints=dict(self._sim),
                        tcp=tcp,
                        robot_id=self.config.robot_id,
                    )
                )
            else:
                self._arm.save_pose(name)

    def list_poses(self) -> list[str]:
        with self._lock:
            return self._arm.list_poses()

    def move_to_saved_pose(self, name: str, *, wait: bool = True) -> dict[str, float]:
        with self._lock:
            self._require_connected()
            saved = self._arm.get_saved_pose(name)
            return self.move_to_joints(saved.joints, wait=wait)
