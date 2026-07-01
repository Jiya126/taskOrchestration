"""Robot-driving swarm orchestrator.

``RobotSwarmOrchestrator`` subclasses :class:`orchestration.swarm.SwarmOrchestrator`
and swaps three workers for robot-aware versions:

* planner  -> :class:`agents.robot_planner.RobotPlannerAgent`
* builder  -> :class:`agents.robot_executor.RobotExecutorAgent`
* reviewer -> :class:`agents.robot_verifier.RobotStateVerifierAgent`

Everything else (commander, memory, retry policy, tracing, tenant isolation,
event bus, run history) is inherited unchanged, so the governance loop in
``SwarmOrchestrator.run`` is reused verbatim. The robot "executor" drives the
``lerobot_agents`` LangGraph supervisor (motion / gripper / state specialists)
over a thread-safe ``RobotService`` that defaults to safe ``dry_run`` mode.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agents.robot_executor import RobotExecutorAgent
from agents.robot_planner import RobotPlannerAgent
from agents.robot_verifier import RobotStateVerifierAgent
from orchestration.swarm import SwarmOrchestrator


@dataclass
class RobotSwarmOrchestrator(SwarmOrchestrator):
    """Swarm orchestrator whose workers execute on a LeRobot SO-101 arm.

    Attributes:
        robot_config: Optional ``lerobot_agents.AgentSystemConfig``. When not
            provided, it is read from the environment (``dry_run`` defaults to
            ``True`` -- safe simulation).
        robot_system: Optional pre-built robot system exposing ``stream(goal)``
            (and ``service``). Injecting one keeps tests offline (no LLM, no
            hardware). When ``None`` a real ``RobotAgentSystem`` is created.
    """

    robot_config: Any | None = None
    robot_system: Any | None = None

    def __post_init__(self) -> None:
        super().__post_init__()

        system = self.robot_system
        if system is None:
            from lerobot_agents import AgentSystemConfig, create_robot_agent_system

            config = self.robot_config or AgentSystemConfig.from_env()
            system = create_robot_agent_system(config)

        self.robot_system = system
        self.planner = RobotPlannerAgent()
        self.builder = RobotExecutorAgent(system=system)
        self.reviewer = RobotStateVerifierAgent()

    @property
    def service(self) -> Any:
        """Expose the underlying robot service (for lifecycle/cleanup)."""
        return getattr(self.robot_system, "service", None)
