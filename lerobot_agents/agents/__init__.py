"""Framework-agnostic specialist agent specs.

Each builder returns an :class:`~lerobot_agents.agents.base.AgentSpec` bound to a
:class:`~lerobot_agents.robot_service.RobotService`. These specs carry no
orchestration-framework code, so they can be consumed by the LangGraph layer in
:mod:`lerobot_agents.orchestration` or by your own custom orchestrator.
"""

from ..robot_service import RobotService
from .base import AgentSpec
from .gripper import gripper_agent
from .motion import motion_agent
from .state import state_agent


def all_agents(service: RobotService) -> list[AgentSpec]:
    """Build the full set of specialist agent specs bound to ``service``."""
    return [motion_agent(service), state_agent(service), gripper_agent(service)]


__all__ = [
    "AgentSpec",
    "motion_agent",
    "state_agent",
    "gripper_agent",
    "all_agents",
]
