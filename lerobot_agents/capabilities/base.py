"""Framework-agnostic skill abstraction.

A :class:`Skill` is the smallest unit of robot capability: a name, a description
the LLM (or a human) can read, and a plain Python callable. It deliberately does
*not* know about LangChain, LangGraph, or any LLM. The :mod:`lerobot_agents.adapters`
layer turns a ``Skill`` into whatever a given framework expects (e.g. a LangChain
``StructuredTool``), and custom orchestration can simply call ``skill(...)``.

Skill callables follow one convention: they never raise for expected robot/usage
errors. Instead they return a human-readable string (success or error), so they
are safe to expose to an autonomous agent.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class Skill:
    """A single named capability backed by a Python callable.

    Attributes:
        name: Stable identifier (used as the tool name by adapters).
        description: What the skill does and when to use it.
        func: The callable implementing the skill. Its signature/type hints are
            used by adapters to build an argument schema, so annotate it.
    """

    name: str
    description: str
    func: Callable[..., str]

    def __call__(self, *args: Any, **kwargs: Any) -> str:
        return self.func(*args, **kwargs)


def safe(func: Callable[..., Any]) -> Callable[..., str]:
    """Wrap a callable so any exception is returned as an ``ERROR: ...`` string.

    This keeps autonomous agents from crashing on a bad tool call and gives the
    LLM something it can read and recover from.

    ``functools.wraps`` copies ``__wrapped__`` and ``__annotations__`` so adapters
    that introspect the signature (e.g. to build a tool schema) still see the
    original parameters and type hints.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            return str(func(*args, **kwargs))
        except Exception as exc:  # noqa: BLE001 - intentional: surface to the agent
            return f"ERROR: {type(exc).__name__}: {exc}"

    return wrapper


class Capability:
    """Base class for a group of related skills bound to a RobotService."""

    def skills(self) -> list[Skill]:  # pragma: no cover - interface
        raise NotImplementedError
