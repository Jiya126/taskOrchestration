"""Tests for hybrid memory retrieval and robot graph recall."""

from __future__ import annotations

from memory.bundle import MemoryBundle
from memory.bundle_store import BundleStore
from memory.memory_store import MemoryStore
from memory.retrieval import MemoryQuery, MemoryRetrievalRouter
from memory.vector_store import DisabledVectorStore


def test_memory_query_extracts_robot_goal_facets() -> None:
    query = MemoryQuery.from_goal("Move the robot up 10cm from current pose")

    assert query.action == "move"
    assert query.direction == "up"
    assert query.distance == "10cm"
    assert "robot" in query.keywords
    assert "up" in query.terms


def test_legacy_retrieval_ranks_actionable_feedback_and_skips_generic_success(tmp_path) -> None:
    store = MemoryStore(tmp_path / "memory.json")
    store.append(
        {
            "goal": "open the gripper",
            "reviewer_feedback": ["Execution succeeded: 1 robot action(s) ran with no errors."],
            "approved": True,
            "score": 10,
            "draft_artifact_type": "robot_execution",
        }
    )
    store.append(
        {
            "goal": "open gripper robot hand",
            "reviewer_feedback": [
                "For gripper-only requests, call open_gripper directly and avoid unrelated arm motion skills."
            ],
            "approved": True,
            "score": 10,
            "draft_artifact_type": "robot_execution",
        }
    )

    recalled = MemoryRetrievalRouter(legacy_store=store, graph_store=None).recall_feedback("open the gripper")

    assert recalled == [
        "For gripper-only requests, call open_gripper directly and avoid unrelated arm motion skills."
    ]


def test_graph_retrieval_adds_robot_procedure_context() -> None:
    recalled = MemoryRetrievalRouter(legacy_store=None).recall_feedback("move robot up 10cm")

    assert any("z-axis" in item for item in recalled)
    assert any("current end-effector pose" in item for item in recalled)


def test_graph_retrieval_filters_backend_specific_ik_guidance() -> None:
    roboviewer_lines = MemoryRetrievalRouter(
        legacy_store=None,
        backend="roboviewer",
    ).retrieve("solve ik for cartesian pose").to_instruction_lines()
    lerobot_lines = MemoryRetrievalRouter(
        legacy_store=None,
        backend="lerobot",
    ).retrieve("solve ik for cartesian pose").to_instruction_lines()

    assert any("RoboViewer does not expose solve_ik" in line for line in roboviewer_lines)
    assert not any("solve_ik can be used to check reachability" in line for line in roboviewer_lines)
    assert any("solve_ik can be used to check reachability" in line for line in lerobot_lines)
    assert not any("RoboViewer does not expose solve_ik" in line for line in lerobot_lines)


def test_graph_retrieval_uses_current_cartesian_skill_names() -> None:
    lines = MemoryRetrievalRouter(
        legacy_store=None,
        backend="roboviewer",
    ).retrieve("cartesian move up").to_instruction_lines()

    assert any("move_translate" in line for line in lines)
    assert any("move_to_pose" in line for line in lines)
    assert not any("move_cartesian" in line for line in lines)


def test_graph_retrieval_surfaces_roboviewer_frame_defaults() -> None:
    lines = MemoryRetrievalRouter(
        legacy_store=None,
        backend="roboviewer",
    ).retrieve("move 10 cm up in RoboViewer").to_instruction_lines()

    assert any("10 cm = 0.10 m" in line for line in lines)
    assert any("dz > 0" in line for line in lines)
    assert any("should not manually negate y" in line for line in lines)


def test_bundle_failure_retrieval_surfaces_errors_and_human_notes(tmp_path) -> None:
    bundle_store = BundleStore(tmp_path / "bundles")
    bundle_store.write(
        MemoryBundle(
            context={"goal": "move the robot 10cm up from current pose"},
            response={"tool_calls": [{"name": "get_joint_positions", "args": {}}]},
            results={
                "tool_errors": [
                    "ERROR: ConnectionError: Failed to sync read 'Present_Position'; no status packet."
                ],
                "verdict": {
                    "approved": False,
                    "score": 0,
                    "feedback": ["Stop motion retries and recover the robot connection first."],
                },
            },
            human_feedback={"rating": "needs_fix", "note": "check power and USB cable"},
            description="move robot up failed with Present_Position sync read error.",
            tags=["robot", "move", "failure", "present_position", "connection"],
        )
    )

    recalled = MemoryRetrievalRouter(bundle_store=bundle_store, graph_store=None).recall_feedback(
        "Present_Position status packet connection failure"
    )

    assert any("recover the robot connection" in item for item in recalled)
    assert any("check power and USB cable" in item for item in recalled)


def test_disabled_vector_store_is_safe_noop() -> None:
    query = MemoryQuery.from_goal("raise the arm")

    assert DisabledVectorStore().search(query) == []
