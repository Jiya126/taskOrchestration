"""Robot planner agent.

Drop-in replacement for :class:`agents.planner.PlannerAgent` that emits a
robot-meaningful :class:`orchestration.task_graph.TaskGraph` (read state, plan
motion, position the arm, operate the gripper, verify). It preserves the
playground's memory-aware-planning behaviour: when prior reviewer feedback is
recalled, an explicit "apply recalled feedback" step is inserted, so the trace
and event log stay legible across runs.

The actual ordering/decision of which skills to call is made by the
``lerobot_agents`` supervisor at execution time; this graph documents intent and
keeps the planner span meaningful.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RobotPlannerAgent:
    """Break a robot goal into deterministic, inspectable planning steps."""

    name: str = "RobotPlannerAgent"

    def plan(self, goal: str, recalled_feedback: list[str] | None = None):
        """Create a robot-oriented task graph for ``goal``."""
        from orchestration.task_graph import TaskGraph, TaskNode

        feedback = recalled_feedback or []
        nodes = [
            TaskNode("task-1", "Clarify robot goal", f"Normalize the requested outcome: {goal}"),
            TaskNode("task-2", "Read current state", "Read joint angles / end-effector pose before acting."),
        ]
        if feedback:
            nodes.append(
                TaskNode(
                    "task-3",
                    "Apply recalled reviewer feedback",
                    "Use prior lessons: " + " | ".join(feedback),
                )
            )
        nodes.extend(
            [
                TaskNode("task-4", "Plan motion", "Decompose into safe joint/Cartesian moves; check reachability via IK."),
                TaskNode("task-5", "Position arm", "Move the arm to the required configuration."),
                TaskNode("task-6", "Operate gripper", "Open/close/set the gripper as the goal requires."),
                TaskNode("task-7", "Verify outcome", "Confirm resulting state matches the goal."),
            ]
        )
        return TaskGraph(goal=goal, nodes=nodes)
