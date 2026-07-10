"""Pluggable human feedback capture at the end of a run.

Human feedback is the only human-authored field in a memory bundle. Everything
else is captured automatically, so a prompter returning ``None`` (noop, timeout,
skip) never blocks the bundle from being written.
"""

from __future__ import annotations

import select
import sys
from datetime import datetime, timezone
from typing import Any

RATINGS = ("good", "needs_fix", "bad")


class NoopFeedbackPrompter:
    """For automated/CI runs: records ``human_feedback=None``."""

    def request(self, run_context: Any) -> dict[str, Any] | None:
        return None


class CLIFeedbackPrompter:
    """Interactive end-of-run prompt: rating, note, structured correction.

    Timeout on the first prompt skips feedback entirely (returns ``None``);
    the bundle is still written.
    """

    # ponytail: select()-based stdin timeout is POSIX-only, which matches this
    # Linux target. Upgrade path is a thread-based reader for Windows.
    def __init__(self, timeout: float = 30.0, author: str = "operator") -> None:
        self.timeout = timeout
        self.author = author

    def request(self, run_context: Any) -> dict[str, Any] | None:
        rating = self._read(
            f"Rate this run [{'/'.join(RATINGS)}] (Enter to skip): ",
            timeout=self.timeout,
        )
        if rating is None:
            print("\n(feedback skipped: timeout)")
            return None
        rating = rating.strip().lower()
        if rating not in RATINGS:
            return None

        note = (self._read("Note (optional): ") or "").strip()
        raw_correction = (
            self._read("Correction key=value pairs (e.g. gripper_force_pct=+8), optional: ") or ""
        ).strip()

        return {
            "rating": rating,
            "note": note,
            "correction": self._parse_correction(raw_correction),
            "author": self.author,
            "ts": datetime.now(timezone.utc).isoformat(),
        }

    def _read(self, prompt: str, timeout: float | None = None) -> str | None:
        """Read one line from stdin; ``None`` on timeout or EOF."""
        print(prompt, end="", flush=True)
        if timeout is not None:
            ready, _, _ = select.select([sys.stdin], [], [], timeout)
            if not ready:
                return None
        line = sys.stdin.readline()
        if not line:  # EOF
            return None
        return line.rstrip("\n")

    @staticmethod
    def _parse_correction(raw: str) -> dict[str, str]:
        """Parse ``key=value`` tokens into a dict; malformed tokens are dropped."""
        correction: dict[str, str] = {}
        for token in raw.split():
            key, sep, value = token.partition("=")
            if sep and key:
                correction[key] = value
        return correction
