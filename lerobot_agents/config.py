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


@dataclass
class RobotConfig:
    """Settings for the physical (or simulated) arm.

    Attributes:
        port: Serial port of the bus-servo adapter (e.g. ``/dev/ttyACM0``).
        robot_id: lerobot calibration id.
        robot_type: ``so101_follower`` or ``so100_follower``.
        dry_run: If ``True``, no hardware is opened; motions update an in-memory
            simulated state instead. Safe default for developing agents.
        max_relative_target: Optional per-step joint clamp passed to the SDK.
        joint_limit_deg: Soft absolute clamp applied to arm-joint targets.
    """

    port: str = "/dev/ttyACM0"
    robot_id: str = "so101_arm"
    robot_type: str = "so101_follower"
    dry_run: bool = True
    max_relative_target: float | None = None
    joint_limit_deg: float = 180.0

    @classmethod
    def from_env(cls) -> "RobotConfig":
        return cls(
            port=os.getenv("ROBOT_PORT", cls.port),
            robot_id=os.getenv("ROBOT_ID", cls.robot_id),
            robot_type=os.getenv("ROBOT_TYPE", cls.robot_type),
            dry_run=_env_bool("DRY_RUN", cls.dry_run),
            max_relative_target=_env_float("MAX_RELATIVE_TARGET", cls.max_relative_target),
            joint_limit_deg=_env_float("JOINT_LIMIT_DEG", cls.joint_limit_deg) or cls.joint_limit_deg,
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
