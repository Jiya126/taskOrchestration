"""Adapter: framework-agnostic Skill -> LangChain StructuredTool.

This is the boundary where our portable :class:`~lerobot_agents.capabilities.base.Skill`
objects become LangChain tools. Nothing in the core layers depends on this; a
custom orchestrator could provide its own adapter instead.
"""

from __future__ import annotations

from ..capabilities.base import Skill


def skill_to_tool(skill: Skill):
    """Convert a :class:`Skill` into a LangChain ``StructuredTool``.

    The tool's argument schema is inferred from the underlying callable's
    signature and type hints (preserved across the ``safe`` wrapper via
    ``functools.wraps``).
    """
    from langchain_core.tools import StructuredTool

    return StructuredTool.from_function(
        func=skill.func,
        name=skill.name,
        description=skill.description,
    )


def skills_to_tools(skills: list[Skill]) -> list:
    """Convert a list of skills into LangChain tools."""
    return [skill_to_tool(s) for s in skills]
