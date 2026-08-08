"""Swarm orchestrator for the commander-worker agent flow."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from agents.builder import BuilderAgent
from agents.commander import CommanderAgent
from agents.memory_agent import MemoryAgent
from agents.planner import PlannerAgent
from agents.reviewer import ReviewerAgent
from memory import MemoryStore
from memory.base import MemoryBackend, RunHistoryBackend
from memory.sqlite_store import SQLiteStore
from orchestration.event_bus import EventBus
from orchestration.retry_policy import RetryPolicy
from orchestration.run_history import RunHistoryStore
from orchestration.structured_logger import StructuredRunLogger, build_json_logger
from orchestration.tenant import Tenant, TenantContext
from orchestration.trace_store import TraceStore
from orchestration.tracing import TraceRecorder


@dataclass
class RunContext:
    """Accumulator of what one orchestration run knew and did.

    Assembled from data ``run()`` already has locally, then handed to the
    optional ``post_task_hook`` (e.g. the memory collector).
    """

    goal: str = ""
    normalized_brief: str = ""
    injected_memory_ids: list[str] = field(default_factory=list)
    robot_config_digest: dict[str, Any] = field(default_factory=dict)
    telemetry: list[dict[str, Any]] = field(default_factory=list)
    trace_id: str = ""
    structured_run_id: str = ""
    tenant_id: str = ""
    attempts: int = 1


@dataclass
class SwarmOrchestrator:
    """Coordinate commander, planner, builder, reviewer, and memory agents."""

    memory_path: str | Path = "memory/shared_state.json"
    history_path: str | Path = "memory/run_history.json"
    persistence_backend: str = "json"
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    event_bus: EventBus = field(default_factory=EventBus)
    tenant_context: TenantContext = field(
        default_factory=lambda: TenantContext(
            tenant=Tenant(name="default-tenant")
        )
    )
    post_task_hook: Callable[[RunContext, dict[str, Any]], Any] | None = None
    # When True: skip recall (incl. knowledge graph), skip remember, skip collector.
    # Use this to baseline tool selection without memory bias.
    disable_memory: bool = False
    # When False: still run the bundle collector, but do not append compact entries
    # to the legacy shared_state / sqlite memory store.
    persist_legacy_memory: bool = True

    def __post_init__(self) -> None:
        """Initialize deterministic orchestration components."""
        self.commander = CommanderAgent()
        self.planner = PlannerAgent()
        self.builder = BuilderAgent()
        self.reviewer = ReviewerAgent()

        self.memory_backend: MemoryBackend
        self.history_backend: RunHistoryBackend

        if self.persistence_backend == "sqlite":
            sqlite_store = SQLiteStore("memory/orchestration.db")
            self.memory_backend = sqlite_store
            self.history_backend = sqlite_store
        else:
            self.memory_backend = MemoryStore(self.memory_path)
            self.history_backend = RunHistoryStore(self.history_path)

        self.memory = MemoryAgent(self.memory_backend)

        self.structured_logger = StructuredRunLogger(
            logger=build_json_logger(),
        )

        self.trace_recorder = TraceRecorder()
        self.trace_store = TraceStore()

    def run(self, goal: str) -> dict[str, Any]:
        """Run the full orchestration loop for a user goal."""
        orchestration_span = self.trace_recorder.start_span(
            "orchestration.run",
            goal=goal,
            backend=self.persistence_backend,
            tenant_id=self.tenant_context.tenant.tenant_id,
            workflow_namespace=self.tenant_context.workflow_namespace,
        )

        self.structured_logger.info(
            "orchestration_started",
            backend=self.persistence_backend,
            goal=goal,
            trace_id=self.trace_recorder.trace_id,
            tenant_id=self.tenant_context.tenant.tenant_id,
            workflow_namespace=self.tenant_context.workflow_namespace,
        )

        commander_span = self.trace_recorder.start_span(
            "commander.accept_goal",
            orchestration_span.span_id,
        )

        self.event_bus.log(
            "CommanderAgent",
            "accepted_goal",
            {
                "goal": goal,
                "tenant_id": self.tenant_context.tenant.tenant_id,
            },
        )

        brief = self.commander.accept_goal(goal)
        commander_span.finish(goal=brief["goal"])

        memory_span = self.trace_recorder.start_span(
            "memory.recall",
            orchestration_span.span_id,
        )

        if self.disable_memory:
            recalled_feedback: list[str] = []
            injected_memory_ids: list[str] = []
        elif hasattr(self.memory, "recall_instruction_lines"):
            memory_context = self.memory.recall_context(brief["goal"])
            recalled_feedback = memory_context.to_instruction_lines()
            injected_memory_ids = [
                str(item.metadata.get("bundle_id") or item.metadata.get("record_id") or "")
                for item in memory_context.ranked()
                if item.metadata.get("bundle_id") or item.metadata.get("record_id")
            ]
        else:
            recalled_feedback = self.memory.recall(brief["goal"])
            injected_memory_ids = []

        self.event_bus.log(
            "MemoryAgent",
            "recalled_feedback",
            {
                "feedback": recalled_feedback,
                "disabled": self.disable_memory,
                "tenant_id": self.tenant_context.tenant.tenant_id,
            },
        )

        memory_span.finish(recalled_feedback=len(recalled_feedback))

        planner_span = self.trace_recorder.start_span(
            "planner.plan",
            orchestration_span.span_id,
        )

        task_graph = self.planner.plan(brief["goal"], recalled_feedback)

        self.event_bus.log(
            "PlannerAgent",
            "created_task_graph",
            {
                **task_graph.to_dict(),
                "tenant_id": self.tenant_context.tenant.tenant_id,
            },
        )

        planner_span.finish(task_count=len(task_graph.to_dict()["nodes"]))

        draft, review, attempts = self._run_retry_loop(
            brief["goal"],
            task_graph,
            recalled_feedback,
        )

        persistence_span = self.trace_recorder.start_span(
            "memory.persist",
            orchestration_span.span_id,
        )

        if self.disable_memory:
            memory_entry = {
                "goal": brief["goal"],
                "skipped": True,
                "reason": "disable_memory",
            }
        elif not self.persist_legacy_memory:
            memory_entry = {
                "goal": brief["goal"],
                "skipped": True,
                "reason": "persist_legacy_memory_disabled",
            }
        else:
            memory_entry = self.memory.remember(brief["goal"], review, draft)

        self.event_bus.log(
            "MemoryAgent",
            "stored_feedback",
            {
                **memory_entry,
                "tenant_id": self.tenant_context.tenant.tenant_id,
            },
        )

        persistence_span.finish()

        result = self._build_result(
            brief["goal"],
            task_graph.to_dict(),
            draft,
            review,
        )

        result["attempts"] = attempts
        result["memory_disabled"] = self.disable_memory

        orchestration_span.finish(
            approved=review["approved"],
            attempts=attempts,
        )

        result = self._complete_run(result, review)

        if self.post_task_hook is not None and not self.disable_memory:
            run_context = RunContext(
                goal=brief["goal"],
                normalized_brief=brief.get("success_criteria", ""),
                injected_memory_ids=injected_memory_ids,
                trace_id=self.trace_recorder.trace_id,
                structured_run_id=self.structured_logger.run_id,
                tenant_id=self.tenant_context.tenant.tenant_id,
                attempts=attempts,
            )
            self._augment_run_context(run_context)
            self.post_task_hook(run_context, result)

        return result

    def _augment_run_context(self, run_context: RunContext) -> None:
        """Subclass hook to enrich the run context (e.g. robot telemetry)."""

    async def arun(self, goal: str) -> dict[str, Any]:
        """Run the orchestration loop through an async-compatible entrypoint."""
        return await asyncio.to_thread(self.run, goal)

    def _run_retry_loop(
        self,
        goal: str,
        task_graph: Any,
        recalled_feedback: list[str],
    ) -> tuple[dict[str, Any], dict[str, Any], int]:
        """Run a bounded synchronous retry loop."""
        attempt = 1

        while True:
            build_span = self.trace_recorder.start_span(
                "builder.build",
                attributes={"attempt": attempt},
            )

            draft = self.builder.build(goal, task_graph, recalled_feedback)

            self.event_bus.log(
                "BuilderAgent",
                "created_draft",
                {
                    "artifact_type": draft["artifact_type"],
                    "attempt": attempt,
                    "tenant_id": self.tenant_context.tenant.tenant_id,
                },
            )

            build_span.finish(artifact_type=draft["artifact_type"])

            review_span = self.trace_recorder.start_span(
                "reviewer.review",
                attributes={"attempt": attempt},
            )

            review = self.reviewer.review(draft)

            self.event_bus.log(
                "ReviewerAgent",
                "reviewed_draft",
                {
                    **review,
                    "attempt": attempt,
                    "tenant_id": self.tenant_context.tenant.tenant_id,
                },
            )

            review_span.finish(approved=review["approved"])

            retry_decision = self.retry_policy.decide(attempt, review)

            self.event_bus.log(
                "RetryPolicy",
                retry_decision.reason,
                {
                    "attempt": attempt,
                    "should_retry": retry_decision.should_retry,
                    "tenant_id": self.tenant_context.tenant.tenant_id,
                },
            )

            if not retry_decision.should_retry:
                return draft, review, attempt

            attempt = retry_decision.next_attempt
            recommended = str(review.get("recommended_next_instruction", "")).strip()
            if recommended:
                recalled_feedback.append(f"Retry correction: {recommended}")
            else:
                recalled_feedback.extend(review.get("feedback", []))

    def _build_result(
        self,
        goal: str,
        task_graph: dict[str, Any],
        draft: dict[str, Any],
        review: dict[str, Any],
    ) -> dict[str, Any]:
        """Build the public orchestration result payload."""
        return {
            "goal": goal,
            "tenant": self.tenant_context.to_dict(),
            "task_graph": task_graph,
            "draft": draft,
            "review": review,
            "event_log": self.event_bus.snapshot(),
            "persistence_backend": self.persistence_backend,
            "structured_run_id": self.structured_logger.run_id,
            "trace": self.trace_recorder.snapshot(),
        }

    def _complete_run(self, result: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
        """Finalize event logging and persist the run summary."""
        self.event_bus.log(
            "SwarmOrchestrator",
            "completed_run",
            {
                "approved": review["approved"],
                "backend": self.persistence_backend,
                "tenant_id": self.tenant_context.tenant.tenant_id,
            },
        )

        result["event_log"] = self.event_bus.snapshot()

        trace_payload = {
            **result["trace"],
            "tenant": self.tenant_context.to_dict(),
        }

        self.trace_store.persist(trace_payload)
        result["trace"] = trace_payload

        run_record = self.history_backend.append_run(result)
        result["run_record"] = run_record

        self.structured_logger.info(
            "orchestration_completed",
            backend=self.persistence_backend,
            approved=review["approved"],
            event_count=len(result["event_log"]),
            attempts=result.get("attempts", 1),
            trace_id=self.trace_recorder.trace_id,
            tenant_id=self.tenant_context.tenant.tenant_id,
        )

        return result
