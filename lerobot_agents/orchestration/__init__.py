"""Orchestration layer (LangGraph supervisor).

Ties the framework-agnostic pieces together into a runnable system. Swappable:
the function below is the only place the default LangGraph supervisor is wired up.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..adapters.llm import make_llm
from ..agents import all_agents
from ..agents.base import AgentSpec
from ..config import AgentSystemConfig
from .supervisor import build_supervisor


@dataclass
class RobotAgentSystem:
    """Bundle of the assembled, runnable multi-agent system."""

    config: AgentSystemConfig
    service: Any
    specs: list[AgentSpec]
    supervisor: object  # compiled LangGraph graph

    def invoke(self, goal: str) -> dict:
        """Run a natural-language goal to completion and return the final state."""
        return self.supervisor.invoke({"messages": [{"role": "user", "content": goal}]})

    def stream(self, goal: str):
        """Stream intermediate steps while running a goal."""
        return self.supervisor.stream({"messages": [{"role": "user", "content": goal}]})


def _create_robot_service(config: AgentSystemConfig, *, connect: bool) -> Any:
    """Construct the configured robot backend without importing unused SDKs."""
    backend = (config.robot.backend or "roboviewer").strip().lower()
    if backend == "roboviewer":
        from ..roboviewer_service import RoboViewerService

        service = RoboViewerService.instance(config.robot)
    elif backend == "lerobot":
        from ..robot_service import RobotService

        service = RobotService.instance(config.robot)
    else:
        raise ValueError(
            f"Unknown robot backend {backend!r}; expected 'roboviewer' or 'lerobot'"
        )
    if connect:
        service.connect()
    return service


def create_robot_agent_system(
    config: AgentSystemConfig | None = None,
    *,
    connect: bool = True,
) -> RobotAgentSystem:
    """Assemble the full system: robot service + specialist agents + supervisor."""
    config = config or AgentSystemConfig.from_env()
    service = _create_robot_service(config, connect=connect)
    specs = all_agents(service)
    llm = make_llm(config.llm)
    supervisor = build_supervisor(specs, llm)
    return RobotAgentSystem(
        config=config, service=service, specs=specs, supervisor=supervisor
    )


__all__ = [
    "RobotAgentSystem",
    "create_robot_agent_system",
    "build_supervisor",
]
