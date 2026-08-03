"""Focused tests for robot executor evidence, verifier, and memory lessons."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agents.robot_executor import RobotExecutorAgent
from agents.robot_verifier import RobotStateVerifierAgent
from collector import MemoryCollector, NoopFeedbackPrompter
from lerobot_agents.capabilities.motion import MotionCapability
from memory.bundle import MemoryBundle
from memory.bundle_store import BundleStore
from memory.cleanup import clean_bundles
from memory.retrieval import MemoryRetrievalRouter
from orchestration.swarm import RunContext


@dataclass
class FakeMessage:
    content: str = ""
    type: str = "ai"
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    name: str | None = None
    tool_call_id: str | None = None


class FakeTaskGraph:
    nodes: list[Any] = []


class FakeSystem:
    def stream(self, goal: str):
        del goal
        yield {
            "gripper_agent": {
                "messages": [
                    FakeMessage(
                        type="ai",
                        tool_calls=[{"name": "close_gripper", "args": {}, "id": "c1"}],
                    )
                ]
            }
        }
        yield {
            "gripper_agent": {
                "messages": [
                    FakeMessage(
                        type="tool",
                        name="close_gripper",
                        tool_call_id="c1",
                        content="Gripper closed (0).",
                    )
                ]
            }
        }


def test_executor_adds_structured_evidence() -> None:
    draft = RobotExecutorAgent(FakeSystem()).build("close gripper", FakeTaskGraph())

    assert draft["intent"]["action"] == "close"
    assert draft["intent"]["target"] == "gripper"
    assert "close_gripper" in draft["expected_tools"]
    assert draft["actual_tools"] == ["close_gripper"]
    assert draft["tool_classes"]["close_gripper"] == "action"
    assert draft["observations"]["gripper"] == 0.0


def test_verifier_rejects_observation_only_for_close_gripper() -> None:
    review = RobotStateVerifierAgent().review(
        {
            "goal": "close gripper",
            "tool_calls": [{"name": "get_joint_positions", "args": {}}],
            "tool_results": [
                {
                    "name": "get_joint_positions",
                    "content": "Current joints: joint1=0.00, gripper=100.00.",
                }
            ],
            "tool_errors": [],
        }
    )

    assert review["approved"] is False
    assert review["failure_type"] in {"missing_required_tool", "observation_only"}
    assert "close_gripper" in review["required_tools"]


def test_verifier_approves_logical_close_gripper() -> None:
    review = RobotStateVerifierAgent().review(
        {
            "goal": "close gripper",
            "tool_calls": [{"name": "close_gripper", "args": {}}],
            "tool_results": [{"name": "close_gripper", "content": "Gripper closed (0)."}],
            "tool_errors": [],
        }
    )

    assert review["approved"] is True
    assert review["observations"]["gripper"] == 0.0
    assert "close_gripper" in review["actual_tools"]


def test_motion_retry_instruction_verifies_motion_not_gripper() -> None:
    review = RobotStateVerifierAgent().review(
        {
            "goal": "move 20 cm up and face the gripper downwards",
            "tool_calls": [{"name": "close_gripper", "args": {}}],
            "tool_results": [{"name": "close_gripper", "content": "Gripper closed (0)."}],
            "tool_errors": [],
        }
    )

    assert review["approved"] is False
    assert "move_translate" in review["recommended_next_instruction"]
    assert "get_end_effector_pose" in review["recommended_next_instruction"]
    assert "gripper value" not in review["recommended_next_instruction"]


def test_verifier_approves_motion_when_only_planning_tool_failed() -> None:
    review = RobotStateVerifierAgent().review(
        {
            "goal": "move 10cm upwards",
            "tool_calls": [
                {"name": "move_translate", "args": {"dz": 0.1}},
                {"name": "solve_ik", "args": {}},
            ],
            "tool_results": [
                {
                    "name": "move_translate",
                    "content": "Translated by (dx=0.000, dy=0.000, dz=0.100); TCP now x=0.526, y=-0.014, z=0.342.",
                },
                {
                    "name": "solve_ik",
                    "content": "ERROR: NotImplementedError: solve_ik is not available on the RoboViewer backend.",
                },
            ],
            "tool_errors": [
                "[solve_ik] ERROR: NotImplementedError: solve_ik is not available on the RoboViewer backend."
            ],
        }
    )

    assert review["approved"] is True
    assert review["failure_type"] is None
    assert any("non-fatal planning tool" in item for item in review["feedback"])


def test_motion_capability_omits_unsupported_solve_ik_tool() -> None:
    class RoboViewerLikeService:
        supports_solve_ik = False
        arm_joint_names = ("joint1", "joint2")

    names = [skill.name for skill in MotionCapability(RoboViewerLikeService()).skills()]

    assert "move_translate" in names
    assert "solve_ik" not in names


def test_collector_stores_reusable_lesson_and_retrieval_surfaces_it(tmp_path) -> None:
    store = BundleStore(tmp_path / "bundles")
    collector = MemoryCollector(store, NoopFeedbackPrompter())
    run_context = RunContext(goal="close gripper", robot_config_digest={"backend": "roboviewer"})
    result = {
        "goal": "close gripper",
        "task_graph": {"nodes": []},
        "draft": {
            "goal": "close gripper",
            "intent": {"action": "close", "target": "gripper"},
            "expected_tools": ["close_gripper", "set_gripper_opening"],
            "actual_tools": ["get_joint_positions"],
            "observations": {"gripper": 100.0},
            "instruction": "close gripper",
            "tool_calls": [{"name": "get_joint_positions", "args": {}}],
            "tool_results": [{"name": "get_joint_positions", "content": "gripper=100.00"}],
            "tool_errors": [],
            "transcript": [],
        },
        "review": {
            "approved": False,
            "score": 2,
            "feedback": ["Goal requested close_gripper, but only get_joint_positions ran."],
            "failure_type": "missing_required_tool",
            "required_tools": ["close_gripper", "set_gripper_opening"],
            "actual_tools": ["get_joint_positions"],
            "observations": {"gripper": 100.0},
            "lesson": "For close gripper goals, call close_gripper.",
            "recommended_next_instruction": "Call close_gripper, then verify gripper <= 10.",
        },
        "event_log": [],
        "attempts": 1,
        "structured_run_id": "run-1",
        "run_record": {"run_id": "rr-1"},
    }

    bundle = collector.collect(run_context, result)
    assert bundle.lesson["failure_type"] == "missing_required_tool"
    assert bundle.lesson["required_tools"] == ["close_gripper", "set_gripper_opening"]

    recalled = MemoryRetrievalRouter(bundle_store=store, graph_store=None).retrieve("close gripper")
    lines = recalled.to_instruction_lines()

    assert any("close_gripper" in line for line in lines)
    assert any(line.startswith("Avoid:") or line.startswith("Do:") for line in lines)


def test_instruction_memory_skips_conflicting_action_lessons(tmp_path) -> None:
    store = BundleStore(tmp_path / "bundles")
    store.write(
        MemoryBundle(
            context={"goal": "open gripper"},
            response={"tool_calls": [{"name": "open_gripper", "args": {}}]},
            results={
                "verdict": {
                    "approved": True,
                    "score": 10,
                    "feedback": ["For open gripper goals, use open_gripper."],
                    "actual_tools": ["open_gripper"],
                }
            },
            lesson={
                "intent": {"action": "open", "target": "gripper"},
                "outcome": "logical-only",
                "actual_tools": ["open_gripper"],
                "lesson": "For open gripper goals, use open_gripper.",
            },
            description="open gripper: succeeded.",
            tags=["open", "gripper", "open_gripper", "success"],
        )
    )

    lines = MemoryRetrievalRouter(bundle_store=store, graph_store=None).retrieve(
        "move 20 cm up"
    ).to_instruction_lines()

    assert not any("open_gripper" in line for line in lines)


def test_instruction_memory_skips_open_gripper_backend_fact_for_move(tmp_path) -> None:
    store = BundleStore(tmp_path / "bundles")
    store.write(
        MemoryBundle(
            context={"goal": "open gripper"},
            response={"tool_calls": [{"name": "open_gripper", "args": {}}]},
            results={
                "verdict": {
                    "approved": True,
                    "score": 10,
                    "feedback": [
                        "For open gripper goals, use open_gripper and verify the gripper state afterwards."
                    ],
                    "actual_tools": ["open_gripper"],
                    "observations": {"gripper": 100.0, "gripper_mode": "logical"},
                }
            },
            lesson={
                "intent": {"action": "open", "target": "gripper"},
                "outcome": "logical-only",
                "actual_tools": ["open_gripper"],
                "observations": {"gripper": 100.0, "gripper_mode": "logical"},
                "lesson": "For open gripper goals, use open_gripper and verify the gripper state afterwards.",
            },
            description="open gripper: succeeded.",
            tags=["open", "gripper", "open_gripper", "success"],
        )
    )

    lines = MemoryRetrievalRouter(bundle_store=store, graph_store=None).retrieve(
        "move 10cm upwards"
    ).to_instruction_lines()

    assert not any("open_gripper" in line for line in lines)


def test_cleanup_flags_false_success_bundle(tmp_path) -> None:
    store = BundleStore(tmp_path / "bundles")
    bundle = MemoryBundle(
        context={"goal": "close gripper"},
        response={"tool_calls": [{"name": "get_joint_positions", "args": {}}]},
        results={
            "verdict": {
                "approved": True,
                "score": 10,
                "feedback": ["Completed 1 robot action(s) with no errors."],
                "required_tools": ["close_gripper"],
                "actual_tools": ["get_joint_positions"],
            }
        },
        lesson={
            "required_tools": ["close_gripper"],
            "actual_tools": ["get_joint_positions"],
        },
        description="close gripper: succeeded.",
        tags=["close", "gripper", "success"],
    )
    store.write(bundle)

    flagged = clean_bundles(tmp_path / "bundles", apply=False)

    assert flagged
    assert flagged[0]["reason"] == "false_success_missing_required_tool"
