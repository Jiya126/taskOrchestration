"""Interactive CLI for the lerobot_agents multi-agent system.

Usage:
    python -m lerobot_agents --dry-run
    python -m lerobot_agents --port /dev/ttyACM0 --id so101_arm --no-dry-run
    python -m lerobot_agents --goal "open the gripper and report the pose"
"""

from __future__ import annotations

import argparse

from .config import AgentSystemConfig


def _build_config(args: argparse.Namespace) -> AgentSystemConfig:
    config = AgentSystemConfig.from_env()
    if args.port is not None:
        config.robot.port = args.port
    if args.robot_id is not None:
        config.robot.robot_id = args.robot_id
    if args.dry_run is not None:
        config.robot.dry_run = args.dry_run
    if args.model is not None:
        config.llm.model = args.model
    if args.provider is not None:
        config.llm.provider = args.provider
    return config


def _run_goal(system, goal: str) -> None:
    try:
        for chunk in system.stream(goal):
            for node, update in chunk.items():
                msgs = update.get("messages") if isinstance(update, dict) else None
                if not msgs:
                    continue
                msg = msgs[-1]
                content = getattr(msg, "content", "")
                tool_calls = getattr(msg, "tool_calls", None)
                if tool_calls:
                    names = ", ".join(tc.get("name", "?") for tc in tool_calls)
                    print(f"  [{node}] -> calling: {names}")
                elif content:
                    snippet = content if len(content) < 300 else content[:297] + "..."
                    print(f"  [{node}] {snippet}")
    except Exception as exc:  # noqa: BLE001
        print(f"Error while running goal: {type(exc).__name__}: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="LeRobot multi-agent CLI")
    parser.add_argument("--port", default=None, help="Serial port (e.g. /dev/ttyACM0)")
    parser.add_argument("--id", dest="robot_id", default=None, help="lerobot calibration id")
    parser.add_argument("--model", default=None, help="LLM model name")
    parser.add_argument("--provider", default=None, help="LLM provider (openai, anthropic, ...)")
    parser.add_argument("--goal", default=None, help="Run a single goal then exit")

    dry = parser.add_mutually_exclusive_group()
    dry.add_argument("--dry-run", dest="dry_run", action="store_true", default=None,
                     help="Simulate; do not open hardware (safe default)")
    dry.add_argument("--no-dry-run", dest="dry_run", action="store_false",
                     help="Drive the real arm")

    args = parser.parse_args()
    config = _build_config(args)

    mode = "DRY-RUN (simulated)" if config.robot.dry_run else f"REAL HARDWARE on {config.robot.port}"
    print(f"Initializing LeRobot agent system... [{mode}]")

    from .orchestration import create_robot_agent_system

    system = create_robot_agent_system(config)
    print(
        "Ready. Specialists: "
        + ", ".join(s.name for s in system.specs)
        + ".\n"
    )

    try:
        if args.goal:
            print(f"Goal: {args.goal}")
            _run_goal(system, args.goal)
            return

        print("Type a goal in natural language (Ctrl-D or 'quit' to exit).")
        while True:
            try:
                goal = input("goal> ").strip()
            except EOFError:
                print()
                break
            if not goal:
                continue
            if goal.lower() in {"quit", "exit"}:
                break
            _run_goal(system, goal)
    finally:
        system.service.disconnect()
        print("Disconnected.")


if __name__ == "__main__":
    main()
