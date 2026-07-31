"""Minimal gRPC client for RoboViewer's RobotControl service."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import grpc

from .generated import robot_control_pb2 as pb
from .generated import robot_control_pb2_grpc as pb_grpc


@dataclass(frozen=True)
class CommandResult:
    transport_ok: bool
    success: bool
    message: str
    code: Optional[str] = None


class RoboViewerGrpcClient:
    """Unary RPC helper over ``roboviewer.api.v1.RobotControl``."""

    def __init__(
        self,
        *,
        endpoint: str = "127.0.0.1:50051",
        project: str = "",
        robot_name: str = "",
        token_file: str = "",
        request_timeout_s: float = 12.0,
        scene_timeout_s: float = 36.0,
        connect_timeout_s: float = 3.0,
        wait_for_ready: bool = False,
    ) -> None:
        if not endpoint.strip():
            raise ValueError("RoboViewer endpoint must not be empty")
        self.endpoint = endpoint
        self.project = project
        self.robot_name = robot_name
        self.request_timeout_s = request_timeout_s
        self.scene_timeout_s = scene_timeout_s
        self.connect_timeout_s = connect_timeout_s
        self.wait_for_ready = wait_for_ready
        self._auth_token = _resolve_token(token_file)
        self._channel = grpc.insecure_channel(endpoint)
        self._stub = pb_grpc.RobotControlStub(self._channel)

    def close(self) -> None:
        self._channel.close()

    def wait_until_connected(self, timeout_s: Optional[float] = None) -> CommandResult:
        timeout = timeout_s if timeout_s is not None else self.connect_timeout_s
        readiness = grpc.channel_ready_future(self._channel)
        try:
            readiness.result(timeout=timeout)
        except grpc.FutureTimeoutError:
            return CommandResult(
                transport_ok=False,
                success=False,
                message=(
                    f"RoboViewer API at {self.endpoint} was not ready "
                    f"within {timeout:.3f}s"
                ),
                code="DEADLINE_EXCEEDED",
            )
        finally:
            readiness.cancel()
        return CommandResult(transport_ok=True, success=True, message="ready")

    def get_tcp(self, robot_name: str = "") -> tuple[CommandResult, Optional[list[float]]]:
        result, response = self._call(
            self._stub.GetTcp,
            pb.RobotStateRequest(robot_name=robot_name or self.robot_name),
            self.request_timeout_s,
        )
        if not result.transport_ok or response is None:
            return result, None
        if not response.available:
            return (
                CommandResult(
                    transport_ok=True,
                    success=False,
                    message="TCP state unavailable",
                ),
                None,
            )
        pose = response.pose
        return result, [pose.x, pose.y, pose.z, pose.rx, pose.ry, pose.rz]

    def get_joints(self, robot_name: str = "") -> tuple[CommandResult, Optional[list[float]]]:
        result, response = self._call(
            self._stub.GetJoints,
            pb.RobotStateRequest(robot_name=robot_name or self.robot_name),
            self.request_timeout_s,
        )
        if not result.transport_ok or response is None:
            return result, None
        if not response.available:
            return (
                CommandResult(
                    transport_ok=True,
                    success=False,
                    message="Joint state unavailable",
                ),
                None,
            )
        return result, list(response.joints.values)

    def move_to_pose_inline(
        self,
        pose_m_rad: Sequence[float],
        *,
        velocity: float = 0.0,
        acceleration: float = 0.0,
    ) -> CommandResult:
        """Move using inline pose: XYZ metres converted to millimetres; r* radians."""
        x, y, z, rx, ry, rz = pose_m_rad
        request = pb.MoveToPoseRequest(
            project=self.project,
            pose_name="",
            inline_pose=pb.Pose(
                x=float(x) * 1000.0,
                y=float(y) * 1000.0,
                z=float(z) * 1000.0,
                rx=float(rx),
                ry=float(ry),
                rz=float(rz),
            ),
            params=self._params(velocity, acceleration),
        )
        return self._status_call(self._stub.MoveToPose, request, self.request_timeout_s)

    def move_to_pose_named(
        self,
        pose_name: str,
        *,
        velocity: float = 0.0,
        acceleration: float = 0.0,
    ) -> CommandResult:
        request = pb.MoveToPoseRequest(
            project=self.project,
            pose_name=pose_name,
            params=self._params(velocity, acceleration),
        )
        return self._status_call(self._stub.MoveToPose, request, self.request_timeout_s)

    def move_to_joint_inline(
        self,
        joints_rad: Sequence[float],
        *,
        velocity: float = 0.0,
        acceleration: float = 0.0,
    ) -> CommandResult:
        request = pb.MoveToJointRequest(
            project=self.project,
            inline_joints=pb.Joints(values=[float(v) for v in joints_rad]),
            params=self._params(velocity, acceleration),
        )
        return self._status_call(self._stub.MoveToJoint, request, self.request_timeout_s)

    def move_translate(
        self,
        dx_m: float,
        dy_m: float,
        dz_m: float,
        *,
        velocity: float = 0.0,
        acceleration: float = 0.0,
    ) -> CommandResult:
        request = pb.MoveTranslateRequest(
            dx_m=float(dx_m),
            dy_m=float(dy_m),
            dz_m=float(dz_m),
            params=self._params(velocity, acceleration),
        )
        return self._status_call(
            self._stub.MoveTranslate, request, self.request_timeout_s
        )

    def save_pose(self, pose_name: str) -> CommandResult:
        request = pb.SavePoseRequest(
            project=self.project,
            pose_name=pose_name,
            robot_name=self.robot_name,
        )
        return self._status_call(self._stub.SavePose, request, self.request_timeout_s)

    def list_poses(self) -> tuple[CommandResult, list[str]]:
        result, response = self._call(
            self._stub.ListPoses,
            pb.ListPosesRequest(project=self.project),
            self.request_timeout_s,
        )
        if not result.transport_ok or response is None:
            return result, []
        return result, [entry.name for entry in response.poses]

    def get_saved_pose(self, name: str) -> tuple[CommandResult, Optional[list[float]]]:
        result, response = self._call(
            self._stub.GetSavedPose,
            pb.GetSavedPoseRequest(project=self.project, name=name),
            self.request_timeout_s,
        )
        if not result.transport_ok or response is None:
            return result, None
        if not response.available:
            return (
                CommandResult(
                    transport_ok=True,
                    success=False,
                    message=f"Saved pose '{name}' unavailable",
                ),
                None,
            )
        pose = response.pose
        return result, [pose.x, pose.y, pose.z, pose.rx, pose.ry, pose.rz]

    def control_gripper(
        self,
        *,
        state: bool,
        object_name: str,
        gripper_name: str = "",
        gripper_type: str = "vacuum",
        release_parent_name: str = "",
    ) -> CommandResult:
        request = pb.ControlGripperRequest(
            state=state,
            object_name=object_name,
            gripper_name=gripper_name,
            gripper_type=gripper_type,
            release_parent_name=release_parent_name,
        )
        return self._status_call(
            self._stub.ControlGripper, request, self.scene_timeout_s
        )

    def detach_object(
        self,
        object_name: str,
        *,
        keep_world_pose: bool = True,
    ) -> CommandResult:
        request = pb.DetachObjectRequest(
            object_name=object_name,
            keep_world_pose=keep_world_pose,
        )
        return self._status_call(
            self._stub.DetachObject, request, self.scene_timeout_s
        )

    def _params(self, velocity: float, acceleration: float) -> Any:
        return pb.MotionParams(
            tool_velocity=float(velocity),
            tool_acceleration=float(acceleration),
            robot_name=self.robot_name,
        )

    def _metadata(self) -> tuple[tuple[str, str], ...]:
        if not self._auth_token:
            return ()
        return (("x-bridge-token", self._auth_token),)

    def _call(
        self,
        rpc: Any,
        request: Any,
        timeout_s: float,
    ) -> tuple[CommandResult, Any]:
        try:
            response = rpc(
                request,
                timeout=timeout_s,
                metadata=self._metadata(),
                wait_for_ready=self.wait_for_ready,
            )
        except grpc.RpcError as error:
            return (
                CommandResult(
                    transport_ok=False,
                    success=False,
                    message=error.details() or str(error),
                    code=str(error.code()),
                ),
                None,
            )
        return (
            CommandResult(transport_ok=True, success=True, message="ok"),
            response,
        )

    def _status_call(
        self,
        rpc: Any,
        request: Any,
        timeout_s: float,
    ) -> CommandResult:
        transport, response = self._call(rpc, request, timeout_s)
        if not transport.transport_ok or response is None:
            return transport
        return CommandResult(
            transport_ok=True,
            success=bool(response.success),
            message=str(response.message or ""),
        )


def _resolve_token(token_file: str) -> str:
    if token_file:
        path = Path(token_file).expanduser().resolve(strict=True)
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise PermissionError(
                f"Token file {path} must not be accessible by group or others"
            )
        token = path.read_text(encoding="utf-8").strip()
        if not token:
            raise ValueError(f"Token file {path} is empty")
        return token
    return os.environ.get("ROBOVIEWER_BRIDGE_TOKEN", "").strip()
