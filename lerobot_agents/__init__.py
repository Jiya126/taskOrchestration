"""lerobot_agents - modular multi-agent robot control.

Layering (inner layers never import outer ones):

1. ``robot_service`` / ``roboviewer_service`` - single thread-safe robot owner.
2. ``capabilities``   - framework-agnostic skills grouped by responsibility.
3. ``agents``         - framework-agnostic specialist agent specs.
4. ``adapters``       - the ONLY LangChain/LangGraph bindings.
5. ``orchestration``  - a swappable LangGraph supervisor that wires it together.

Backend selection is via ``ROBOT_BACKEND=roboviewer|lerobot`` (default roboviewer).
``lerobot_sdk`` is imported only when the lerobot backend is selected.
"""

from __future__ import annotations

from .config import AgentSystemConfig, LLMConfig, RobotConfig

__all__ = [
    "AgentSystemConfig",
    "RobotConfig",
    "LLMConfig",
    "RobotService",
    "RoboViewerService",
    "create_robot_agent_system",
    "RobotAgentSystem",
]

__version__ = "0.1.0"


def __getattr__(name: str):
    if name == "RobotService":
        from .robot_service import RobotService

        return RobotService
    if name == "RoboViewerService":
        from .roboviewer_service import RoboViewerService

        return RoboViewerService
    if name in ("create_robot_agent_system", "RobotAgentSystem"):
        from .orchestration import RobotAgentSystem, create_robot_agent_system

        return {
            "create_robot_agent_system": create_robot_agent_system,
            "RobotAgentSystem": RobotAgentSystem,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
