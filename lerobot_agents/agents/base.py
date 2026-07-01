"""Framework-agnostic agent specification.

An :class:`AgentSpec` is a portable description of a single-responsibility
agent: a name, a description (used by an orchestrator to decide when to route to
it), a system prompt, and the list of :class:`~lerobot_agents.capabilities.base.Skill`
it may use. It contains no LangChain/LangGraph code, so the same spec can drive:

* the LangGraph supervisor in :mod:`lerobot_agents.orchestration`, or
* your own custom orchestration (read ``spec.skills`` and call them directly, or
  build a tool-calling loop with any LLM SDK).
"""

from __future__ import annotations

from dataclasses import dataclass

from ..capabilities.base import Skill


@dataclass(frozen=True)
class AgentSpec:
    """Portable, framework-agnostic description of one specialist agent.

    Attributes:
        name: Stable identifier (also used as the node name by adapters).
        description: One line telling an orchestrator what this agent handles.
        system_prompt: Instructions describing the agent's role and limits.
        skills: The skills this agent is allowed to use.
    """

    name: str
    description: str
    system_prompt: str
    skills: list[Skill]

    def skill_map(self) -> dict[str, Skill]:
        """Return ``{skill_name: Skill}`` for easy lookup in custom orchestration."""
        return {s.name: s for s in self.skills}
