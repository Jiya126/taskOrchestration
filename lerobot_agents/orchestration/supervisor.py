"""LangGraph supervisor that routes goals to specialist agents.

This is one orchestration implementation built on `langgraph-supervisor`. Because
the agent specs and skills are framework-agnostic, you can replace this module
entirely with your own router without touching the rest of the system.
"""

from __future__ import annotations

from ..adapters.langgraph_agent import build_react_agent
from ..agents.base import AgentSpec

SUPERVISOR_PROMPT = """\
You are the Supervisor coordinating a team of single-responsibility robot agents \
for a LeRobot SO-101 arm:

- motion_agent: moves the arm (joint-space, Cartesian/IK, home, saved poses).
- state_agent: reads joint angles and end-effector pose, manages saved poses.
- gripper_agent: opens/closes/sets the gripper.

Your job:
- Decompose the user's goal into sub-tasks and delegate EACH to exactly one \
specialist by calling its hand-off tool.
- Delegate, don't act: you have no robot tools yourself.
- Sequence carefully (a single arm can only do one motion at a time). For a \
pick, a typical order is: read state -> position arm -> operate gripper.
- When the task is complete, ALWAYS end with a short user-facing final response \
(2–4 sentences). Describe what happened in the user's application language \
(e.g. machine tending / palletizing), not as a raw tool dump. If memory \
context describes what they are building, mirror that wording.
"""


def build_supervisor(specs: list[AgentSpec], llm):
    """Build and compile a LangGraph supervisor over the given agent specs."""
    from langgraph_supervisor import create_supervisor

    agents = [build_react_agent(spec, llm) for spec in specs]
    workflow = create_supervisor(agents, model=llm, prompt=SUPERVISOR_PROMPT)
    return workflow.compile()
