"""lerobot_agents - a modular multi-agent control layer for the LeRobot SO-101 arm.

Layering (inner layers never import outer ones):

1. ``robot_service``  - single thread-safe owner of the hardware (pure Python).
2. ``capabilities``   - framework-agnostic skills grouped by responsibility.
3. ``agents``         - framework-agnostic specialist agent specs.
4. ``adapters``       - the ONLY LangChain/LangGraph bindings.
5. ``orchestration``  - a swappable LangGraph supervisor that wires it together.

The core layers (1-3) have no orchestration-framework dependency, so you can
drive the same capabilities/agents from your own custom orchestration. The
framework-coupled layers (4-5) are imported lazily so importing this package stays
lightweight and does not require LangChain to be installed.
"""

from __future__ import annotations

from .config import AgentSystemConfig, LLMConfig, RobotConfig
from .robot_service import RobotService

__all__ = [
    "AgentSystemConfig",
    "RobotConfig",
    "LLMConfig",
    "RobotService",
    "create_robot_agent_system",
    "RobotAgentSystem",
]

__version__ = "0.1.0"


def __getattr__(name: str):
    # Lazily expose the orchestration helpers (they import LangChain/LangGraph).
    if name in ("create_robot_agent_system", "RobotAgentSystem"):
        from .orchestration import RobotAgentSystem, create_robot_agent_system

        return {
            "create_robot_agent_system": create_robot_agent_system,
            "RobotAgentSystem": RobotAgentSystem,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
