"""Agents that preview robot behavior without executing robot code."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RobotPlanPreviewAgent:
    """Convert a task graph into an explicit proposed execution sequence."""

    name: str = "RobotPlanPreviewAgent"

    def build(
        self,
        goal: str,
        task_graph: Any,
        recalled_feedback: list[str] | None = None,
    ) -> dict[str, Any]:
        skipped_titles = {
            "Clarify robot goal",
            "Check prerequisites",
            "Apply recalled reviewer feedback",
            "Verify planned outcome",
        }
        actions = [
            {
                "step": index,
                "action": node.title,
                "details": node.description,
                "status": "planned_not_executed",
            }
            for index, node in enumerate(
                (node for node in task_graph.nodes if node.title not in skipped_titles),
                start=1,
            )
        ]

        missing_inputs = self._missing_inputs(goal)
        final_output = self._final_output(goal, actions, missing_inputs)
        sections = [
            {
                "title": "Proposed Actions",
                "content": "\n".join(
                    f"{item['step']}. {item['action']}: {item['details']}"
                    for item in actions
                )
                or "No concrete robot actions could be inferred.",
            },
            {
                "title": "Required Inputs",
                "content": "\n".join(f"- {item}" for item in missing_inputs)
                or "No additional inputs inferred from the goal.",
            },
            {
                "title": "Final Agent Output",
                "content": final_output,
            },
            {
                "title": "Execution Status",
                "content": (
                    "PLAN ONLY. No robot SDK, simulator, tool, or hardware action was invoked."
                ),
            },
        ]
        if recalled_feedback:
            sections.append(
                {
                    "title": "Memory Used",
                    "content": "\n".join(f"- {item}" for item in recalled_feedback),
                }
            )

        return {
            "goal": goal,
            "artifact_type": "robot_plan_preview",
            "task_ids_used": [node.id for node in task_graph.nodes],
            "planned_actions": actions,
            "missing_inputs": missing_inputs,
            "final_output": final_output,
            "executed": False,
            "sections": sections,
        }

    @staticmethod
    def _missing_inputs(goal: str) -> list[str]:
        normalized = goal.lower()
        missing: list[str] = []
        if "machine tending" in normalized:
            missing.extend(
                [
                    "Pickup, machine approach, load, retreat, and home poses",
                    "Machine ready/safe signal and workpiece-present signal",
                    "Gripper opening and grasp verification criteria",
                ]
            )
        elif "pick" in normalized or "place" in normalized:
            missing.append("Object grasp pose and placement destination")
        if any(
            word in normalized
            for word in ("up", "down", "left", "right", "forward", "back")
        ) and not any(char.isdigit() for char in normalized):
            missing.append("Requested movement distance")
        return missing

    @staticmethod
    def _final_output(
        goal: str,
        actions: list[dict[str, Any]],
        missing_inputs: list[str],
    ) -> str:
        """Compose the summary a supervisor agent would return for this goal."""
        if not actions:
            return (
                f'I could not decompose "{goal}" into concrete robot actions. '
                "Please clarify the requested motions, gripper operations, or poses."
            )

        lines = [
            f'Goal received: "{goal}".',
            "",
            "If executed, I would complete these steps:",
        ]
        for item in actions:
            lines.append(f"  {item['step']}. {item['action']} — {item['details']}")

        lines.append("")
        lines.append(
            "Expected final report after a successful run: "
            + RobotPlanPreviewAgent._expected_result_sentence(goal, actions)
        )

        if missing_inputs:
            lines.append("")
            lines.append("Blocked until the following are provided:")
            for item in missing_inputs:
                lines.append(f"  - {item}")
            lines.append(
                "Once those inputs are available, the same sequence can be executed "
                "on the robot."
            )
        else:
            lines.append("")
            lines.append(
                "No additional inputs were inferred; the sequence is ready to execute "
                "when hardware is connected."
            )

        lines.append("")
        lines.append(
            "(Preview only — no robot skills were called and no hardware was touched.)"
        )
        return "\n".join(lines)

    @staticmethod
    def _expected_result_sentence(goal: str, actions: list[dict[str, Any]]) -> str:
        normalized = goal.lower()
        titles = [item["action"].lower() for item in actions]

        if "machine tending" in normalized:
            return (
                "Machine tending cycle complete: workpiece acquired, loaded, released, "
                "and arm returned to a safe pose."
            )
        if "pick" in normalized and "place" in normalized:
            return "Object picked and placed at the destination; grasp and release verified."
        if "pick" in normalized:
            return "Object grasped successfully; arm holding the workpiece."

        bits: list[str] = []
        if any("move" in title or "cartesian" in title or "home" in title for title in titles):
            if "home" in normalized:
                bits.append("arm moved to home")
            elif "up" in normalized:
                bits.append("arm moved up")
            elif "down" in normalized:
                bits.append("arm moved down")
            else:
                bits.append("arm motion completed")
        if any("close" in title for title in titles):
            bits.append("gripper closed")
        if any("open" in title for title in titles):
            bits.append("gripper opened")
        if any(title.startswith("report") for title in titles):
            bits.append("current joint/pose state reported")

        if bits:
            return ", ".join(bits).capitalize() + "."
        return f'Completed the planned actions for "{goal}".'


@dataclass(frozen=True)
class RobotPlanReviewerAgent:
    """Check whether the preview contains a coherent proposed action list."""

    name: str = "RobotPlanReviewerAgent"

    def review(self, draft: dict[str, Any]) -> dict[str, Any]:
        actions = draft.get("planned_actions", []) or []
        missing = draft.get("missing_inputs", []) or []
        feedback: list[str] = []

        if not actions:
            feedback.append("No concrete robot actions could be inferred; clarify the goal.")
            return {"approved": False, "score": 3, "feedback": feedback}

        feedback.append(f"Preview contains {len(actions)} goal-dependent planned action(s).")
        if missing:
            feedback.append(
                "Execution would require: " + "; ".join(str(item) for item in missing)
            )
        feedback.append("Nothing was executed; this verdict checks plan completeness only.")
        return {
            "approved": True,
            "score": max(6, 10 - len(missing)),
            "feedback": feedback,
        }
