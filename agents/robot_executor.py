"""Robot executor agent.

Drop-in replacement for :class:`agents.builder.BuilderAgent` that turns a
natural-language goal into *real robot skill calls* by driving the
``lerobot_agents`` LangGraph supervisor (the team of motion / gripper / state
specialists). It deliberately matches the Builder contract used by
:class:`orchestration.swarm.SwarmOrchestrator`:

    build(goal, task_graph, recalled_feedback) -> dict   # with "sections"

so it can be swapped into the swarm without touching the surrounding governance
loop (memory, retry, tracing, tenant isolation, event bus).

The robot ``system`` is injected. In production it is a real
``lerobot_agents.RobotAgentSystem`` (created via ``create_robot_agent_system``);
in tests a lightweight fake with the same ``.stream(goal)`` interface is passed,
keeping the suite offline (no LLM, no hardware).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agents.robot_contracts import (
    actual_tool_names,
    expected_tools_for_intent,
    parse_observations,
    parse_robot_intent,
    tool_classes,
)


@dataclass
class RobotExecutorAgent:
    """Execute a goal on the robot via an injected multi-agent ``system``.

    Attributes:
        system: Any object exposing ``stream(goal)`` that yields LangGraph-style
            ``{node: {"messages": [...]}}`` chunks (e.g. a
            ``lerobot_agents.RobotAgentSystem``).
        name: Stable identifier used by the orchestrator's event log/trace.
    """

    system: Any
    name: str = "RobotExecutorAgent"

    def build(
        self,
        goal: str,
        task_graph: Any,
        recalled_feedback: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run ``goal`` on the robot and return a Builder-shaped result dict.

        Recalled reviewer feedback (from memory or a prior retry) is folded into
        the instruction sent to the supervisor so the governance loop genuinely
        influences execution.
        """
        instruction = self._compose_instruction(goal, recalled_feedback)

        transcript: list[dict[str, str]] = []
        tool_calls: list[dict[str, Any]] = []
        tool_results: list[dict[str, str]] = []
        tool_errors: list[str] = []
        seen_calls: set[str] = set()
        seen_results: set[str] = set()

        for chunk in self._iter_chunks(instruction):
            for node, update in chunk.items():
                for message in self._messages(update):
                    self._consume_message(
                        node,
                        message,
                        transcript,
                        tool_calls,
                        tool_results,
                        tool_errors,
                        seen_calls,
                        seen_results,
                    )

        intent = parse_robot_intent(goal)
        expected_tools = expected_tools_for_intent(intent)
        actual_tools = actual_tool_names(tool_calls, tool_results)
        observations = parse_observations(tool_results)
        classes = tool_classes(actual_tools)
        final_response = self._extract_final_response(transcript)

        return {
            "goal": goal,
            "instruction": instruction,
            "artifact_type": "robot_execution",
            "task_ids_used": [node.id for node in getattr(task_graph, "nodes", [])],
            "intent": intent,
            "expected_tools": expected_tools,
            "actual_tools": actual_tools,
            "tool_classes": classes,
            "observations": observations,
            "tool_calls": tool_calls,
            "tool_results": tool_results,
            "tool_errors": tool_errors,
            "transcript": transcript,
            "final_response": final_response,
            "sections": self._build_sections(
                transcript,
                tool_calls,
                tool_results,
                tool_errors,
                intent,
                expected_tools,
                actual_tools,
                observations,
                final_response,
            ),
        }

    def _iter_chunks(self, instruction: str):
        """Yield ``{node: update}`` chunks from the robot system.

        The default supervisor stream only emits *top-level* updates, so each
        specialist's actual skill calls stay hidden inside its subgraph. When the
        system exposes the compiled ``supervisor`` graph we stream it with
        ``subgraphs=True`` so the real ``ToolMessage`` results surface; otherwise
        (e.g. an injected fake) we fall back to ``system.stream(goal)``.
        """
        supervisor = getattr(self.system, "supervisor", None)
        stream = getattr(supervisor, "stream", None)
        if callable(stream):
            payload = {"messages": [{"role": "user", "content": instruction}]}
            try:
                for item in stream(payload, subgraphs=True):
                    # subgraphs=True yields (namespace_tuple, chunk); otherwise chunk.
                    chunk = item[1] if isinstance(item, tuple) else item
                    if isinstance(chunk, dict):
                        yield chunk
                return
            except TypeError:
                pass  # supervisor.stream doesn't accept subgraphs -> fall back

        for chunk in self.system.stream(instruction):
            if isinstance(chunk, dict):
                yield chunk

    @staticmethod
    def _messages(update: Any) -> list[Any]:
        """Extract the message list from a LangGraph stream update."""
        if isinstance(update, dict):
            messages = update.get("messages")
            if isinstance(messages, list):
                return messages
        return []

    @staticmethod
    def _is_handoff(name: str) -> bool:
        """Supervisor routing tools, not robot skills."""
        return name.startswith("transfer_to_") or name.startswith("transfer_back")

    def _consume_message(
        self,
        node: str,
        message: Any,
        transcript: list[dict[str, str]],
        tool_calls: list[dict[str, Any]],
        tool_results: list[dict[str, str]],
        tool_errors: list[str],
        seen_calls: set[str],
        seen_results: set[str],
    ) -> None:
        """Record tool calls, tool results, and content from one message.

        Skill execution surfaces two ways through the supervisor stream:
        * an ``ai`` message whose ``tool_calls`` request a skill (or a hand-off), and
        * a ``tool`` message (``ToolMessage``) carrying the skill's return string.

        Both are deduplicated by id so repeated/accumulated updates don't
        double-count. ``transfer_to_*`` hand-off calls are ignored as routing,
        not robot actions.
        """
        msg_type = getattr(message, "type", None)
        content = getattr(message, "content", "") or ""

        for call in getattr(message, "tool_calls", None) or []:
            name = call.get("name", "?") if isinstance(call, dict) else "?"
            if self._is_handoff(name):
                continue
            call_id = call.get("id") if isinstance(call, dict) else None
            key = call_id or f"{name}:{len(tool_calls)}"
            if key in seen_calls:
                continue
            seen_calls.add(key)
            args = call.get("args", {}) if isinstance(call, dict) else {}
            tool_calls.append({"node": node, "name": name, "args": args})

        if msg_type == "tool":
            name = getattr(message, "name", "?") or "?"
            if not self._is_handoff(name):
                result_id = (
                    getattr(message, "tool_call_id", None) or f"{node}:{len(tool_results)}"
                )
                if result_id not in seen_results:
                    seen_results.add(result_id)
                    tool_results.append({"node": node, "name": name, "content": content})
                    if self._is_error(content):
                        tool_errors.append(f"[{name}] {content.strip()}")

        if content and msg_type in {"ai", "tool"}:
            transcript.append({"node": node, "content": content})

    @staticmethod
    def _compose_instruction(goal: str, recalled_feedback: list[str] | None) -> str:
        """Augment the goal with prior feedback so retries/memory take effect."""
        feedback = [str(item).strip() for item in (recalled_feedback or []) if str(item).strip()]
        if not feedback:
            return (
                f"{goal}\n\n"
                "After finishing the robot actions, reply with a short user-facing "
                "final response (what you did in plain language)."
            )

        context_lines = [
            item
            for item in feedback
            if item.lower().startswith(("context:", "human note:", "application:"))
        ]
        tool_lines = [item for item in feedback if item not in context_lines]
        parts = [goal, ""]
        if context_lines:
            parts.append("Project / user context (use this voice in your final reply):")
            parts.extend(f"- {line}" for line in context_lines)
            parts.append("")
        if tool_lines:
            parts.append("Apply these prior lessons / corrections while executing:")
            parts.extend(f"- {line}" for line in tool_lines)
            parts.append("")
        parts.append(
            "After the tools finish, ALWAYS give a short user-facing final response "
            "in that application context (not just a list of tool names)."
        )
        return "\n".join(parts)

    @staticmethod
    def _extract_final_response(transcript: list[dict[str, str]]) -> str:
        """Prefer the last supervisor AI text that looks like a user-facing reply."""
        preferred_nodes = {"supervisor", "agent", "RobotExecutorAgent"}
        candidates: list[str] = []
        for item in transcript:
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            # Skip raw tool payloads that leaked into transcript.
            if content.startswith("ERROR:") or content.startswith("{"):
                continue
            node = str(item.get("node") or "")
            if node in preferred_nodes or "supervisor" in node.lower():
                candidates.append(content)
            elif not item.get("name"):
                candidates.append(content)
        if candidates:
            return candidates[-1]
        # Fallback: last non-empty transcript line
        for item in reversed(transcript):
            content = str(item.get("content") or "").strip()
            if content and not content.startswith("ERROR:"):
                return content
        return ""

    @staticmethod
    def _is_error(content: str) -> bool:
        """Skills surface expected failures as ``ERROR: ...`` strings."""
        return "ERROR:" in content

    @staticmethod
    def _build_sections(
        transcript: list[dict[str, str]],
        tool_calls: list[dict[str, Any]],
        tool_results: list[dict[str, str]],
        tool_errors: list[str],
        intent: dict[str, Any],
        expected_tools: list[str],
        actual_tools: list[str],
        observations: dict[str, Any],
        final_response: str = "",
    ) -> list[dict[str, str]]:
        """Render an inspectable, Reviewer-friendly summary of the run."""
        steps = "\n".join(f"- [{item['node']}] {item['content']}" for item in transcript)
        calls = "\n".join(
            f"- {call['name']}({_fmt_args(call['args'])})" for call in tool_calls
        )
        results = "\n".join(
            f"- {item['name']}: {item['content']}" for item in tool_results
        )
        action_tools = [
            name for name in actual_tools if name not in {"get_joint_positions", "get_end_effector_pose", "list_saved_poses"}
        ]
        if final_response.strip():
            summary = final_response.strip()
        elif tool_errors:
            summary = f"{len(tool_errors)} error(s): " + " ; ".join(tool_errors)
        elif action_tools:
            summary = f"Completed tool(s): {', '.join(action_tools)}."
        elif actual_tools:
            summary = f"Observed state with tool(s): {', '.join(actual_tools)}."
        else:
            summary = "No robot tools were called."

        return [
            {"title": "Intent", "content": str(intent)},
            {"title": "Expected Tools", "content": ", ".join(expected_tools) or "(none inferred)"},
            {"title": "Actual Tools", "content": ", ".join(actual_tools) or "(none)"},
            {"title": "Observations", "content": str(observations) if observations else "(none)"},
            {"title": "Executed Steps", "content": steps or "(no agent output)"},
            {"title": "Tool Calls", "content": calls or "(none)"},
            {"title": "Tool Results", "content": results or "(none)"},
            {"title": "Final Response", "content": final_response.strip() or "(none)"},
            {"title": "Final Summary", "content": summary},
        ]


def _fmt_args(args: Any) -> str:
    if not isinstance(args, dict) or not args:
        return ""
    return ", ".join(f"{k}={v}" for k, v in args.items())
