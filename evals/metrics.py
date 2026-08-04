"""JSONL-backed eval records and cumulative metrics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FINAL_RESPONSE_SCORES = {
    "accurate": 1.0,
    "semi-accurate": 0.5,
    "misleading": 0.25,
    "wrong": 0.0,
}
TRUE_SUCCESS_SCORES = {
    "yes": 1.0,
    "partial": 0.5,
    "no": 0.0,
}
MEMORY_RELEVANCE_LABELS = {"relevant", "irrelevant", "harmful"}


def append_record(path: str | Path, record: dict[str, Any]) -> None:
    """Append one eval record to a JSONL file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True, default=str) + "\n")


def load_records(path: str | Path) -> list[dict[str, Any]]:
    """Load eval records from JSONL, skipping blank lines."""
    target = Path(path)
    if not target.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def compute_metrics(records: list[dict[str, Any]], *, k: int = 5) -> dict[str, Any]:
    """Compute cumulative eval metrics from saved records."""
    total = len(records)
    approved = [row for row in records if bool(row.get("approved", False))]
    true_successes = [row for row in records if _true_success_score(row) >= 1.0]
    true_success_approved = [
        row for row in records if bool(row.get("approved", False)) and _true_success_score(row) >= 1.0
    ]
    retried = [row for row in records if int(row.get("attempts", 1) or 1) > 1]
    failed_first_with_memory = [
        row
        for row in records
        if row.get("memory_present")
        and row.get("first_attempt_approved") is False
    ]
    success_after_memory_retry = [
        row for row in failed_first_with_memory if _true_success_score(row) >= 1.0
    ]

    memory_labels = _memory_labels(records, k=k)
    relevant_memories = [label for label in memory_labels if label == "relevant"]
    noisy_memories = [label for label in memory_labels if label in {"irrelevant", "harmful"}]

    expected_hits = 0
    total_tool_calls = 0
    forbidden_hits = 0
    for row in records:
        actual = [str(item) for item in row.get("actual_tools", [])]
        expected = set(str(item) for item in row.get("expected_tools", []))
        forbidden = set(str(item) for item in row.get("forbidden_tools", []))
        total_tool_calls += len(actual)
        expected_hits += sum(1 for name in actual if name in expected)
        forbidden_hits += sum(1 for name in actual if name in forbidden)

    response_scores = [_final_response_score(row) for row in records]

    return {
        "total_tasks": total,
        "memory_precision_at_k": _safe_div(len(relevant_memories), len(memory_labels)),
        "memory_noise_rate": _safe_div(len(noisy_memories), len(memory_labels)),
        "irrelevant_memory_count": sum(1 for label in memory_labels if label == "irrelevant"),
        "retry_improvement": _safe_div(
            len(success_after_memory_retry),
            len(failed_first_with_memory),
        ),
        "retry_success_rate": _safe_div(
            len([row for row in retried if _true_success_score(row) >= 1.0]),
            len(retried),
        ),
        "task_success_rate": _safe_div(len(true_successes), total),
        "tool_precision_rate": _safe_div(expected_hits, total_tool_calls),
        "forbidden_tool_rate": _safe_div(forbidden_hits, total_tool_calls),
        "approval_precision_rate": _safe_div(len(true_success_approved), len(approved)),
        "approval_recall_rate": _safe_div(len(true_success_approved), len(true_successes)),
        "average_attempts": _safe_div(
            sum(int(row.get("attempts", 1) or 1) for row in records),
            total,
        ),
        "final_response_accuracy": _safe_div(sum(response_scores), len(response_scores)),
        "final_response_label_counts": _label_counts(
            str(row.get("final_response_accuracy", "")) for row in records
        ),
    }


def _memory_labels(records: list[dict[str, Any]], *, k: int) -> list[str]:
    labels: list[str] = []
    for row in records:
        for item in (row.get("memory_labels", []) or [])[:k]:
            label = str(item.get("label", "")).strip().lower()
            if label in MEMORY_RELEVANCE_LABELS:
                labels.append(label)
    return labels


def _true_success_score(row: dict[str, Any]) -> float:
    label = str(row.get("true_success_label", "")).strip().lower()
    return TRUE_SUCCESS_SCORES.get(label, 0.0)


def _final_response_score(row: dict[str, Any]) -> float:
    label = str(row.get("final_response_accuracy", "")).strip().lower()
    return FINAL_RESPONSE_SCORES.get(label, 0.0)


def _label_counts(labels) -> dict[str, int]:
    counts: dict[str, int] = {}
    for label in labels:
        if not label:
            continue
        counts[label] = counts.get(label, 0) + 1
    return counts


def _safe_div(numerator: float, denominator: float) -> float | None:
    if denominator == 0:
        return None
    return round(float(numerator) / float(denominator), 4)
