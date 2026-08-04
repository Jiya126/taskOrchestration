"""Tests for robot eval JSONL storage and metrics."""

from __future__ import annotations

from evals.metrics import append_record, compute_metrics, load_records


def test_eval_records_round_trip_jsonl(tmp_path) -> None:
    path = tmp_path / "runs.jsonl"
    append_record(path, {"goal": "move up", "attempts": 1})
    append_record(path, {"goal": "close gripper", "attempts": 2})

    records = load_records(path)

    assert [row["goal"] for row in records] == ["move up", "close gripper"]


def test_eval_metrics_compute_core_rates() -> None:
    records = [
        {
            "goal": "move 10cm upwards",
            "expected_tools": ["move_translate"],
            "forbidden_tools": ["solve_ik"],
            "actual_tools": ["move_translate"],
            "memory_labels": [
                {"text": "Do: use move_translate", "label": "relevant"},
                {"text": "Avoid: open_gripper error", "label": "irrelevant"},
            ],
            "attempts": 1,
            "approved": True,
            "first_attempt_approved": True,
            "memory_present": True,
            "true_success_label": "yes",
            "final_response_accuracy": "accurate",
        },
        {
            "goal": "move 10cm upwards",
            "expected_tools": ["move_translate"],
            "forbidden_tools": ["open_gripper"],
            "actual_tools": ["open_gripper"],
            "memory_labels": [{"text": "open_gripper", "label": "harmful"}],
            "attempts": 2,
            "approved": False,
            "first_attempt_approved": False,
            "memory_present": True,
            "true_success_label": "no",
            "final_response_accuracy": "wrong",
        },
    ]

    metrics = compute_metrics(records)

    assert metrics["total_tasks"] == 2
    assert metrics["memory_precision_at_k"] == 0.3333
    assert metrics["memory_noise_rate"] == 0.6667
    assert metrics["irrelevant_memory_count"] == 1
    assert metrics["task_success_rate"] == 0.5
    assert metrics["tool_precision_rate"] == 0.5
    assert metrics["forbidden_tool_rate"] == 0.5
    assert metrics["approval_precision_rate"] == 1.0
    assert metrics["approval_recall_rate"] == 1.0
    assert metrics["average_attempts"] == 1.5
    assert metrics["final_response_accuracy"] == 0.5
