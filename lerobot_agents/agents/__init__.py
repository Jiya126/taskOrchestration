"""Framework-agnostic specialist agent specs.

Each builder returns an :class:`~lerobot_agents.agents.base.AgentSpec` bound to a
robot service (``RobotService`` or ``RoboViewerService``). These specs carry no
orchestration-framework code.
"""

from typing import Any

from .base import AgentSpec
from .gripper import gripper_agent
from .motion import motion_agent
from .state import state_agent


def all_agents(service: Any) -> list[AgentSpec]:
    """Build the full set of specialist agent specs bound to ``service``."""
    return [motion_agent(service), state_agent(service), gripper_agent(service)]


__all__ = [
    "AgentSpec",
    "motion_agent",
    "state_agent",
    "gripper_agent",
    "all_agents",
]
