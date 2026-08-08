"""Robot-driving swarm orchestrator.

``RobotSwarmOrchestrator`` subclasses :class:`orchestration.swarm.SwarmOrchestrator`
and swaps three workers for robot-aware versions:

* planner  -> :class:`agents.robot_planner.RobotPlannerAgent`
* builder  -> :class:`agents.robot_executor.RobotExecutorAgent`
* reviewer -> :class:`agents.robot_verifier.RobotStateVerifierAgent`

Everything else (commander, memory, retry policy, tracing, tenant isolation,
event bus, run history) is inherited unchanged, so the governance loop in
``SwarmOrchestrator.run`` is reused verbatim. The robot executor drives the
``lerobot_agents`` LangGraph supervisor (motion / gripper / state specialists)
over a thread-safe backend (``RoboViewerService`` by default, or ``RobotService``
for LeRobot).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agents.robot_executor import RobotExecutorAgent
from agents.robot_planner import RobotPlannerAgent
from agents.robot_verifier import RobotStateVerifierAgent
from collector import CLIFeedbackPrompter, MemoryCollector, NoopFeedbackPrompter
from memory.bundle_store import BundleStore
from memory.pack_store import PackStore
from memory.retrieval import MemoryRetrievalRouter
from orchestration.swarm import RunContext, SwarmOrchestrator


@dataclass
class RobotSwarmOrchestrator(SwarmOrchestrator):
    """Swarm orchestrator whose workers execute on a configured robot backend.

    Attributes:
        robot_config: Optional ``lerobot_agents.AgentSystemConfig``. When not
            provided, it is read from the environment (``ROBOT_BACKEND`` defaults
            to ``roboviewer``).
        robot_system: Optional pre-built robot system exposing ``stream(goal)``
            (and ``service``). Injecting one keeps tests offline (no LLM, no
            hardware). When ``None`` a real ``RobotAgentSystem`` is created.
        memory_packs: When a list (including empty), recall is pack-scoped only.
            ``None`` keeps legacy global memory (shared state + robot_knowledge).
            Empty list means no pack recall.
    """

    robot_config: Any | None = None
    robot_system: Any | None = None
    feedback: str = "noop"  # "noop" (CI/automated) or "cli" (interactive operator)
    bundle_root: str = "memory/bundles"
    pack_root: str = "memory/packs"
    memory_packs: list[str] | None = None
    # Robot path: archive runs as bundles only; do not grow legacy shared_state.
    persist_legacy_memory: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()

        system = self.robot_system
        if system is None:
            from lerobot_agents import AgentSystemConfig, create_robot_agent_system

            config = self.robot_config or AgentSystemConfig.from_env()
            system = create_robot_agent_system(config)

        self.robot_system = system
        active_config = self.robot_config or getattr(system, "config", None)
        self.planner = RobotPlannerAgent()
        self.builder = RobotExecutorAgent(system=system)
        self.reviewer = RobotStateVerifierAgent()
        backend = getattr(getattr(active_config, "robot", None), "backend", None)

        if self.post_task_hook is None:
            prompter = (
                CLIFeedbackPrompter() if self.feedback == "cli" else NoopFeedbackPrompter()
            )
            # When packs are selected, write new bundles into the first pack.
            write_root = self.bundle_root
            if self.memory_packs:
                write_root = str(PackStore(self.pack_root).pack_dir(self.memory_packs[0]) / "bundles")
            self.collector = MemoryCollector(
                bundle_store=BundleStore(write_root),
                feedback_prompter=prompter,
            )
            # Bundles are always written by the collector, but not injected into
            # recall by default (use_bundles=False). Legacy shared_state is also
            # kept write-side-only for now so past conversation noise stays out of
            # planner context; only the knowledge graph is recalled until you
            # explicitly re-enable lanes.
            self.memory.retriever = MemoryRetrievalRouter(
                legacy_store=self.memory_backend,
                bundle_store=self.collector.bundle_store,
                known_joint_names=self._known_joint_names(),
                backend=backend,
                memory_packs=self.memory_packs,
                pack_root=self.pack_root,
                use_bundles=False,
                use_legacy=False,
                use_graph=True,
            )
            self.post_task_hook = self.collector.collect

    def _known_joint_names(self) -> set[str]:
        """Joint vocabulary of the active backend, used to drop stale lessons."""
        names = getattr(self.service, "arm_joint_names", None) or ()
        return {str(name) for name in names} | {"gripper"}

    def _augment_run_context(self, run_context: RunContext) -> None:
        """Fill robot-specific fields: drained telemetry + config digest."""
        service = self.service
        if service is not None and hasattr(service, "drain_telemetry"):
            run_context.telemetry = service.drain_telemetry()
        robot = getattr(self.robot_config, "robot", None)
        if robot is not None:
            digest = {
                "backend": getattr(robot, "backend", "unknown"),
            }
            if getattr(robot, "backend", "") == "roboviewer":
                digest.update(
                    {
                        "endpoint": robot.roboviewer_endpoint,
                        "project": robot.roboviewer_project,
                        "robot_name": robot.roboviewer_robot_name,
                    }
                )
            else:
                digest.update(
                    {
                        "dry_run": robot.dry_run,
                        "joint_limit_deg": robot.joint_limit_deg,
                        "max_relative_target": robot.max_relative_target,
                    }
                )
            run_context.robot_config_digest = digest

    @property
    def service(self) -> Any:
        """Expose the underlying robot service (for lifecycle/cleanup)."""
        return getattr(self.robot_system, "service", None)
