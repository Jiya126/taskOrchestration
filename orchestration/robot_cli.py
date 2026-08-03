"""CLI for the robot agent swarm.

Modes:
    --preview   Plan-only (no RoboViewer / LeRobot). Inspect agent steps.
    default     Execute on the configured backend (default: RoboViewer via gRPC).

Usage:
    # Plan only
    python3 -m orchestration.robot_cli --preview --goal "move up and close the gripper"

    # Execute on RoboViewer (app + node_bridge + api_server must be running)
    export OPENAI_API_KEY=...
    export ROBOT_BACKEND=roboviewer
    python3 -m orchestration.robot_cli --goal "open the gripper and report the pose"

    # Interactive
    python3 -m orchestration.robot_cli
"""

from __future__ import annotations

import argparse
import json

from orchestration.robot_preview import RobotPreviewOrchestrator


def _disable_json_logs(orchestrator) -> None:
    orchestrator.structured_logger.logger.disabled = True


def _recalled_feedback(result: dict) -> list[str]:
    for event in result.get("event_log", []):
        if (
            event.get("actor") == "MemoryAgent"
            and event.get("action") == "recalled_feedback"
        ):
            return event.get("details", {}).get("feedback", []) or []
    return []


def _print_final_response(response: object) -> None:
    print("\nFINAL RESPONSE: ")
    print(str(response or "(none)"))


def _execution_final_response(
    draft: dict,
    results: list[dict],
    review: dict | None = None,
) -> str:
    if review is not None:
        feedback = [str(item) for item in review.get("feedback", []) if str(item).strip()]
        if not review.get("approved", False):
            detail = " ".join(feedback) if feedback else "The verifier rejected the run."
            return f"I did not complete the requested robot goal. {detail}"
        if feedback:
            return feedback[0]

    sections = draft.get("sections", []) or []
    summary = next(
        (s.get("content") for s in sections if s.get("title") == "Final Summary"),
        None,
    )
    if summary:
        return str(summary)
    if results:
        return "\n".join(f"{item['name']}: {item['content']}" for item in results)
    transcript = draft.get("transcript", []) or []
    if transcript:
        return "\n".join(
            f"[{item.get('node', '?')}] {item.get('content', '')}"
            for item in transcript[-3:]
        )
    return "(no agent summary)"


def _print_preview(result: dict) -> None:
    draft = result["draft"]
    review = result["review"]
    task_graph = result["task_graph"]

    print("\n" + "=" * 60)
    print("ROBOT AGENT PLAN PREVIEW — NOTHING EXECUTED")
    print("=" * 60)

    print("\n[CommanderAgent] normalized goal")
    print(f"  {result['goal']}")

    print("\n[MemoryAgent] recalled feedback")
    feedback = _recalled_feedback(result)
    if feedback:
        for item in feedback:
            print(f"  - {item}")
    else:
        print("  (none)")

    print(f"\n[RobotPlannerAgent] task graph ({len(task_graph.get('nodes', []))} steps)")
    for node in task_graph.get("nodes", []):
        print(f"  [{node['id']}] {node['title']}")
        print(f"      {node['description']}")

    actions = draft.get("planned_actions", []) or []
    print(f"\n[RobotPlanPreviewAgent] proposed actions ({len(actions)})")
    for item in actions:
        print(f"  {item['step']}. {item['action']}")
        print(f"     {item['details']}")
        print(f"     status: {item['status']}")
    if not actions:
        print("  (none)")

    missing = draft.get("missing_inputs", []) or []
    print("\n[RobotPlanPreviewAgent] inputs needed before real execution")
    if missing:
        for item in missing:
            print(f"  - {item}")
    else:
        print("  (none inferred)")

    print(
        f"\n[RobotPlanReviewerAgent] plan_approved={review['approved']} "
        f"score={review['score']}"
    )
    for item in review.get("feedback", []):
        print(f"  - {item}")

    print("\n" + "-" * 60)
    print("[Final agent output] what the agent would report")
    print("-" * 60)
    final_output = draft.get("final_output") or "(none)"
    for line in str(final_output).splitlines():
        print(f"  {line}")

    print(f"\n[Pipeline] attempts={result.get('attempts')} executed={draft.get('executed')}")
    print("  flow: Commander -> Memory -> RobotPlanner -> PlanPreview -> PlanReviewer -> Memory")
    _print_final_response(final_output)


def _print_execution(result: dict) -> None:
    draft = result["draft"]
    review = result["review"]
    task_graph = result["task_graph"]

    print("\n" + "=" * 60)
    print("ROBOT AGENT EXECUTION RESULT")
    print("=" * 60)

    print("\n[CommanderAgent] normalized goal")
    print(f"  {result['goal']}")

    print("\n[MemoryAgent] recalled feedback")
    feedback = _recalled_feedback(result)
    if feedback:
        for item in feedback:
            print(f"  - {item}")
    else:
        print("  (none)")

    print(f"\n[RobotPlannerAgent] task graph ({len(task_graph.get('nodes', []))} steps)")
    for node in task_graph.get("nodes", []):
        print(f"  [{node['id']}] {node['title']}")
        print(f"      {node['description']}")

    print(f"\n[RobotExecutorAgent] artifact_type={draft.get('artifact_type')}")
    if draft.get("instruction") and draft["instruction"] != result["goal"]:
        print(f"  instruction:\n    {draft['instruction']}")

    calls = draft.get("tool_calls", []) or []
    print(f"\n  skill calls ({len(calls)}):")
    for call in calls:
        args = call.get("args") or {}
        arg_s = ", ".join(f"{k}={v}" for k, v in args.items()) if args else ""
        print(f"    - {call['name']}({arg_s})  [{call.get('node', '?')}]")
    if not calls:
        print("    (none)")

    results = draft.get("tool_results", []) or []
    print(f"\n  skill results ({len(results)}):")
    for item in results:
        print(f"    - {item['name']}: {item['content']}")
    if not results:
        print("    (none)")

    errors = draft.get("tool_errors", []) or []
    if errors:
        print(f"\n  skill errors ({len(errors)}):")
        for err in errors:
            print(f"    - {err}")

    print(
        f"\n[RobotStateVerifierAgent] approved={review['approved']} "
        f"score={review['score']}"
    )
    for item in review.get("feedback", []):
        print(f"  - {item}")

    print("\n" + "-" * 60)
    print("[Final agent output]")
    print("-" * 60)
    final_response = _execution_final_response(draft, results, review)
    if final_response != "(no agent summary)":
        for line in str(final_response).splitlines():
            print(f"  {line}")
    elif results:
        for item in results:
            print(f"  {item['name']}: {item['content']}")
    else:
        print("  (no agent summary)")

    print(f"\n[Pipeline] attempts={result.get('attempts')}")
    print("  flow: Commander -> Memory -> RobotPlanner -> RobotExecutor -> Verifier -> Memory")
    _print_final_response(final_response)


def _build_agent_config(args: argparse.Namespace):
    from lerobot_agents import AgentSystemConfig

    config = AgentSystemConfig.from_env()
    if args.backend is not None:
        config.robot.backend = args.backend
    if args.endpoint is not None:
        config.robot.roboviewer_endpoint = args.endpoint
    if args.project is not None:
        config.robot.roboviewer_project = args.project
    if args.robot_name is not None:
        config.robot.roboviewer_robot_name = args.robot_name
    if args.model is not None:
        config.llm.model = args.model
    if args.provider is not None:
        config.llm.provider = args.provider
    if args.port is not None:
        config.robot.port = args.port
    if args.robot_id is not None:
        config.robot.robot_id = args.robot_id
    if args.dry_run is not None:
        config.robot.dry_run = args.dry_run
    return config


def _run_preview(goal: str, as_json: bool) -> None:
    orchestrator = RobotPreviewOrchestrator()
    _disable_json_logs(orchestrator)
    result = orchestrator.run(goal)
    if as_json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_preview(result)


def _run_execute(goal: str, as_json: bool, args: argparse.Namespace) -> None:
    from orchestration.robot_swarm import RobotSwarmOrchestrator

    config = _build_agent_config(args)
    backend = config.robot.backend
    if backend == "roboviewer":
        mode = f"ROBOVIEWER @ {config.robot.roboviewer_endpoint}"
    else:
        mode = (
            "LEROBOT DRY-RUN"
            if config.robot.dry_run
            else f"LEROBOT HARDWARE on {config.robot.port}"
        )
    print(f"Initializing robot swarm orchestrator... [{mode}]")

    orchestrator = RobotSwarmOrchestrator(
        robot_config=config,
        feedback=args.feedback,
    )
    _disable_json_logs(orchestrator)
    try:
        result = orchestrator.run(goal)
        if as_json:
            print(json.dumps(result, indent=2, default=str))
        else:
            _print_execution(result)
    finally:
        service = orchestrator.service
        if service is not None and hasattr(service, "disconnect"):
            service.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Robot agent swarm CLI (RoboViewer backend by default)"
    )
    parser.add_argument(
        "--goal",
        default=None,
        help="Natural-language robot goal (omit for interactive mode)",
    )
    parser.add_argument("--json", action="store_true", help="Print the full JSON result")
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Plan only: no RoboViewer/LeRobot execution",
    )
    parser.add_argument(
        "--backend",
        choices=["roboviewer", "lerobot"],
        default=None,
        help="Robot backend (default: env ROBOT_BACKEND or roboviewer)",
    )
    parser.add_argument(
        "--endpoint",
        default=None,
        help="RoboViewer gRPC endpoint (default 127.0.0.1:50051)",
    )
    parser.add_argument("--project", default=None, help="RoboViewer project name")
    parser.add_argument("--robot-name", default=None, help="RoboViewer robot name")
    parser.add_argument("--model", default=None, help="LLM model name")
    parser.add_argument("--provider", default=None, help="LLM provider")
    parser.add_argument("--port", default=None, help="LeRobot serial port")
    parser.add_argument("--id", dest="robot_id", default=None, help="LeRobot calibration id")
    parser.add_argument(
        "--feedback",
        choices=["noop", "cli"],
        default="noop",
        help="Human feedback prompter for memory bundles",
    )

    dry = parser.add_mutually_exclusive_group()
    dry.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=None,
        help="LeRobot only: simulate without opening hardware",
    )
    dry.add_argument(
        "--no-dry-run",
        dest="dry_run",
        action="store_false",
        help="LeRobot only: drive real hardware",
    )

    args = parser.parse_args()

    if args.preview:
        print("Robot agent planning preview [no SDK, simulator, or hardware]")
        runner = lambda goal: _run_preview(goal, args.json)
    else:
        runner = lambda goal: _run_execute(goal, args.json, args)

    if args.goal:
        runner(args.goal)
        return

    print(
        "Interactive mode. Enter a goal and press Enter "
        "(empty line, 'quit', or Ctrl-D to exit)."
    )
    while True:
        try:
            goal = input("\ngoal> ").strip()
        except EOFError:
            print()
            break
        if not goal or goal.lower() in {"quit", "exit"}:
            break
        try:
            runner(goal)
        except KeyboardInterrupt:
            print("\nInterrupted; enter another goal or exit.")


if __name__ == "__main__":
    main()
