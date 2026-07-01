"""Adapter: framework-agnostic AgentSpec -> LangGraph ReAct agent.

Turns a portable :class:`~lerobot_agents.agents.base.AgentSpec` into a compiled
LangGraph agent (a single-responsibility tool-calling node). The spec itself
stays framework-free; this is the only place LangGraph appears for agents.
"""

from __future__ import annotations

from ..agents.base import AgentSpec
from .langchain_tools import skills_to_tools


def build_react_agent(spec: AgentSpec, llm):
    """Build a LangGraph ReAct agent from ``spec`` using chat model ``llm``."""
    from langgraph.prebuilt import create_react_agent

    return create_react_agent(
        llm,
        tools=skills_to_tools(spec.skills),
        prompt=spec.system_prompt,
        name=spec.name,
    )
