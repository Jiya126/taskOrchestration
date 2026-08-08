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
from datetime import datetime, timezone

from evals.metrics import append_record, compute_metrics, load_records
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


def _print_compact_execution(result: dict) -> str:
    draft = result["draft"]
    review = result["review"]
    calls = draft.get("tool_calls", []) or []
    results = draft.get("tool_results", []) or []
    errors = draft.get("tool_errors", []) or []
    final_response = _execution_final_response(draft, results, review)

    print("\n" + "=" * 60)
    print("ROBOT EVAL RUN")
    print("=" * 60)
    print(f"\nGOAL\n  {result['goal']}")

    print("\nRECALLED MEMORY")
    if result.get("memory_disabled"):
        print("  (disabled --no-memory)")
    else:
        memories = _recalled_feedback(result)
        if memories:
            for index, item in enumerate(memories, start=1):
                print(f"  {index}. {item}")
        else:
            print("  (none)")

    print(f"\nTOOL CALLS ({len(calls)})")
    for call in calls:
        args = call.get("args") or {}
        arg_s = ", ".join(f"{key}={value}" for key, value in args.items())
        print(f"  - {call.get('name', '?')}({arg_s})")
    if not calls:
        print("  (none)")

    print(f"\nTOOL RESULTS ({len(results)})")
    for item in results:
        print(f"  - {item.get('name', '?')}: {item.get('content', '')}")
    if not results:
        print("  (none)")

    if errors:
        print(f"\nTOOL ERRORS ({len(errors)})")
        for error in errors:
            print(f"  - {error}")

    print(
        f"\nVERIFIER\n  approved={review.get('approved')} "
        f"score={review.get('score')} failure_type={review.get('failure_type')}"
    )
    for item in review.get("feedback", []) or []:
        print(f"  - {item}")

    print("\nFINAL RESPONSE")
    print(f"  {final_response}")
    return final_response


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


def _parse_memory_packs(raw: str | None) -> list[str] | None:
    """Parse --memory-packs. None means resolve from env / project bindings."""
    if raw is None:
        return None
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def _resolve_memory_packs(args: argparse.Namespace) -> list[str] | None:
    """Resolve pack ids for this run.

    Priority:
      1. --no-memory → handled by caller (packs ignored)
      2. --memory-packs (including empty string → [])
      3. ROBOVIEWER_MEMORY_PACKS env
      4. Project bindings for ROBOVIEWER_PROJECT / --project
      5. None → legacy global memory
    """
    import os

    if getattr(args, "memory_packs", None) is not None:
        return _parse_memory_packs(args.memory_packs)

    env_packs = os.environ.get("ROBOVIEWER_MEMORY_PACKS")
    if env_packs is not None:
        return _parse_memory_packs(env_packs)

    project = getattr(args, "project", None) or os.environ.get("ROBOVIEWER_PROJECT")
    if project:
        from memory.project_bindings import ProjectPackBindings

        return ProjectPackBindings().get(str(project).strip())
    return None


def _run_preview(goal: str, as_json: bool, *, no_memory: bool = False) -> None:
    orchestrator = RobotPreviewOrchestrator(disable_memory=no_memory)
    _disable_json_logs(orchestrator)
    result = orchestrator.run(goal)
    if as_json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_preview(result)


def _run_execute(
    goal: str,
    as_json: bool,
    args: argparse.Namespace,
    *,
    render: bool = True,
) -> dict:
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

    no_memory = bool(getattr(args, "no_memory", False))
    memory_packs = None if no_memory else _resolve_memory_packs(args)
    orchestrator = RobotSwarmOrchestrator(
        robot_config=config,
        feedback=args.feedback,
        disable_memory=no_memory,
        memory_packs=memory_packs,
    )
    _disable_json_logs(orchestrator)
    if no_memory:
        print("Memory recall/persist disabled (--no-memory)")
    elif memory_packs is not None:
        if memory_packs:
            print(f"Memory packs: {', '.join(memory_packs)}")
        else:
            print("Memory packs: (none selected — no recall)")
    try:
        result = orchestrator.run(goal)
        if render:
            if as_json:
                print(json.dumps(result, indent=2, default=str))
            else:
                _print_execution(result)
        return result
    finally:
        service = orchestrator.service
        if service is not None and hasattr(service, "disconnect"):
            service.disconnect()


def _run_eval(goal: str, args: argparse.Namespace) -> None:
    result = _run_execute(goal, False, args, render=False)
    final_response = _print_compact_execution(result)
    record = _prompt_eval_record(result, final_response)
    append_record(args.eval_output, record)
    records = load_records(args.eval_output)
    metrics = compute_metrics(records)
    print(f"\nSaved eval record: {args.eval_output}")
    _print_eval_metrics(metrics)


def _prompt_eval_record(result: dict, final_response: str) -> dict:
    draft = result.get("draft", {}) or {}
    review = result.get("review", {}) or {}
    recalled = _recalled_feedback(result)
    actual_tools = list(draft.get("actual_tools", []) or _tool_names(draft))
    expected_tools = _ask_csv(
        "Expected tools",
        list(draft.get("expected_tools", []) or []),
    )
    forbidden_tools = _ask_csv("Forbidden tools", [])
    memory_labels = _ask_memory_labels(recalled)
    true_success_label = _ask_choice(
        "Did the robot truly succeed?",
        {"y": "yes", "yes": "yes", "p": "partial", "partial": "partial", "n": "no", "no": "no"},
    )
    final_response_accuracy = _ask_choice(
        "Final response accuracy",
        {
            "a": "accurate",
            "accurate": "accurate",
            "s": "semi-accurate",
            "semi": "semi-accurate",
            "semi-accurate": "semi-accurate",
            "m": "misleading",
            "misleading": "misleading",
            "w": "wrong",
            "wrong": "wrong",
        },
    )
    note = input("Optional note (Enter to skip): ").strip()

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "goal": result.get("goal", ""),
        "expected_tools": expected_tools,
        "forbidden_tools": forbidden_tools,
        "recalled_memories": recalled,
        "memory_labels": memory_labels,
        "actual_tools": actual_tools,
        "tool_calls": draft.get("tool_calls", []) or [],
        "tool_results": draft.get("tool_results", []) or [],
        "tool_errors": draft.get("tool_errors", []) or [],
        "attempts": int(result.get("attempts", 1) or 1),
        "approved": bool(review.get("approved", False)),
        "first_attempt_approved": _first_attempt_approved(result),
        "memory_present": bool(recalled),
        "memory_disabled": bool(result.get("memory_disabled", False)),
        "true_success_label": true_success_label,
        "final_response": final_response,
        "final_response_accuracy": final_response_accuracy,
        "note": note,
    }


def _ask_csv(prompt: str, default: list[str]) -> list[str]:
    default_s = ", ".join(default)
    suffix = f" [{default_s}]" if default_s else ""
    raw = input(f"{prompt}{suffix}: ").strip()
    if not raw:
        return default
    return [item.strip() for item in raw.split(",") if item.strip()]


def _ask_memory_labels(memories: list[str]) -> list[dict]:
    labels: list[dict] = []
    if not memories:
        return labels
    print("\nLabel recalled memories: r=relevant, i=irrelevant, h=harmful")
    choices = {
        "r": "relevant",
        "relevant": "relevant",
        "i": "irrelevant",
        "irrelevant": "irrelevant",
        "h": "harmful",
        "harmful": "harmful",
    }
    for index, memory in enumerate(memories, start=1):
        label = _ask_choice(f"Memory {index}: {memory}", choices)
        labels.append({"text": memory, "label": label})
    return labels


def _ask_choice(prompt: str, choices: dict[str, str]) -> str:
    while True:
        raw = input(f"{prompt}: ").strip().lower()
        if raw in choices:
            return choices[raw]
        allowed = "/".join(sorted(choices))
        print(f"Please enter one of: {allowed}")


def _tool_names(draft: dict) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for item in [*(draft.get("tool_calls", []) or []), *(draft.get("tool_results", []) or [])]:
        name = str(item.get("name", "")).strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _first_attempt_approved(result: dict) -> bool | None:
    for event in result.get("event_log", []) or []:
        if event.get("actor") != "ReviewerAgent":
            continue
        details = event.get("details", {}) or {}
        if int(details.get("attempt", 0) or 0) == 1:
            return bool(details.get("approved", False))
    return None


def _print_eval_metrics(metrics: dict) -> None:
    print("\nCUMULATIVE EVAL METRICS")
    for key, value in metrics.items():
        print(f"  {key}: {value if value is not None else 'n/a'}")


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
    parser.add_argument(
        "--eval",
        action="store_true",
        help="Run compact eval mode and ask for manual labels after each goal",
    )
    parser.add_argument(
        "--no-memory",
        action="store_true",
        help=(
            "Disable memory recall and persist (incl. knowledge graph). "
            "Use to baseline tool selection without memory bias."
        ),
    )
    parser.add_argument(
        "--memory-packs",
        default=None,
        help=(
            "Comma-separated memory pack ids to recall from "
            "(empty string = no recall). Omit for legacy global memory."
        ),
    )
    parser.add_argument(
        "--eval-output",
        default="evals/runs.jsonl",
        help="JSONL file for eval records (default: evals/runs.jsonl)",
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
    if args.eval and args.preview:
        parser.error("--eval cannot be combined with --preview")

    if args.preview:
        print("Robot agent planning preview [no SDK, simulator, or hardware]")
        runner = lambda goal: _run_preview(goal, args.json, no_memory=args.no_memory)
    elif args.eval:
        runner = lambda goal: _run_eval(goal, args)
    else:
        runner = lambda goal: _run_execute(goal, args.json, args)

    if args.goal:
        runner(args.goal)
        return

    mode = "Interactive eval mode" if args.eval else "Interactive mode"
    print(
        f"{mode}. Enter a goal and press Enter "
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
