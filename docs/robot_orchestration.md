# Core Orchestration with the Robot

How the core orchestration loop drives a physical LeRobot SO-101 arm. This is the
**essential path only** — the deterministic governance loop plus the robot layer.
Optional/peripheral subsystems (DAG executor, scheduler/worker pool/queue, HTTP
API, dashboard, plugins, replay, alternate persistence backends) are intentionally
left out.

## The one idea

The core orchestrator is a fixed **governance loop** that never changes:

```text
accept goal -> recall memory -> plan -> (build -> review -> retry) -> remember -> return
```

`RobotSwarmOrchestrator` reuses that loop **verbatim** and only swaps three
workers for robot-aware versions. Everything else — commander, memory, retry
policy, tracing, event bus, run history — is inherited unchanged.

| Core role | Content default | Robot swap |
|---|---|---|
| planner | `PlannerAgent` | `RobotPlannerAgent` |
| builder | `BuilderAgent` | `RobotExecutorAgent` |
| reviewer | `ReviewerAgent` | `RobotStateVerifierAgent` |

```python
# orchestration/robot_swarm.py (essence)
class RobotSwarmOrchestrator(SwarmOrchestrator):
    def __post_init__(self):
        super().__post_init__()          # commander, memory, retry, trace, event bus
        self.planner  = RobotPlannerAgent()
        self.builder  = RobotExecutorAgent(system=robot_system)
        self.reviewer = RobotStateVerifierAgent()
```

Because the workers are swapped by *contract* (`plan()`, `build()`, `review()`),
the governance loop in `SwarmOrchestrator.run()` doesn't know or care that a
physical arm is moving.

## Architecture

![Core Orchestration + Robot architecture](diagrams/robot_architecture.png)

### Layers

1. **Core Orchestration (`orchestration/`)** — `RobotSwarmOrchestrator` runs the
   loop. Always-on governance that fires on every run: `RetryPolicy` (build →
   review → retry), `EventBus` (audit trail), `TraceRecorder` (span trace),
   `TaskGraph`.
2. **Agents (`agents/`)** — `CommanderAgent` and `MemoryAgent` are shared; the
   three robot workers (`RobotPlannerAgent`, `RobotExecutorAgent`,
   `RobotStateVerifierAgent`) replace the content workers.
3. **Memory (`memory/`)** — `MemoryStore` (JSON) holds recalled feedback and run
   history. This is what makes planning memory-aware across runs.
4. **Robot Control Layer (`lerobot_agents/`)** — a supervisor routes the goal and
   delegates to single-responsibility specialists: `state_agent`, `motion_agent`,
   `gripper_agent`, each backed by skills.
5. **`RobotService`** — the single, thread-safe owner of the hardware. It
   sanitizes/clamps every target and supports `dry_run` (safe simulation).
6. **`lerobot_sdk`** — `LeRobotArm` (kinematics, motors, poses) → the physical
   **LeRobot SO-101 arm** (or its dry-run simulation).

The only seam between the core and the robot is `RobotExecutorAgent`, which calls
`stream(goal)` on the robot system and translates the streamed skill activity
back into the Builder-shaped `draft` the loop expects.

## Run loop, step by step

![Core Orchestration + Robot run loop](diagrams/robot_activity.png)

1. **Goal in.** A goal reaches `RobotSwarmOrchestrator.run(goal)`.
2. **Commander.** `CommanderAgent.accept_goal()` normalizes/validates it into a
   brief. A trace span opens and the step is logged to the `EventBus`.
3. **Recall.** `MemoryAgent.recall(goal)` returns prior reviewer feedback.
4. **Plan.** `RobotPlannerAgent.plan()` emits a robot task graph: read state →
   plan motion → position arm → operate gripper → verify. If feedback was
   recalled, an explicit "apply recalled feedback" step is inserted.
5. **Build → review → retry loop** (`RetryPolicy`, max 2 attempts):
   - **Execute.** `RobotExecutorAgent.build()` composes an instruction (folding in
     recalled feedback) and calls `stream(goal)` on the robot system.
   - **Delegate.** The supervisor decomposes the goal and hands off to the
     specialists, which call skills.
   - **Act.** Skills go through `RobotService` (sanitize/clamp, single lock) →
     `LeRobotArm` → the SO-101 arm executes (hardware or `dry_run`).
   - **Collect.** The executor gathers `tool_calls`, `tool_results`, and the
     transcript into a `draft`.
   - **Verify.** `RobotStateVerifierAgent.review(draft)` approves only if at least
     one skill ran and none errored; otherwise it returns actionable feedback.
   - **Decide.** If not approved and attempts remain, the feedback is appended to
     `recalled_feedback` and the loop repeats; otherwise it exits.
6. **Remember.** `MemoryAgent.remember()` persists the feedback and a run record.
7. **Return.** The result carries `goal`, `task_graph`, `draft`, `review`,
   `event_log`, `trace`, and `attempts`.

## Why the seam is loose

`RobotExecutorAgent` is duck-typed — it only needs an object exposing
`stream(goal)`. The real robot system is one implementation; a fake with the same
interface can drive the entire loop offline (no LLM, no hardware), which is how
the robot orchestrator is tested. The core orchestration therefore stays
deterministic and inspectable while the arm does the physical work.

## Source files

| Concern | File |
|---|---|
| Governance loop (inherited) | `orchestration/swarm.py` |
| Robot orchestrator (worker swap) | `orchestration/robot_swarm.py` |
| Robot planner / executor / verifier | `agents/robot_planner.py`, `agents/robot_executor.py`, `agents/robot_verifier.py` |
| Shared commander / memory | `agents/commander.py`, `agents/memory_agent.py` |
| Memory persistence | `memory/memory_store.py` |
| Robot supervisor + specialists | `lerobot_agents/orchestration/supervisor.py`, `lerobot_agents/agents/` |
| Hardware owner | `lerobot_agents/robot_service.py` |
| Arm SDK | `lerobot_sdk/` |

Diagrams are generated from Graphviz sources in `docs/diagrams/`
(`robot_architecture.dot`, `robot_activity.dot`); re-render with:

```bash
dot -Tpng -Gdpi=140 docs/diagrams/robot_architecture.dot -o docs/diagrams/robot_architecture.png
dot -Tpng -Gdpi=140 docs/diagrams/robot_activity.dot     -o docs/diagrams/robot_activity.png
```
