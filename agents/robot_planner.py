"""Goal-dependent robot planner that does not require a robot SDK."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RobotPlannerAgent:
    """Break a robot goal into deterministic, inspectable planning steps."""

    name: str = "RobotPlannerAgent"

    def plan(self, goal: str, recalled_feedback: list[str] | None = None):
        """Create an inspectable, goal-specific task graph."""
        from orchestration.task_graph import TaskGraph, TaskNode

        normalized = goal.lower()
        feedback = recalled_feedback or []
        nodes = [
            TaskNode("task-1", "Clarify robot goal", f"Normalize the requested outcome: {goal}"),
            TaskNode(
                "task-2",
                "Check prerequisites",
                "Identify required poses, coordinates, objects, machine state, and safety constraints.",
            ),
        ]
        if feedback:
            nodes.append(
                TaskNode(
                    "task-3",
                    "Apply recalled reviewer feedback",
                    "Use prior lessons: " + " | ".join(feedback),
                )
            )

        next_id = 4

        def add(title: str, description: str) -> None:
            nonlocal next_id
            nodes.append(TaskNode(f"task-{next_id}", title, description))
            next_id += 1

        #################################
        # TBA IN KNOWLEDGE GRAPHS SECTION
        #################################
        if "machine tending" in normalized:
            add("Read machine and robot state", "Confirm machine is stopped/safe and read the current arm state.")
            add("Move to pickup approach", "Move to the configured pickup approach pose.")
            add("Acquire workpiece", "Open gripper, move to pickup pose, close gripper, and verify grasp.")
            add("Load machine", "Move through the configured machine approach to the load pose.")
            add("Release workpiece", "Open gripper and verify that the workpiece was released.")
            add("Retreat safely", "Move back through the approach pose to a safe/home pose.")
        elif "pick" in normalized or "place" in normalized:
            add("Read current state", "Read arm and gripper state before motion.")
            add("Approach object", "Move to a safe approach pose above the target object.")
            add("Pick object", "Open gripper, descend to the grasp pose, close gripper, and verify grasp.")
            if "place" in normalized:
                add("Place object", "Move to the destination, open gripper, and retreat.")
        else:
            needs_motion = any(
                word in normalized
                for word in ("move", "up", "down", "left", "right", "forward", "back", "home")
            )
            if needs_motion:
                add("Read current state", "Read joint angles and end-effector pose before moving.")
                if "home" in normalized:
                    add("Move home", "Plan a collision-free move to the configured home pose.")
                else:
                    directions = [
                        word
                        for word in ("up", "down", "left", "right", "forward", "back")
                        if word in normalized
                    ]
                    direction = ", ".join(directions) or "requested direction"
                    add(
                        "Plan Cartesian motion",
                        f"Compute a safe Cartesian delta in the {direction}; validate limits and reachability.",
                    )
                    add("Move arm", "Propose the arm motion; do not execute it.")

            if "open" in normalized and "gripper" in normalized:
                add("Open gripper", "Plan setting the gripper to its configured open position.")
            if "close" in normalized and "gripper" in normalized:
                add("Close gripper", "Plan setting the gripper to its configured closed position.")
            if any(word in normalized for word in ("report", "state", "pose", "joint")):
                add("Report state", "Read and report the requested joint or end-effector state.")

            if not needs_motion and "gripper" not in normalized and not any(
                word in normalized for word in ("report", "state", "pose", "joint")
            ):
                add(
                    "Decompose requested operation",
                    "Identify concrete robot motions, gripper actions, and required environmental inputs.",
                )

        add("Verify planned outcome", "Define checks that confirm the requested goal would be satisfied.")
        return TaskGraph(goal=goal, nodes=nodes)
