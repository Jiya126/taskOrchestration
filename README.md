# Agent Orchestration Playground (Robot Monorepo)

> A deterministic, inspectable multi-agent orchestration core that drives a
> robot through specialist agents. The default execution backend is
> **RoboViewer** (simulated robot over gRPC). An optional LeRobot SDK backend
> remains available when that package is installed.

The orchestration core runs a fixed governance loop — accept goal, recall memory,
plan, build/review/retry, remember — and stays deterministic and traceable. The
robot swarm plugs into that loop by swapping three workers, then executes real
skills through a LangGraph supervisor and a thread-safe robot service.

## Monorepo layout

```text
taskOrchestration/
├── orchestration/        # core governance loop + robot orchestrator + CLI
├── agents/               # commander / planner / executor / verifier workers
├── memory/               # persistence
├── lerobot_agents/       # LangGraph specialists + robot backends
│   ├── robot_service.py          # LeRobot SDK backend (optional)
│   ├── roboviewer_wrapper.py     # bot_wrapper (wrapper.py API over gRPC)
│   ├── roboviewer_service.py     # thin RobotService adapter over bot_wrapper
│   └── roboviewer_grpc/          # vendored RobotControl stubs + client
├── docs/
└── requirements-robot.txt
```

## How it works

```text
User goal
  -> CommanderAgent
  -> MemoryAgent.recall
  -> RobotPlannerAgent
  -> build -> review -> retry:
       RobotExecutorAgent
         -> motion / gripper / state specialists
         -> RoboViewerService -> bot_wrapper --gRPC--> api_server
              -> node_bridge --> RoboViewer app
       RobotStateVerifierAgent
  -> MemoryAgent.remember
```

RoboViewer motion uses the same conventions as ``roboviewer_api/wrapper.py``:
metres/radians at the wrapper boundary, Y-frame mirroring, millimetre Cartesian
writes, and poll-to-completion. Prefer ``move_translate`` for relative moves
(e.g. "move up 10cm").

## Quickstart — RoboViewer execution

### 1. Start RoboViewer

From a source checkout, `npm run tauri dev` (or the packaged app) spawns
`ik_bridge`, `node_bridge`, and `api_server` with a per-session bridge token
written to `~/.roboviewer/bridge-token`. Spawn your robot (e.g. EC63) in the scene.

Do **not** start a second `api_server` by hand — it will be rejected by the
token-gated bridge.

Optional overrides:

```bash
export ROBOVIEWER_TOKEN_FILE="$HOME/.roboviewer/bridge-token"  # auto-detected if present
# or: export ROBOVIEWER_BRIDGE_TOKEN=...
```

### 2. Run agents

```bash
cd taskOrchestration
export PYTHONPATH=$(pwd)
pip install -r requirements-robot.txt
pip install -r lerobot_agents/requirements.txt
# If your distro Python blocks pip, use a venv or: python3.11 -m pip install --user ...

export OPENAI_API_KEY=...
export ROBOT_BACKEND=roboviewer
export ROBOVIEWER_ROBOT_NAME=EC63
# Optional scene gripper config (needed for open/close skills):
# export ROBOVIEWER_GRIPPER_OBJECT_NAME=part
# export ROBOVIEWER_GRIPPER_NAME=EC63
# export ROBOVIEWER_PROJECT=default_project

python3 -m orchestration.robot_cli --goal "move up 10cm and report the pose"

# Interactive
python3 -m orchestration.robot_cli

# Full JSON
python3 -m orchestration.robot_cli --goal "..." --json
```

## Plan-only preview (no RoboViewer / LLM robot tools)

```bash
python3 -m orchestration.robot_cli --preview --goal "move up and close the gripper"
```

## Optional LeRobot backend

```bash
pip install -r lerobot_sdk/requirements.txt
export ROBOT_BACKEND=lerobot
python3 -m orchestration.robot_cli --goal "..."          # dry-run default
python3 -m orchestration.robot_cli --goal "..." --no-dry-run --port /dev/ttyACM0
```

## CLI options

| Flag | Purpose |
|---|---|
| `--goal` | Natural-language robot goal (omit for interactive loop) |
| `--preview` | Plan only; do not call RoboViewer or LeRobot |
| `--backend roboviewer\|lerobot` | Select robot driver |
| `--endpoint` | RoboViewer gRPC endpoint |
| `--project` / `--robot-name` | RoboViewer project / robot id |
| `--json` | Print the full JSON result |
| `--model` / `--provider` | LLM for the supervisor |
| `--dry-run` / `--no-dry-run` | LeRobot only |
| `--port` / `--id` | LeRobot only |

## Design notes

- Skills keep metre / degree / 0–100 gripper units. `RoboViewerService` only
  maps those to `bot_wrapper`; the wrapper owns Y-mirroring, mm writes, and
  completion polling (same as `roboviewer_api/wrapper.py`).
- Prefer `move_translate` for relative Cartesian goals; `move_to_pose` for
  absolute targets.
- Gripper on RoboViewer is attach/detach-style: set `ROBOVIEWER_GRIPPER_OBJECT_NAME`
  (and gripper/robot name). Opening `>=50` maps to release; `<50` to grasp.
- `lerobot_sdk` is imported only when `ROBOT_BACKEND=lerobot`.

## Not production

This is an experimental architecture playground for reliable, memory-aware,
inspectable multi-agent coordination. It is not a production robotics framework.
