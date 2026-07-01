"""Robot orchestration demo.

Runs a natural-language robot goal through the playground's governance loop
(commander -> memory -> robot planner -> robot executor -> robot verifier ->
memory) where the executor drives the ``lerobot_agents`` motion / gripper /
state specialists.

The robot defaults to safe ``dry_run`` simulation, so no hardware is touched.
The inner supervisor still needs an LLM provider configured to plan skill calls
(e.g. ``export OPENAI_API_KEY=...``); see ``tests/test_robot_orchestrator.py``
for a fully offline example using an injected fake system.

Run:

    cd agent-orchestration-playground
    export PYTHONPATH=$(pwd)
    export OPENAI_API_KEY=...        # for the inner robot supervisor
    python demos/robot_workflow_demo.py
"""

from __future__ import annotations

import json

from orchestration.robot_swarm import RobotSwarmOrchestrator

GOAL = "Open the gripper, move the arm to the home pose, then report the joint angles."


def main() -> None:
    orchestrator = RobotSwarmOrchestrator()
    result = orchestrator.run(GOAL)

    print("Goal:")
    print(f"  {result['goal']}\n")

    print("Task graph:")
    for node in result["task_graph"]["nodes"]:
        print(f"  [{node['id']}] {node['title']} - {node['description']}")
    print()

    print("Robot actions:")
    for item in result["draft"].get("tool_results", []):
        print(f"  {item['name']}: {item['content']}")
    if not result["draft"].get("tool_results"):
        print("  (none)")
    print()

    print("Review:")
    print(f"  approved={result['review']['approved']} score={result['review']['score']}")
    for item in result["review"]["feedback"]:
        print(f"  - {item}")
    print()

    print(f"Attempts: {result['attempts']}")
    print(f"Events: {len(result['event_log'])}")
    print("\nFull result (JSON):")
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
