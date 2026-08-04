# Task Orchestration

`taskOrchestration` is a deterministic, inspectable multi-agent robot orchestration playground. It turns a natural-language robot goal into a governed pipeline: normalize the goal, recall useful memory, plan the task, execute or preview robot skills, verify the result, retry when needed, and persist lessons for future runs.

The default backend is **RoboViewer** over gRPC. An optional **LeRobot SDK** backend is available for dry-run or real hardware when the SDK is installed.

## Quick Start

### 1. Install Dependencies

Run commands from the repository root:

```bash
cd taskOrchestration
export PYTHONPATH="$(pwd)"

python3 -m venv .venv
source .venv/bin/activate

pip install -r requirements-robot.txt
pip install -r lerobot_agents/requirements.txt
```

Set your LLM key for the LangGraph supervisor:

```bash
export OPENAI_API_KEY="..."
```

### 2. Configure RoboViewer

Start RoboViewer from its own checkout or packaged app. The app should spawn `ik_bridge`, `node_bridge`, and `api_server`, then write a per-session bridge token to:

```text
~/.roboviewer/bridge-token
```

Spawn a robot in the RoboViewer scene, for example `EC63`, then configure this project:

```bash
export ROBOT_BACKEND=roboviewer
export ROBOVIEWER_ROBOT_NAME=EC63

# Optional, needed for object attach/detach style gripper actions:
export ROBOVIEWER_GRIPPER_NAME="Robotiq Gripper"
export ROBOVIEWER_GRIPPER_OBJECT_NAME="Box"
export ROBOVIEWER_PROJECT=""
```

The token file is auto-detected when it exists. You can override it:

```bash
export ROBOVIEWER_TOKEN_FILE="$HOME/.roboviewer/bridge-token"
```

Do not start a second `api_server` manually while RoboViewer owns the bridge. The token-gated bridge will reject duplicate or stale sessions.

### 3. Run a Robot Goal

Execute one goal:

```bash
python3 -m orchestration.robot_cli --goal "move up 10cm and report the pose"
```

Start an interactive goal loop:

```bash
python3 -m orchestration.robot_cli
```

Print the full result payload as JSON:

```bash
python3 -m orchestration.robot_cli --goal "open the gripper and report the pose" --json
```

### 4. Preview a Plan Without Robot Execution

Preview mode runs commander, memory, planning, plan preview, and plan review. It does not call RoboViewer, LeRobot, or robot tools.

```bash
python3 -m orchestration.robot_cli --preview --goal "move up and close the gripper"
```

Use this mode to inspect decomposition, missing inputs, and planned actions before connecting to a simulator or arm.

### 5. Optional LeRobot Backend

Install the sibling LeRobot SDK requirements, then switch the backend:

```bash
pip install -r lerobot_sdk/requirements.txt

export ROBOT_BACKEND=lerobot
python3 -m orchestration.robot_cli --goal "report the joint state"
```

LeRobot defaults to dry-run. To drive hardware:

```bash
python3 -m orchestration.robot_cli \
  --goal "move to the zero pose" \
  --no-dry-run \
  --port /dev/ttyACM0
```

## Common Commands

```bash
# Execute on the configured backend.
python3 -m orchestration.robot_cli --goal "move up 10cm"

# Interactive execution.
python3 -m orchestration.robot_cli

# Plan-only preview.
python3 -m orchestration.robot_cli --preview --goal "open the gripper"

# Eval mode with manual labels.
python3 -m orchestration.robot_cli --eval --goal "move 10cm upwards"

# Eval mode, custom JSONL output.
python3 -m orchestration.robot_cli --eval --eval-output evals/my_run.jsonl

# Full machine-readable output.
python3 -m orchestration.robot_cli --goal "report the pose" --json
```

## CLI Options

| Flag | Purpose |
| --- | --- |
| `--goal` | Natural-language robot goal. Omit it for interactive mode. |
| `--preview` | Plan only; no simulator, hardware, or robot skill calls. |
| `--eval` | Run compact eval mode, prompt for human labels, append a JSONL record, and print cumulative metrics. |
| `--eval-output` | Eval JSONL path. Defaults to `evals/runs.jsonl`. |
| `--feedback noop\|cli` | Select memory feedback collection mode. `noop` is automation-friendly; `cli` asks the operator for post-run feedback. |
| `--backend roboviewer\|lerobot` | Select the robot backend. Defaults to `ROBOT_BACKEND` or `roboviewer`. |
| `--endpoint` | RoboViewer gRPC endpoint. Defaults to `127.0.0.1:50051`. |
| `--project` | RoboViewer project name. |
| `--robot-name` | RoboViewer robot name. |
| `--model` | LLM model name. Defaults to `LLM_MODEL` or `gpt-4o-mini`. |
| `--provider` | LLM provider. Defaults to `LLM_PROVIDER` or `openai`. |
| `--json` | Print the complete result dictionary. |
| `--dry-run` / `--no-dry-run` | LeRobot only: simulate or open hardware. |
| `--port` | LeRobot serial port. |
| `--id` | LeRobot calibration id. |

## What It Can Do

- Accept natural-language robot goals such as motion, gripper, state reporting, saved poses, and simple pick/place style requests.
- Run a deterministic outer governance loop with event logs, traces, retry decisions, memory recall, memory persistence, and run history.
- Execute real robot skills through a LangGraph supervisor that delegates to motion, state, and gripper specialists.
- Drive RoboViewer through a thread-safe `RoboViewerService` facade over `bot_wrapper` and gRPC.
- Optionally drive LeRobot through a thread-safe `RobotService`, with dry-run simulation as the default.
- Verify robot success from tool evidence instead of trusting the final LLM message.
- Retry failed executions with verifier feedback injected into the next attempt.
- Save compact memory bundles with context, tool calls, telemetry, verifier lessons, human feedback, and provenance.
- Retrieve memory from legacy JSON records, memory bundles, and a deterministic robot knowledge graph.
- Run human-labeled evals and compute cumulative memory, tool, retry, approval, task-success, and final-response metrics.

## Runtime Pipelines

### Execution Pipeline

```text
User goal
  -> CommanderAgent
  -> MemoryAgent.recall_context
  -> RobotPlannerAgent
  -> retry loop:
       RobotExecutorAgent
         -> LangGraph supervisor
         -> motion_agent / state_agent / gripper_agent
         -> MotionCapability / StateCapability / GripperCapability
         -> RoboViewerService or RobotService
       RobotStateVerifierAgent
       RetryPolicy
  -> MemoryAgent.remember
  -> MemoryCollector
  -> run history + trace persistence
```

### Preview Pipeline

```text
User goal
  -> CommanderAgent
  -> MemoryAgent
  -> RobotPlannerAgent
  -> RobotPlanPreviewAgent
  -> RobotPlanReviewerAgent
  -> MemoryAgent.remember
```

Preview mode gives an inspectable plan and reviewer score without touching the simulator, hardware, or LLM robot tools.

### Eval Pipeline

```text
Robot execution
  -> compact run summary
  -> human labels
  -> append JSONL eval record
  -> recompute cumulative metrics
```

Eval mode uses the normal execution pipeline, then asks the human operator to label tool expectations, forbidden tools, recalled memory relevance, true task success, final-response accuracy, and optional notes.

## Robot Skills

### Motion

| Skill | Use |
| --- | --- |
| `move_arm_joints` | Move one or more named joints to absolute degree targets. |
| `move_to_pose` | Move the TCP to an absolute Cartesian pose in metres/radians. |
| `move_translate` | Move the TCP by a relative Cartesian offset in metres. Preferred for goals like "move up 10cm". |
| `move_to_zero` | Move the arm to the all-zero home pose. |
| `move_to_saved_pose` | Replay a named saved pose. |
| `solve_ik` | Compute an IK solution without moving. Available only when the active service supports it. |

### State

| Skill | Use |
| --- | --- |
| `get_joint_positions` | Read current joint angles in degrees plus gripper opening. |
| `get_end_effector_pose` | Read TCP pose in metres/radians. |
| `list_saved_poses` | List saved pose names. |
| `save_current_pose` | Save the current robot configuration under a name. |

### Gripper

| Skill | Use |
| --- | --- |
| `open_gripper` | Set gripper opening to `100`. |
| `close_gripper` | Set gripper opening to `0`. |
| `set_gripper_opening` | Set an explicit opening between `0` and `100`. |

## Evals And Metrics

Run eval mode:

```bash
python3 -m orchestration.robot_cli --eval
```

Run eval mode for one goal:

```bash
python3 -m orchestration.robot_cli --eval --goal "move 10cm upwards"
```

By default, records are appended to:

```text
evals/runs.jsonl
```

Each eval record includes:

- Goal, recalled memories, expected tools, forbidden tools, actual tools, tool calls, tool results, and tool errors.
- Attempt count, verifier approval, first-attempt approval, and whether memory was present.
- Human labels for true success, final response accuracy, memory relevance, and optional notes.

### Human Labels

Eval mode asks for:

- Expected tools: tools that should have been called for the task.
- Forbidden tools: tools that should not have been called.
- Memory relevance for each recalled memory: `relevant`, `irrelevant`, or `harmful`.
- True task success: `yes`, `partial`, or `no`.
- Final response accuracy: `accurate`, `semi-accurate`, `misleading`, or `wrong`.
- Optional note.

### Metric Formulas

| Metric | Formula |
| --- | --- |
| `total_tasks` | Count of eval records. |
| `memory_precision_at_k` | Relevant recalled memories in top `k` / total labeled recalled memories in top `k`. |
| `memory_noise_rate` | Irrelevant or harmful recalled memories / total labeled recalled memories. |
| `irrelevant_memory_count` | Count of memories labeled `irrelevant`. |
| `retry_improvement` | Successful tasks after a memory-backed first-attempt failure / first-attempt failures where memory was present. |
| `retry_success_rate` | Retried tasks that truly succeeded / tasks that retried. |
| `task_success_rate` | Tasks labeled true success `yes` / total tasks. |
| `tool_precision_rate` | Actual tool calls that were expected / total actual tool calls. |
| `forbidden_tool_rate` | Actual tool calls that were forbidden / total actual tool calls. |
| `approval_precision_rate` | Approved tasks that truly succeeded / total approved tasks. |
| `approval_recall_rate` | Approved tasks that truly succeeded / total true successes. |
| `average_attempts` | Total attempts / total tasks. |
| `final_response_accuracy` | Mean score where `accurate=1.0`, `semi-accurate=0.5`, `misleading=0.25`, and `wrong=0.0`. |
| `final_response_label_counts` | Count of each final-response label. |

Use these metrics to tune memory retrieval, catch noisy memories, measure whether verifier approval matches real success, and identify tool-selection regressions.

## Memory System

The project has two memory paths:

- Legacy run memory in `memory/shared_state.json`, written by `MemoryAgent.remember`.
- Rich memory bundles in `memory/bundles/`, written by `MemoryCollector` after each robot run.

Memory retrieval is deterministic and local. `MemoryRetrievalRouter` combines:

- Legacy reviewer feedback from prior runs.
- Rich memory bundles with context, tool calls, results, lessons, telemetry, and human feedback.
- Built-in robot knowledge from `memory/robot_knowledge.json`.
- Optional semantic stores behind the same retrieval interface.

Retrieved memory is grouped into instruction lines such as `Do`, `Avoid`, `Backend fact`, `Verify`, and `Human note`. Those lines are injected into the planner/executor so retries and future runs can use past lessons.

## Technical Architecture

### Repository Layout

```text
taskOrchestration/
├── agents/                    # Commander, planner, executor, verifier, and robot-specific workers
├── collector/                 # Post-run memory bundle collection and human feedback prompts
├── evals/                     # JSONL eval helpers and cumulative metric computation
├── lerobot_agents/            # Robot specialists, capabilities, adapters, supervisor, and backends
│   ├── agents/                # Framework-agnostic motion/state/gripper agent specs
│   ├── capabilities/          # Tool implementations exposed to specialists
│   ├── orchestration/         # LangGraph supervisor assembly
│   ├── roboviewer_grpc/       # Vendored RoboViewer gRPC stubs and client
│   ├── roboviewer_service.py  # RoboViewer backend facade
│   └── robot_service.py       # Optional LeRobot backend facade
├── memory/                    # Legacy memory, memory bundles, retrieval, and knowledge graph
├── orchestration/             # Core governance loop, CLI, tracing, retry, task graph, event bus
├── setup.sh                   # Example RoboViewer environment exports
└── requirements-robot.txt     # Runtime dependencies for the robot swarm integration
```

### Outer Governance Loop

`SwarmOrchestrator` owns the deterministic workflow:

1. `CommanderAgent` accepts and normalizes the goal.
2. `MemoryAgent` recalls prior feedback and knowledge.
3. `RobotPlannerAgent` builds an inspectable task graph.
4. `RobotExecutorAgent` runs the robot supervisor.
5. `RobotStateVerifierAgent` checks tool evidence and observations.
6. `RetryPolicy` decides whether to retry with verifier feedback.
7. `MemoryAgent`, `RunHistoryStore`, `TraceStore`, and `MemoryCollector` persist what happened.

The robot orchestrator swaps in robot-aware planner, executor, and verifier workers while reusing the same commander, memory, retry, tracing, event bus, tenant, and history machinery.

### Inner Robot Supervisor

`lerobot_agents` builds a LangGraph supervisor over three specialist agents:

- `motion_agent`: joint motion, Cartesian motion, home/saved poses, and IK when available.
- `state_agent`: joint reads, TCP reads, and saved-pose management.
- `gripper_agent`: open, close, and explicit gripper opening.

The supervisor decomposes a goal and delegates each sub-task to exactly one specialist. The executor streams the graph with subgraphs enabled when available so real robot tool calls and tool results can be captured for verification and evals.

### Backends And Units

Robot skills use stable agent-facing units:

- Cartesian position: metres.
- Rotation vectors: radians.
- Joint angles: degrees.
- Gripper opening: `0` closed to `100` open.

`RoboViewerService` maps those units to `bot_wrapper`, which owns RoboViewer-specific conventions such as Y-frame mirroring, millimetre Cartesian writes, gRPC calls, and poll-to-completion. `RobotService` owns LeRobot hardware access, serializes calls behind a lock, and clamps joint/gripper targets.

## Configuration Reference

| Variable | Default | Purpose |
| --- | --- | --- |
| `ROBOT_BACKEND` | `roboviewer` | Select `roboviewer` or `lerobot`. |
| `OPENAI_API_KEY` | none | API key for the default OpenAI LangChain adapter. |
| `LLM_PROVIDER` | `openai` | LLM provider name. |
| `LLM_MODEL` | `gpt-4o-mini` | Model used by the supervisor. |
| `LLM_TEMPERATURE` | `0.0` | Supervisor model temperature. |
| `ROBOVIEWER_ENDPOINT` | `127.0.0.1:50051` | RoboViewer gRPC endpoint. |
| `ROBOVIEWER_PROJECT` | empty | RoboViewer project name. |
| `ROBOVIEWER_ROBOT_NAME` | empty | Robot name in the RoboViewer scene. |
| `ROBOVIEWER_TOKEN_FILE` | auto-detected | Bridge token file. |
| `ROBOVIEWER_GRIPPER_NAME` | robot name | Gripper node/name for RoboViewer object actions. |
| `ROBOVIEWER_GRIPPER_OBJECT_NAME` | empty | Object to grasp/release in RoboViewer. |
| `ROBOVIEWER_JOINT_NAMES` | `joint1,...,joint6` | Joint-name map for RoboViewer arms. |
| `ROBOT_PORT` | `/dev/ttyACM0` | LeRobot serial port. |
| `ROBOT_ID` | `so101_arm` | LeRobot calibration id. |
| `ROBOT_TYPE` | `so101_follower` | LeRobot robot type. |
| `DRY_RUN` | `true` | LeRobot dry-run mode. |
| `JOINT_LIMIT_DEG` | `180.0` | Soft absolute joint clamp. |
| `MAX_RELATIVE_TARGET` | unset | Optional LeRobot per-step joint clamp. |

## Notes And Limitations

- This is an experimental architecture playground, not a production robotics framework.
- The verifier is evidence-based but still limited to parsed tool calls, tool results, and simple observations.
- RoboViewer gripper behavior is attach/detach style when object names are configured; otherwise gripper state may be logical-only.
- `lerobot_sdk` is imported only when `ROBOT_BACKEND=lerobot`.
- Prefer `move_translate` for relative Cartesian commands and `move_to_pose` for absolute poses.
