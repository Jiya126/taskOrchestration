"""RoboViewer robot service — thin RobotService facade over ``bot_wrapper``.

Agent skills keep LeRobot-style units (joint degrees, TCP metres/radians,
gripper 0–100). All RoboViewer I/O goes through ``bot_wrapper`` (wrapper.py
conventions: Y-mirror, mm Cartesian writes, poll-to-completion).
"""

from __future__ import annotations

import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import RobotConfig
from .roboviewer_wrapper import bot_wrapper


def _default_token_file() -> str:
    home = Path.home() / ".roboviewer" / "bridge-token"
    return str(home) if home.is_file() else ""


class RoboViewerService:
    """Thread-safe facade: skills talk here; motion runs via ``bot_wrapper``."""

    _singleton: Optional["RoboViewerService"] = None
    _singleton_lock = threading.Lock()

    def __init__(self, config: RobotConfig):
        self.config = config
        self._lock = threading.RLock()
        self._connected = False
        self._wrapper: bot_wrapper | None = None
        self._gripper_opening = 100.0
        self._telemetry: list[dict] = []

    @classmethod
    def instance(cls, config: Optional[RobotConfig] = None) -> "RoboViewerService":
        with cls._singleton_lock:
            if cls._singleton is None:
                if config is None:
                    config = RobotConfig()
                cls._singleton = cls(config)
            return cls._singleton

    @classmethod
    def reset_instance(cls) -> None:
        with cls._singleton_lock:
            if cls._singleton is not None:
                cls._singleton.disconnect()
            cls._singleton = None

    @property
    def dry_run(self) -> bool:
        return False

    @property
    def supports_solve_ik(self) -> bool:
        return False

    @property
    def arm_joint_names(self) -> tuple[str, ...]:
        return tuple(self.config.roboviewer_joint_names)

    @property
    def is_connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        with self._lock:
            if self._connected:
                return
            token_file = (
                self.config.roboviewer_token_file.strip()
                or os.environ.get("ROBOVIEWER_TOKEN_FILE", "").strip()
                or _default_token_file()
            )
            self._wrapper = bot_wrapper(
                robot_name=self.config.roboviewer_robot_name,
                endpoint=self.config.roboviewer_endpoint,
                project=self.config.roboviewer_project,
                token_file=token_file,
                request_timeout_s=self.config.roboviewer_request_timeout_s,
                scene_timeout_s=self.config.roboviewer_scene_timeout_s,
                connect_timeout_s=self.config.roboviewer_connect_timeout_s,
                completion_timeout_s=self.config.roboviewer_completion_timeout_s,
                poll_interval_s=self.config.roboviewer_poll_interval_s,
                pose_position_tolerance_m=self.config.roboviewer_pose_position_tolerance_m,
                pose_rotation_tolerance_rad=self.config.roboviewer_pose_rotation_tolerance_rad,
                joint_tolerance_rad=self.config.roboviewer_joint_tolerance_rad,
                robot_gripper_name=(
                    self.config.roboviewer_gripper_name
                    or self.config.roboviewer_robot_name
                ),
                robot_gripper_type=self.config.roboviewer_gripper_type,
            )
            ok, message = self._wrapper.connect()
            if not ok:
                self._wrapper.close()
                self._wrapper = None
                raise RuntimeError(message)
            self._connected = True

    def disconnect(self) -> None:
        with self._lock:
            if self._wrapper is not None:
                self._wrapper.close()
                self._wrapper = None
            self._connected = False

    def _require_wrapper(self) -> bot_wrapper:
        if not self._connected or self._wrapper is None:
            raise RuntimeError(
                "RoboViewerService is not connected. Call connect() first "
                "(start RoboViewer so it spawns node_bridge + api_server)."
            )
        return self._wrapper

    def get_joints(self, include_gripper: bool = True) -> dict[str, float]:
        with self._lock:
            return self._read_joints_deg(include_gripper=include_gripper)

    def get_tcp(self) -> dict[str, float]:
        with self._lock:
            return self._read_tcp()

    def _read_joints_deg(self, *, include_gripper: bool) -> dict[str, float]:
        wrapper = self._require_wrapper()
        values = wrapper.get_joints()
        if values is None:
            raise RuntimeError(wrapper.last_error or "Failed to read joints")
        joints: dict[str, float] = {}
        for index, name in enumerate(self.config.roboviewer_joint_names):
            if index >= len(values):
                break
            joints[name] = math.degrees(float(values[index]))
        if include_gripper:
            joints[self.config.roboviewer_gripper_joint_name] = self._gripper_opening
        return joints

    def _read_tcp(self) -> dict[str, float]:
        wrapper = self._require_wrapper()
        pose = wrapper.get_tcp()
        if pose is None:
            raise RuntimeError(wrapper.last_error or "Failed to read TCP")
        return {
            "x": float(pose[0]),
            "y": float(pose[1]),
            "z": float(pose[2]),
            "rx": float(pose[3]),
            "ry": float(pose[4]),
            "rz": float(pose[5]),
        }

    def move_to_joints(
        self,
        targets: dict[str, float],
        *,
        wait: bool = True,
    ) -> dict[str, float]:
        with self._lock:
            wrapper = self._require_wrapper()
            current = self._read_joints_deg(include_gripper=False)
            merged = dict(current)
            limit = abs(self.config.joint_limit_deg)
            gripper_name = self.config.roboviewer_gripper_joint_name
            arm_targets: dict[str, float] = {}
            for name, value in targets.items():
                value = float(value)
                if name == gripper_name:
                    self._set_gripper_locked(value)
                    continue
                value = max(-limit, min(limit, value))
                arm_targets[name] = value
                merged[name] = value

            if arm_targets:
                ordered = [
                    math.radians(merged.get(name, 0.0))
                    for name in self.config.roboviewer_joint_names
                ]
                live = wrapper.get_joints()
                if live is not None and len(live) > len(ordered):
                    ordered.extend(live[len(ordered) :])
                ok, message = wrapper.move_to_joint(
                    ordered,
                    joint_vel=self.config.roboviewer_tool_velocity,
                    joint_acc=self.config.roboviewer_tool_acceleration,
                    wait=wait,
                )
                if not ok:
                    raise RuntimeError(message or "MoveToJoint failed")

            achieved = self._read_joints_deg(include_gripper=True)
            self._record_telemetry("move_to_joints", targets, achieved)
            return achieved

    def move_to_pose(
        self,
        pose: list[float],
        *,
        gripper: float | None = None,
        orientation_weight: float = 1.0,
        wait: bool = True,
    ) -> dict[str, float]:
        del orientation_weight
        with self._lock:
            wrapper = self._require_wrapper()
            if len(pose) != 6:
                raise ValueError("pose must contain [x, y, z, rx, ry, rz]")
            ok, message = wrapper.move_to_pose(
                list(pose),
                tool_vel=self.config.roboviewer_tool_velocity,
                tool_acc=self.config.roboviewer_tool_acceleration,
                wait=wait,
            )
            if not ok:
                raise RuntimeError(message or "MoveToPose failed")
            if gripper is not None:
                self._set_gripper_locked(gripper)
            achieved = self._read_joints_deg(include_gripper=True)
            self._record_telemetry(
                "move_to_pose",
                {"pose": list(pose)},
                achieved,
            )
            return achieved

    def move_translate(
        self,
        dx: float = 0.0,
        dy: float = 0.0,
        dz: float = 0.0,
        *,
        wait: bool = True,
    ) -> dict[str, float]:
        """Relative Cartesian move via wrapper ``move_translate`` (metres)."""
        with self._lock:
            wrapper = self._require_wrapper()
            ok, message = wrapper.move_translate(
                x=float(dx),
                y=float(dy),
                z=float(dz),
                tool_vel=self.config.roboviewer_tool_velocity,
                tool_acc=self.config.roboviewer_tool_acceleration,
            )
            if not ok:
                raise RuntimeError(message or "MoveTranslate failed")
            if not wait:
                # wrapper already polls; keep signature parity with other methods
                pass
            achieved = self._read_joints_deg(include_gripper=True)
            self._record_telemetry(
                "move_translate",
                {"dx": dx, "dy": dy, "dz": dz},
                achieved,
            )
            return achieved

    def move_to_zero(
        self,
        *,
        include_gripper: bool = True,
        wait: bool = True,
    ) -> dict[str, float]:
        targets = {name: 0.0 for name in self.config.roboviewer_joint_names}
        if include_gripper:
            targets[self.config.roboviewer_gripper_joint_name] = 0.0
        return self.move_to_joints(targets, wait=wait)

    def set_gripper(self, opening: float, *, wait: bool = True) -> dict[str, float]:
        del wait
        with self._lock:
            return self._set_gripper_locked(opening)

    def _set_gripper_locked(self, opening: float) -> dict[str, float]:
        opening = max(0.0, min(100.0, float(opening)))
        grasp = opening < 50.0
        # RoboViewer object attachment is optional. When no scene object is
        # configured, keep a logical gripper state so open/close commands still
        # behave like normal robot skills.
        if self.config.roboviewer_gripper_object_name.strip():
            self._apply_gripper(grasp=grasp)
        self._gripper_opening = 0.0 if grasp else 100.0
        return self._read_joints_deg(include_gripper=True)

    def save_pose(self, name: str) -> None:
        with self._lock:
            wrapper = self._require_wrapper()
            ok, message = wrapper.save_pose(name)
            if not ok:
                raise RuntimeError(message or "SavePose failed")

    def list_poses(self) -> list[str]:
        with self._lock:
            wrapper = self._require_wrapper()
            poses = wrapper.list_saved_poses()
            if poses is None:
                raise RuntimeError(wrapper.last_error or "Failed to list poses")
            return list(poses.keys())

    def move_to_saved_pose(self, name: str, *, wait: bool = True) -> dict[str, float]:
        with self._lock:
            wrapper = self._require_wrapper()
            ok, message = wrapper.move_to_saved_pose(
                name,
                tool_vel=self.config.roboviewer_tool_velocity,
                tool_acc=self.config.roboviewer_tool_acceleration,
                wait=wait,
            )
            if not ok:
                raise RuntimeError(message or "MoveToPose(saved) failed")
            achieved = self._read_joints_deg(include_gripper=True)
            self._record_telemetry("move_to_saved_pose", {"name": name}, achieved)
            return achieved

    def solve_ik(
        self,
        pose: list[float],
        *,
        orientation_weight: float = 1.0,
    ) -> dict[str, float]:
        del pose, orientation_weight
        raise NotImplementedError(
            "solve_ik is not available on the RoboViewer backend; "
            "use move_to_pose or move_translate and let RoboViewer plan the motion."
        )

    def drain_telemetry(self) -> list[dict]:
        with self._lock:
            drained = self._telemetry
            self._telemetry = []
            return drained

    def _apply_gripper(self, *, grasp: bool) -> None:
        wrapper = self._require_wrapper()
        object_name = self.config.roboviewer_gripper_object_name.strip()
        gripper_name = (
            self.config.roboviewer_gripper_name.strip()
            or self.config.roboviewer_robot_name.strip()
        )
        if not object_name:
            raise RuntimeError(
                "RoboViewer gripper actions require ROBOVIEWER_GRIPPER_OBJECT_NAME "
                "(scene object to attach/detach)."
            )
        if grasp:
            if not gripper_name:
                raise RuntimeError(
                    "RoboViewer grasp requires ROBOVIEWER_GRIPPER_NAME or "
                    "ROBOVIEWER_ROBOT_NAME."
                )
            ok, message = wrapper.control_gripper(
                True,
                object_name,
                gripper_name,
                self.config.roboviewer_gripper_type,
            )
        else:
            ok, message = wrapper.control_gripper(
                False,
                object_name,
                gripper_name,
                self.config.roboviewer_gripper_type,
            )
            if not ok:
                ok, message = wrapper.detach_object(object_name, keep_world_pose=True)
        if not ok:
            raise RuntimeError(message or "ControlGripper failed")

    def _record_telemetry(
        self,
        skill: str,
        commanded: dict,
        achieved: dict[str, float],
    ) -> None:
        self._telemetry.append(
            {
                "skill": skill,
                "commanded": commanded,
                "achieved": dict(achieved),
                "ts": datetime.now(timezone.utc).isoformat(),
            }
        )
