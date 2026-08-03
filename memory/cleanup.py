"""Inspect and optionally clean noisy robot memory records.

Default mode is read-only. Pass ``--apply`` to remove flagged bundle records and
rewrite the legacy JSON memory file without flagged entries.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from memory.bundle_store import BundleStore


def find_noisy_bundles(root: str | Path = "memory/bundles") -> list[dict[str, Any]]:
    """Return bundle index rows that should not guide future robot behavior."""
    store = BundleStore(root)
    flagged: list[dict[str, Any]] = []
    seen_reasons: set[str] = set()
    for row in store.iter_index():
        bundle = store.read(str(row["bundle_id"]))
        reason = _bundle_noise_reason(bundle)
        if not reason:
            continue
        dedupe_key = f"{reason}:{bundle.description}"
        duplicate = dedupe_key in seen_reasons
        seen_reasons.add(dedupe_key)
        flagged.append(
            {
                "bundle_id": bundle.bundle_id,
                "description": bundle.description,
                "reason": "duplicate_" + reason if duplicate else reason,
            }
        )
    return flagged


def clean_bundles(root: str | Path = "memory/bundles", *, apply: bool = False) -> list[dict[str, Any]]:
    """Report noisy bundles, deleting them only when ``apply`` is true."""
    flagged = find_noisy_bundles(root)
    if apply:
        store = BundleStore(root)
        for item in flagged:
            store.delete(str(item["bundle_id"]))
    return flagged


def clean_legacy_memory(
    path: str | Path = "memory/shared_state.json",
    *,
    apply: bool = False,
) -> list[dict[str, Any]]:
    """Report noisy legacy memory entries, rewriting only when ``apply`` is true."""
    memory_path = Path(path)
    if not memory_path.exists():
        return []
    entries = json.loads(memory_path.read_text(encoding="utf-8").strip() or "[]")
    kept: list[dict[str, Any]] = []
    flagged: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        reason = _legacy_noise_reason(entry)
        if reason:
            flagged.append({"index": index, "goal": entry.get("goal", ""), "reason": reason})
        else:
            kept.append(entry)
    if apply and flagged:
        memory_path.write_text(json.dumps(kept, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return flagged


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect or clean noisy robot memories.")
    parser.add_argument("--bundles", default="memory/bundles", help="Bundle store root")
    parser.add_argument("--legacy", default="memory/shared_state.json", help="Legacy memory JSON")
    parser.add_argument("--apply", action="store_true", help="Delete/rewrite flagged records")
    args = parser.parse_args()

    bundle_flags = clean_bundles(args.bundles, apply=args.apply)
    legacy_flags = clean_legacy_memory(args.legacy, apply=args.apply)

    print(f"Flagged bundles: {len(bundle_flags)}")
    for item in bundle_flags:
        print(f"  - {item['bundle_id']}: {item['reason']} :: {item['description']}")
    print(f"Flagged legacy entries: {len(legacy_flags)}")
    for item in legacy_flags:
        print(f"  - #{item['index']}: {item['reason']} :: {item['goal']}")
    if not args.apply:
        print("Dry run only. Re-run with --apply to remove flagged records.")


def _bundle_noise_reason(bundle: Any) -> str:
    verdict = bundle.results.get("verdict", {}) if isinstance(bundle.results, dict) else {}
    feedback = [str(item) for item in verdict.get("feedback", []) or []]
    required = set(verdict.get("required_tools", []) or bundle.lesson.get("required_tools", []) or [])
    actual = set(verdict.get("actual_tools", []) or bundle.lesson.get("actual_tools", []) or [])
    if verdict.get("approved") and required and not (required & actual):
        return "false_success_missing_required_tool"
    if feedback and all(_is_generic_success(item) for item in feedback):
        return "generic_success_only"
    if bundle.lesson.get("failure_type") == "missing_required_tool" and verdict.get("approved"):
        return "contradictory_missing_tool_success"
    return ""


def _legacy_noise_reason(entry: dict[str, Any]) -> str:
    feedback = [str(item) for item in entry.get("reviewer_feedback", []) or []]
    required = set(entry.get("required_tools", []) or [])
    actual = set(entry.get("actual_tools", []) or [])
    if entry.get("approved") and required and not (required & actual):
        return "false_success_missing_required_tool"
    if feedback and all(_is_generic_success(item) for item in feedback):
        return "generic_success_only"
    return ""


def _is_generic_success(text: str) -> bool:
    lowered = text.lower().strip()
    return lowered.startswith("execution succeeded") or lowered.startswith("completed ")


if __name__ == "__main__":
    main()
