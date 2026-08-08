"""RoboGPT-style RoboViewer wrapper (gRPC transport).

Public API mirrors ``roboviewer_api/wrapper.py``: metres/radians for callers,
Y-frame mirroring between RoboGPT and RoboViewer, millimetre Cartesian writes,
and poll-to-completion after accepted motions. Transport uses the local
``api_server`` gRPC channel instead of ROS services so taskOrchestration does
not require a ROS runtime.
"""

from __future__ import annotations

import math
import time
from typing import Any, Optional, Sequence

from .roboviewer_grpc import RoboViewerGrpcClient


class bot_wrapper:
    """Expose the RoboGPT robot-wrapper API through RoboViewer gRPC."""

    backend_name = "roboviewer"

    def __init__(
        self,
        *,
        robot_name: str,
        endpoint: str = "127.0.0.1:50051",
        project: str = "",
        token_file: str = "",
        request_timeout_s: float = 12.0,
        scene_timeout_s: float = 36.0,
        connect_timeout_s: float = 3.0,
        completion_timeout_s: float = 30.0,
        poll_interval_s: float = 0.1,
        pose_position_tolerance_m: float = 0.002,
        pose_rotation_tolerance_rad: float = 0.02,
        joint_tolerance_rad: float = 0.01,
        robot_gripper_name: str = "",
        robot_gripper_type: str = "vacuum",
        machine_target_name: str = "machine",
        machine_link_name: str = "tcp",
    ) -> None:
        self.robot_name = robot_name
        self.planner_type = "roboviewer"
        self.last_error = ""
        self._project = project
        self._completion_timeout_s = completion_timeout_s
        self._poll_interval_s = poll_interval_s
        self._pose_position_tolerance_m = pose_position_tolerance_m
        self._pose_rotation_tolerance_rad = pose_rotation_tolerance_rad
        self._joint_tolerance_rad = joint_tolerance_rad
        self._robot_gripper_name = robot_gripper_name or robot_name
        self._robot_gripper_type = robot_gripper_type
        self._machine_target_name = machine_target_name
        self._machine_link_name = machine_link_name
        self._client = RoboViewerGrpcClient(
            endpoint=endpoint,
            project=project,
            robot_name=robot_name,
            token_file=token_file,
            request_timeout_s=request_timeout_s,
            scene_timeout_s=scene_timeout_s,
            connect_timeout_s=connect_timeout_s,
        )

    def connect(self) -> tuple[bool, str]:
        ready = self._client.wait_until_connected()
        if not ready.transport_ok:
            self.last_error = ready.message
            return False, ready.message
        return True, "ready"

    def close(self) -> None:
        self._client.close()

    def get_tcp(
        self,
        tool_num: int = 0,
        user_num: int = 0,
    ) -> Optional[list[float]]:
        """Return TCP position in metres and rotation in radians."""
        del tool_num, user_num
        result, pose = self._client.get_tcp()
        if pose is None:
            self.last_error = result.message or "RoboViewer TCP state is unavailable"
            return None
        return _mirror_y_pose([float(v) for v in pose])

    def get_joints(self) -> Optional[list[float]]:
        """Return current joint positions in radians."""
        result, joints = self._client.get_joints()
        if joints is None:
            self.last_error = result.message or "RoboViewer joint state is unavailable"
            return None
        return [float(v) for v in joints]

    def move_to_pose(
        self,
        pose: list[float],
        tool_vel: float = 20,
        tool_acc: float = 10,
        user_num: int = 0,
        wait: bool = True,
    ) -> tuple[bool, str]:
        """Move to a metre/radian pose and optionally wait for completion."""
        del user_num
        error = _validate_vector(pose, 6, "pose")
        if error:
            return False, error

        roboviewer_pose = _mirror_y_pose(list(pose))
        status = self._client.move_to_pose_inline(
            roboviewer_pose,
            velocity=float(tool_vel),
            acceleration=float(tool_acc),
        )
        success, message = self._from_status(status)
        if not success or not wait:
            return success, message
        return self._wait_for_pose(list(pose))

    def move_to_saved_pose(
        self,
        pose_name: str,
        tool_vel: float = 20,
        tool_acc: float = 10,
        wait: bool = True,
    ) -> tuple[bool, str]:
        status = self._client.move_to_pose_named(
            pose_name,
            velocity=float(tool_vel),
            acceleration=float(tool_acc),
        )
        success, message = self._from_status(status)
        if not success or not wait:
            return success, message
        target = self.get_saved_pose(pose_name)
        if target is None:
            return False, self.last_error
        return self._wait_for_pose(target)

    def move_to_joint(
        self,
        joints: list[float],
        joint_vel: float = 10,
        joint_acc: float = 10,
        wait: bool = True,
    ) -> tuple[bool, str]:
        error = _validate_vector(joints, None, "joints")
        if error:
            return False, error
        status = self._client.move_to_joint_inline(
            list(joints),
            velocity=float(joint_vel),
            acceleration=float(joint_acc),
        )
        success, message = self._from_status(status)
        if not success or not wait:
            return success, message
        return self._wait_for_joints(list(joints))

    def move_translate(
        self,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        tool_vel: float = 50,
        tool_acc: float = 30,
        tool_num: int = 0,
        user_num: int = 0,
    ) -> tuple[bool, str]:
        """Translate via RoboViewer's MoveTranslate RPC (metres, agent frame).

        Y is mirrored on the wire to match RoboViewer base_link conventions.
        Completion is acceptance-only: the viewport animates from live TCP and
        continuously syncs that pose back into node_bridge, so GetTcp polling
        races the animation and false-fails with a completion timeout.
        """
        del tool_num, user_num
        status = self._client.move_translate(
            float(x),
            -float(y),
            float(z),
            velocity=float(tool_vel),
            acceleration=float(tool_acc),
        )
        success, message = self._from_status(status)
        if not success:
            return success, message
        return True, message or "MoveTranslate accepted"

    def save_pose(self, pose_name: str) -> tuple[bool, str]:
        return self._from_status(self._client.save_pose(pose_name))

    def get_saved_pose(self, name: str) -> Optional[list[float]]:
        result, pose = self._client.get_saved_pose(name)
        if pose is None:
            self.last_error = (
                result.message or f"Saved RoboViewer pose '{name}' is unavailable"
            )
            return None
        return _mirror_y_pose([float(v) for v in pose])

    def list_saved_poses(self) -> Optional[dict[str, list[float]]]:
        result, names = self._client.list_poses()
        if not result.transport_ok:
            self.last_error = result.message
            return None
        out: dict[str, list[float]] = {}
        for name in names:
            pose = self.get_saved_pose(name)
            if pose is not None:
                out[name] = pose
        return out

    def control_gripper(
        self,
        state: bool,
        object_name: str,
        gripper_name: str,
        gripper_type: str = "vacuum",
        release_parent_name: str = "",
    ) -> tuple[bool, str]:
        return self._from_status(
            self._client.control_gripper(
                state=state,
                object_name=object_name,
                gripper_name=gripper_name,
                gripper_type=gripper_type,
                release_parent_name=release_parent_name,
            )
        )

    def detach_object(
        self,
        object_name: str,
        keep_world_pose: bool = True,
    ) -> tuple[bool, str]:
        return self._from_status(
            self._client.detach_object(object_name, keep_world_pose=keep_world_pose)
        )

    def control_sim_gripper(
        self,
        operation: str,
        object_name: str,
        gripper_parent: str = "robot",
    ) -> tuple[bool, str]:
        """Map the existing simulation gripper tool to native scene RPCs."""
        if not object_name.strip():
            return False, "object_name must not be empty"
        if operation == "detach":
            return self.detach_object(object_name, keep_world_pose=True)
        if operation != "attach":
            return False, "operation must be 'attach' or 'detach'"
        if gripper_parent == "machine":
            # Attach-to-machine is not exposed on the thin gRPC client used here.
            return False, "attach to machine is unsupported via gRPC wrapper"
        if gripper_parent not in {"", "robot"}:
            return False, f"Unknown gripper_parent '{gripper_parent}'"
        return self.control_gripper(
            True,
            object_name,
            self._robot_gripper_name,
            self._robot_gripper_type,
        )

    def move_in_arc(self, *_: Any, **__: Any) -> tuple[bool, str]:
        return self._unsupported("Arc motion")

    def follow_trajectory(self, *_: Any, **__: Any) -> tuple[bool, str]:
        return self._unsupported("Trajectory motion")

    def follow_waypoints(self, *_: Any, **__: Any) -> tuple[bool, str]:
        return self._unsupported("Arbitrary waypoint motion")

    def set_hand_teach(self, *_: Any, **__: Any) -> tuple[bool, str]:
        return self._unsupported("Hand teach")

    def set_io_pin(self, *_: Any, **__: Any) -> tuple[bool, str]:
        return self._unsupported("Generic robot IO")

    def _unsupported(self, operation: str) -> tuple[bool, str]:
        message = f"{operation} is unsupported in RoboViewer simulation"
        self.last_error = message
        return False, message

    def _from_status(self, status: Any) -> tuple[bool, str]:
        if not status.transport_ok:
            self.last_error = status.message or "RoboViewer transport error"
            return False, self.last_error
        self.last_error = status.message or ""
        return bool(status.success), self.last_error

    def _wait_for_pose(self, target: Sequence[float]) -> tuple[bool, str]:
        deadline = time.monotonic() + self._completion_timeout_s
        while time.monotonic() <= deadline:
            current = self.get_tcp()
            if current is not None and _pose_close(
                current,
                list(target),
                self._pose_position_tolerance_m,
                self._pose_rotation_tolerance_rad,
            ):
                return True, "RoboViewer Cartesian motion completed"
            time.sleep(self._poll_interval_s)
        return False, "RoboViewer Cartesian motion completion timed out"

    def _wait_for_joints(self, target: Sequence[float]) -> tuple[bool, str]:
        deadline = time.monotonic() + self._completion_timeout_s
        while time.monotonic() <= deadline:
            current = self.get_joints()
            if current is not None:
                same_size = len(current) == len(target)
                within_tolerance = same_size and all(
                    abs(actual - expected) <= self._joint_tolerance_rad
                    for actual, expected in zip(current, target)
                )
                if within_tolerance:
                    return True, "RoboViewer joint motion completed"
            time.sleep(self._poll_interval_s)
        return False, "RoboViewer joint motion completion timed out"


def _validate_vector(
    values: Any,
    exact_size: Optional[int],
    label: str,
) -> str:
    if not isinstance(values, (list, tuple)) or not values:
        return f"{label} must be a non-empty numeric sequence"
    if exact_size is not None and len(values) != exact_size:
        return f"{label} must contain exactly {exact_size} values"
    if not all(
        isinstance(value, (int, float)) and math.isfinite(float(value))
        for value in values
    ):
        return f"{label} must contain only finite numeric values"
    return ""


def _mirror_y_pose(pose: list[float]) -> list[float]:
    """Convert between RoboViewer and RoboGPT Cartesian frame conventions."""
    return [pose[0], -pose[1], pose[2], -pose[3], pose[4], -pose[5]]


def _pose_close(
    current: list[float],
    target: list[float],
    position_tolerance: float,
    rotation_tolerance: float,
) -> bool:
    if len(current) != 6 or len(target) != 6:
        return False
    if any(
        abs(current[index] - target[index]) > position_tolerance for index in range(3)
    ):
        return False
    return all(
        abs(
            math.atan2(
                math.sin(current[index] - target[index]),
                math.cos(current[index] - target[index]),
            )
        )
        <= rotation_tolerance
        for index in range(3, 6)
    )
