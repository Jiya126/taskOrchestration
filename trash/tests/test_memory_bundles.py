"""Offline tests for the memory collector pipeline (bundles, store, collector)."""

from __future__ import annotations

import pytest

from collector import MemoryCollector, NoopFeedbackPrompter
from memory.bundle import MemoryBundle
from memory.bundle_store import BundleStore
from orchestration.swarm import RunContext


def _bundle(**overrides) -> MemoryBundle:
    fields = {
        "context": {"goal": "pick up the red cube"},
        "response": {"tool_calls": [{"name": "set_gripper", "args": {"opening": 10}}]},
        "results": {"verdict": {"approved": True, "score": 8, "feedback": ["ok"]}},
        "description": "pick up the red cube: succeeded.",
        "tags": ["pick", "cube", "set_gripper", "success"],
        "tenant_id": "t1",
    }
    fields.update(overrides)
    return MemoryBundle(**fields)


def test_bundle_round_trips() -> None:
    bundle = _bundle(human_feedback={"rating": "good", "note": "", "correction": {}})
    assert MemoryBundle.from_dict(bundle.to_dict()) == bundle


def test_bundle_store_write_search_read_delete(tmp_path) -> None:
    store = BundleStore(tmp_path / "bundles")
    bundle = _bundle()
    path = store.write(bundle)

    assert path.exists()
    rows = list(store.iter_index())
    assert len(rows) == 1 and rows[0]["bundle_id"] == bundle.bundle_id
    assert rows[0]["approved"] is True

    assert store.search(tags=["cube"])[0]["bundle_id"] == bundle.bundle_id
    assert store.search(keywords="red cube")[0]["bundle_id"] == bundle.bundle_id
    assert store.read(bundle.bundle_id) == bundle

    # Rewrite same id -> upsert, not duplicate.
    store.write(bundle)
    assert len(list(store.iter_index())) == 1

    store.delete(bundle.bundle_id)
    assert not path.exists()
    assert list(store.iter_index()) == []


def test_bundle_store_recall_feedback_backend(tmp_path) -> None:
    store = BundleStore(tmp_path / "bundles")
    store.write(
        _bundle(
            results={"verdict": {"approved": False, "score": 2, "feedback": ["Gripper slipped."]}},
            human_feedback={"rating": "needs_fix", "note": "increase force"},
            description="pick up the red cube: failed, human: needs_fix.",
        )
    )
    recalled = store.recall_feedback("pick the red cube again")
    assert "Gripper slipped." in recalled
    assert any("increase force" in item for item in recalled)


def test_collector_assembles_bundle_from_run(tmp_path) -> None:
    store = BundleStore(tmp_path / "bundles")
    collector = MemoryCollector(bundle_store=store, feedback_prompter=NoopFeedbackPrompter())

    run_context = RunContext(
        goal="open the gripper",
        normalized_brief="brief",
        injected_memory_ids=["a12"],
        robot_config_digest={"dry_run": True},
        telemetry=[{"skill": "move_to_joints", "delta": {"gripper": 0.0}}],
        trace_id="trace-1",
        structured_run_id="run-1",
        tenant_id="t1",
        attempts=2,
    )
    result = {
        "goal": "open the gripper",
        "task_graph": {"nodes": []},
        "draft": {
            "goal": "open the gripper",
            "instruction": "open the gripper\n\nApply these prior lessons: x",
            "tool_calls": [{"name": "open_gripper", "args": {}}],
            "tool_results": [{"name": "open_gripper", "content": "ok"}],
            "tool_errors": [],
            "transcript": [{"node": "gripper_agent", "content": "opening"}],
        },
        "review": {"approved": True, "score": 10, "feedback": ["Execution succeeded"]},
        "event_log": [{"actor": "x"}] * 3,
        "attempts": 2,
        "structured_run_id": "run-1",
        "run_record": {"run_id": "rr-1"},
    }

    bundle = collector.collect(run_context, result)

    assert bundle.human_feedback is None
    assert bundle.context["injected_memory_ids"] == ["a12"]
    assert bundle.context["robot_config_digest"] == {"dry_run": True}
    assert bundle.response["instruction_sent"].startswith("open the gripper")
    assert bundle.response["attempts"] == 2
    assert bundle.results["verdict"]["approved"] is True
    assert bundle.results["telemetry"][0]["skill"] == "move_to_joints"
    assert bundle.provenance == {
        "trace_id": "trace-1",
        "structured_run_id": "run-1",
        "run_record_id": "rr-1",
        "event_count": 3,
        "source": "auto",
    }
    assert "gripper" in bundle.description
    assert "open_gripper" in bundle.tags and "success" in bundle.tags
    assert store.read(bundle.bundle_id) == bundle


def test_forced_clamp_yields_nonzero_telemetry_delta() -> None:
    lerobot_sdk = pytest.importorskip("lerobot_sdk")
    from lerobot_agents.config import RobotConfig
    from lerobot_agents.robot_service import RobotService

    joint = lerobot_sdk.ARM_JOINTS[0]
    service = RobotService(RobotConfig(dry_run=True, joint_limit_deg=90.0))
    service.connect()
    service.move_to_joints({joint: 120.0})  # clamped to 90 -> delta -30

    telemetry = service.drain_telemetry()
    assert len(telemetry) == 1
    assert telemetry[0]["skill"] == "move_to_joints"
    assert telemetry[0]["commanded"][joint] == 120.0
    assert telemetry[0]["achieved"][joint] == 90.0
    assert telemetry[0]["delta"][joint] == -30.0
    assert service.drain_telemetry() == []  # drain clears
