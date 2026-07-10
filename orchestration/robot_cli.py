"""CLI for the robot-driving swarm orchestrator.

Usage:
    cd agent-orchestration-playground
    export PYTHONPATH=$(pwd)
    export OPENAI_API_KEY=...        # for the inner robot supervisor
    python -m orchestration.robot_cli --goal "open the gripper and report the pose"
    python -m orchestration.robot_cli --goal "..." --json
    python -m orchestration.robot_cli --goal "..." --no-dry-run --port /dev/ttyACM0
    python -m orchestration.robot_cli           # interactive loop; prompts for goals

Safe ``--dry-run`` simulation is the default; hardware is only opened with
``--no-dry-run`` and a free serial port.
"""

from __future__ import annotations

import argparse
import json

from orchestration.robot_swarm import RobotSwarmOrchestrator


def _build_robot_config(args: argparse.Namespace):
    from lerobot_agents import AgentSystemConfig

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


def _print_human(result: dict) -> None:
    draft = result["draft"]
    print(f"\nGoal: {result['goal']}")
    print(f"Approved: {result['review']['approved']} (score {result['review']['score']})")
    print(f"Attempts: {result['attempts']}")

    calls = draft.get("tool_calls", []) or []
    if calls:
        print("\nRequested skills:")
        for call in calls:
            print(f"  - {call['name']} ({call['node']})")

    results = draft.get("tool_results", []) or []
    print("\nRobot actions:")
    for item in results:
        print(f"  - {item['name']}: {item['content']}")
    if not results:
        print("  (none)")

    print("\nReview feedback:")
    for item in result["review"]["feedback"]:
        print(f"  - {item}")


def _run_goal(orchestrator, goal: str, as_json: bool) -> None:
    result = orchestrator.run(goal)
    if as_json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_human(result)


def main() -> None:
    parser = argparse.ArgumentParser(description="LeRobot swarm orchestration CLI")
    parser.add_argument("--goal", default=None,
                        help="Natural-language robot goal (omit for interactive loop)")
    parser.add_argument("--port", default=None, help="Serial port (e.g. /dev/ttyACM0)")
    parser.add_argument("--id", dest="robot_id", default=None, help="lerobot calibration id")
    parser.add_argument("--model", default=None, help="LLM model name")
    parser.add_argument("--provider", default=None, help="LLM provider (openai, anthropic, ...)")
    parser.add_argument("--json", action="store_true", help="Print the full JSON result")
    parser.add_argument("--feedback", choices=["noop", "cli"], default="noop",
                        help="Human feedback prompter for memory bundles "
                             "(cli = interactive rating prompt after each run)")

    dry = parser.add_mutually_exclusive_group()
    dry.add_argument("--dry-run", dest="dry_run", action="store_true", default=None,
                     help="Simulate; do not open hardware (safe default)")
    dry.add_argument("--no-dry-run", dest="dry_run", action="store_false",
                     help="Drive the real arm")

    args = parser.parse_args()
    config = _build_robot_config(args)

    mode = "DRY-RUN (simulated)" if config.robot.dry_run else f"REAL HARDWARE on {config.robot.port}"
    print(f"Initializing robot swarm orchestrator... [{mode}]")

    orchestrator = RobotSwarmOrchestrator(robot_config=config, feedback=args.feedback)
    try:
        if args.goal:
            _run_goal(orchestrator, args.goal, args.json)
        else:
            print("Interactive mode. Enter a goal and press Enter "
                  "(empty line, 'quit', or Ctrl-D to exit).")
            while True:
                try:
                    goal = input("\ngoal> ").strip()
                except EOFError:
                    print()
                    break
                if not goal or goal.lower() in {"quit", "exit"}:
                    break
                try:
                    _run_goal(orchestrator, goal, args.json)
                except KeyboardInterrupt:
                    print("\nInterrupted; enter another goal or exit.")
    finally:
        service = orchestrator.service
        if service is not None:
            service.disconnect()


if __name__ == "__main__":
    main()
