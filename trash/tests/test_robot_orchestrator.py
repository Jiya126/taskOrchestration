"""Offline tests for the robot swarm orchestrator.

A ``FakeRobotSystem`` mimics the ``lerobot_agents`` supervisor's ``stream(goal)``
interface, so these tests run with no LLM and no hardware.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from orchestration.robot_swarm import RobotSwarmOrchestrator


@dataclass
class FakeMessage:
    """Minimal stand-in for a LangChain message.

    ``type`` mirrors LangChain's discriminator (``ai`` / ``tool`` / ``human``).
    An ``ai`` message may carry ``tool_calls``; a ``tool`` message carries the
    skill's return string in ``content`` plus the ``name`` of the skill.
    """

    content: str = ""
    type: str = "ai"
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    name: str | None = None
    tool_call_id: str | None = None


@dataclass
class FakeRobotSystem:
    """Yields canned LangGraph-style chunks for a goal.

    Attributes:
        fail: When True, the tool result carries an ``ERROR:`` string so the
            verifier rejects the run (and the swarm retries).
    """

    fail: bool = False
    service: Any = None
    calls: list[str] = field(default_factory=list)

    def stream(self, goal: str):
        self.calls.append(goal)
        # 1) the supervisor hands off to a specialist (routing, not an action)
        yield {
            "supervisor": {
                "messages": [
                    FakeMessage(
                        type="ai",
                        tool_calls=[{"name": "transfer_to_gripper_agent", "args": {}, "id": "h1"}],
                    )
                ]
            }
        }
        # 2) the specialist requests a real skill
        yield {
            "gripper_agent": {
                "messages": [
                    FakeMessage(
                        type="ai",
                        tool_calls=[{"name": "open_gripper", "args": {}, "id": "c1"}],
                    )
                ]
            }
        }
        # 3) the skill returns (success or error) as a ToolMessage
        content = (
            "ERROR: ValueError: Unknown joint name(s): ['wrist_twist']"
            if self.fail
            else "Gripper opened (100)."
        )
        yield {
            "gripper_agent": {
                "messages": [
                    FakeMessage(
                        type="tool",
                        name="open_gripper",
                        tool_call_id="c1",
                        content=content,
                    )
                ]
            }
        }
        # 4) supervisor summary
        yield {
            "supervisor": {
                "messages": [FakeMessage(type="ai", content="Done." if not self.fail else "Failed.")]
            }
        }


GOAL = "Open the gripper and report the state."


def test_robot_orchestrator_runs_full_loop(tmp_path) -> None:
    system = FakeRobotSystem(fail=False)
    orchestrator = RobotSwarmOrchestrator(
        memory_path=tmp_path / "memory.json",
        history_path=tmp_path / "run_history.json",
        robot_system=system,
    )
    result = orchestrator.run(GOAL)

    actors = [event["actor"] for event in result["event_log"]]

    assert result["goal"] == GOAL
    assert result["task_graph"]["nodes"]
    assert result["draft"]["artifact_type"] == "robot_execution"
    assert result["draft"]["tool_calls"], "executor should capture skill calls"
    assert result["draft"]["tool_calls"][0]["name"] == "open_gripper"
    assert result["review"]["approved"] is True
    assert result["attempts"] == 1
    assert "CommanderAgent" in actors
    assert "PlannerAgent" in actors  # event labels are emitted by the base swarm
    assert "BuilderAgent" in actors
    assert "ReviewerAgent" in actors
    assert "MemoryAgent" in actors


def test_robot_failure_triggers_retry_and_is_remembered(tmp_path) -> None:
    system = FakeRobotSystem(fail=True)
    memory_path = tmp_path / "memory.json"
    orchestrator = RobotSwarmOrchestrator(
        memory_path=memory_path,
        history_path=tmp_path / "run_history.json",
        robot_system=system,
    )
    result = orchestrator.run(GOAL)

    assert result["review"]["approved"] is False
    assert result["attempts"] == 2, "verifier rejection should drive a retry"
    assert len(system.calls) == 2, "executor should re-invoke the robot system"
    assert any("ERROR" in item for item in result["draft"]["tool_errors"])

    # Feedback persisted for future runs.
    stored = orchestrator.memory_backend.read_all()
    assert stored, "failed run should still store reviewer feedback"
    assert stored[-1]["goal"] == GOAL
    assert stored[-1]["reviewer_feedback"]


def test_recalled_feedback_is_injected_into_execution(tmp_path) -> None:
    system = FakeRobotSystem(fail=True)
    orchestrator = RobotSwarmOrchestrator(
        memory_path=tmp_path / "memory.json",
        history_path=tmp_path / "run_history.json",
        robot_system=system,
    )
    orchestrator.run(GOAL)

    # On retry the instruction is augmented with the verifier's feedback.
    assert "Apply these prior lessons" in system.calls[-1]
