"""Configuration for the lerobot_agents system.

This module is intentionally free of any orchestration-framework imports
(LangChain/LangGraph). It only describes *what* to run; the adapter layer
decides *how*.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float | None) -> float | None:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return float(raw)


def _env_csv(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


# Default joint names used by motion skills (degrees API). RoboViewer returns
# anonymous joint vectors; these names map list indices for the agent layer.
DEFAULT_ARM_JOINT_NAMES: tuple[str, ...] = (
    "shoulder_pan",
    "shoulder_lift",
    "elbow_flex",
    "wrist_flex",
    "wrist_roll",
)
DEFAULT_GRIPPER_JOINT = "gripper"

# RoboViewer's stock arms (EC63/EC64/EC612/CS66) are 6-DOF and name their URDF
# joints joint1..joint6. Sending the 5-name LeRobot map at a 6-DOF arm silently
# drops joint6 and makes the agent address joints the robot does not have.
DEFAULT_ROBOVIEWER_JOINT_NAMES: tuple[str, ...] = (
    "joint1",
    "joint2",
    "joint3",
    "joint4",
    "joint5",
    "joint6",
)


@dataclass
class RobotConfig:
    """Settings for the physical (or simulated) arm.

    Attributes:
        backend: ``roboviewer`` (gRPC sim) or ``lerobot`` (SDK / dry-run).
        port: Serial port of the bus-servo adapter (LeRobot only).
        robot_id: lerobot calibration id.
        robot_type: ``so101_follower`` or ``so100_follower``.
        dry_run: If ``True`` (LeRobot only), no hardware is opened.
        max_relative_target: Optional per-step joint clamp passed to the SDK.
        joint_limit_deg: Soft absolute clamp applied to arm-joint targets.
    """

    backend: str = "roboviewer"
    port: str = "/dev/ttyACM0"
    robot_id: str = "so101_arm"
    robot_type: str = "so101_follower"
    dry_run: bool = True
    max_relative_target: float | None = None
    joint_limit_deg: float = 180.0

    # --- RoboViewer gRPC ---
    roboviewer_endpoint: str = "127.0.0.1:50051"
    roboviewer_project: str = ""
    roboviewer_robot_name: str = ""
    # Empty => auto-use ~/.roboviewer/bridge-token when that file exists.
    roboviewer_token_file: str = ""
    roboviewer_request_timeout_s: float = 12.0
    roboviewer_scene_timeout_s: float = 36.0
    roboviewer_connect_timeout_s: float = 3.0
    roboviewer_completion_timeout_s: float = 30.0
    roboviewer_poll_interval_s: float = 0.1
    roboviewer_pose_position_tolerance_m: float = 0.002
    roboviewer_pose_rotation_tolerance_rad: float = 0.02
    roboviewer_joint_tolerance_rad: float = 0.01
    roboviewer_tool_velocity: float = 30.0
    roboviewer_tool_acceleration: float = 30.0
    roboviewer_gripper_object_name: str = ""
    roboviewer_gripper_name: str = ""
    roboviewer_gripper_type: str = "vacuum"
    roboviewer_joint_names: tuple[str, ...] = DEFAULT_ROBOVIEWER_JOINT_NAMES
    roboviewer_gripper_joint_name: str = DEFAULT_GRIPPER_JOINT

    @classmethod
    def from_env(cls) -> "RobotConfig":
        backend = os.getenv("ROBOT_BACKEND", cls.backend).strip().lower()
        if backend not in {"roboviewer", "lerobot"}:
            raise ValueError(
                f"ROBOT_BACKEND must be 'roboviewer' or 'lerobot', got {backend!r}"
            )
        return cls(
            backend=backend,
            port=os.getenv("ROBOT_PORT", cls.port),
            robot_id=os.getenv("ROBOT_ID", cls.robot_id),
            robot_type=os.getenv("ROBOT_TYPE", cls.robot_type),
            dry_run=_env_bool("DRY_RUN", cls.dry_run),
            max_relative_target=_env_float("MAX_RELATIVE_TARGET", cls.max_relative_target),
            joint_limit_deg=_env_float("JOINT_LIMIT_DEG", cls.joint_limit_deg)
            or cls.joint_limit_deg,
            roboviewer_endpoint=os.getenv(
                "ROBOVIEWER_ENDPOINT", cls.roboviewer_endpoint
            ),
            roboviewer_project=os.getenv(
                "ROBOVIEWER_PROJECT", cls.roboviewer_project
            ),
            roboviewer_robot_name=os.getenv(
                "ROBOVIEWER_ROBOT_NAME", cls.roboviewer_robot_name
            ),
            roboviewer_token_file=os.getenv(
                "ROBOVIEWER_TOKEN_FILE", cls.roboviewer_token_file
            ),
            roboviewer_request_timeout_s=_env_float(
                "ROBOVIEWER_REQUEST_TIMEOUT_S", cls.roboviewer_request_timeout_s
            )
            or cls.roboviewer_request_timeout_s,
            roboviewer_scene_timeout_s=_env_float(
                "ROBOVIEWER_SCENE_TIMEOUT_S", cls.roboviewer_scene_timeout_s
            )
            or cls.roboviewer_scene_timeout_s,
            roboviewer_connect_timeout_s=_env_float(
                "ROBOVIEWER_CONNECT_TIMEOUT_S", cls.roboviewer_connect_timeout_s
            )
            or cls.roboviewer_connect_timeout_s,
            roboviewer_completion_timeout_s=_env_float(
                "ROBOVIEWER_COMPLETION_TIMEOUT_S",
                cls.roboviewer_completion_timeout_s,
            )
            or cls.roboviewer_completion_timeout_s,
            roboviewer_poll_interval_s=_env_float(
                "ROBOVIEWER_POLL_INTERVAL_S", cls.roboviewer_poll_interval_s
            )
            or cls.roboviewer_poll_interval_s,
            roboviewer_pose_position_tolerance_m=_env_float(
                "ROBOVIEWER_POSE_POSITION_TOLERANCE_M",
                cls.roboviewer_pose_position_tolerance_m,
            )
            or cls.roboviewer_pose_position_tolerance_m,
            roboviewer_pose_rotation_tolerance_rad=_env_float(
                "ROBOVIEWER_POSE_ROTATION_TOLERANCE_RAD",
                cls.roboviewer_pose_rotation_tolerance_rad,
            )
            or cls.roboviewer_pose_rotation_tolerance_rad,
            roboviewer_joint_tolerance_rad=_env_float(
                "ROBOVIEWER_JOINT_TOLERANCE_RAD",
                cls.roboviewer_joint_tolerance_rad,
            )
            or cls.roboviewer_joint_tolerance_rad,
            roboviewer_tool_velocity=_env_float(
                "ROBOVIEWER_TOOL_VELOCITY", cls.roboviewer_tool_velocity
            )
            or cls.roboviewer_tool_velocity,
            roboviewer_tool_acceleration=_env_float(
                "ROBOVIEWER_TOOL_ACCELERATION", cls.roboviewer_tool_acceleration
            )
            or cls.roboviewer_tool_acceleration,
            roboviewer_gripper_object_name=os.getenv(
                "ROBOVIEWER_GRIPPER_OBJECT_NAME", cls.roboviewer_gripper_object_name
            ),
            roboviewer_gripper_name=os.getenv(
                "ROBOVIEWER_GRIPPER_NAME", cls.roboviewer_gripper_name
            ),
            roboviewer_gripper_type=os.getenv(
                "ROBOVIEWER_GRIPPER_TYPE", cls.roboviewer_gripper_type
            ),
            roboviewer_joint_names=_env_csv(
                "ROBOVIEWER_JOINT_NAMES", cls.roboviewer_joint_names
            ),
            roboviewer_gripper_joint_name=os.getenv(
                "ROBOVIEWER_GRIPPER_JOINT_NAME", cls.roboviewer_gripper_joint_name
            ),
        )


@dataclass
class LLMConfig:
    """Settings for the chat model used by the orchestration layer.

    Only the ``adapters``/``orchestration`` layers read this; the core agent
    specs and capabilities never touch an LLM directly.
    """

    provider: str = "openai"
    model: str = "gpt-4o-mini"
    temperature: float = 0.0

    @classmethod
    def from_env(cls) -> "LLMConfig":
        return cls(
            provider=os.getenv("LLM_PROVIDER", cls.provider),
            model=os.getenv("LLM_MODEL", cls.model),
            temperature=_env_float("LLM_TEMPERATURE", cls.temperature) or 0.0,
        )


@dataclass
class AgentSystemConfig:
    """Top-level configuration bundle."""

    robot: RobotConfig = field(default_factory=RobotConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)

    @classmethod
    def from_env(cls) -> "AgentSystemConfig":
        return cls(robot=RobotConfig.from_env(), llm=LLMConfig.from_env())
