# lerobot_agents

A **modular multi-agent control layer** for the LeRobot SO-101 arm. Small,
single-responsibility LLM agents (motion, state, gripper) are coordinated by a
supervisor. It sits on top of [`lerobot_sdk`](../lerobot_sdk).

The design goal is **decoupling**: the robot service, capabilities, and agent
specs are plain Python with **zero orchestration-framework imports**, so you can
run them under the bundled LangGraph supervisor *or* your own custom
orchestration.

## Architecture

```
                     orchestration/   (LangGraph supervisor - swappable)
                          |
                     adapters/        (the ONLY LangChain/LangGraph code)
                          |
   ----------------- framework-agnostic core -----------------
   agents/        specialist AgentSpec (name, prompt, skills)
   capabilities/  Skill = name + description + plain callable
   robot_service  single thread-safe owner of the hardware
                          |
                     lerobot_sdk.LeRobotArm  -> Feetech STS3215 servos
```

Why a single `RobotService`? The Feetech bus is physically serial and only one
process may own `/dev/ttyACM0`. The service serializes all access behind a lock
(protecting packet integrity) and is shared by every agent. A single arm can
only perform one motion at a time, so this is correct, not a bottleneck. For
multiple arms, create one `RobotService` per device.

## Layout

| Path | Framework-free? | Purpose |
|---|---|---|
| `config.py` | yes | Env-driven settings (robot + LLM) |
| `robot_service.py` | yes | Thread-safe hardware owner + dry-run + safety |
| `capabilities/` | yes | `Skill`s grouped by motion / state / gripper |
| `agents/` | yes | `AgentSpec` builders (one per specialist) |
| `adapters/` | no (LangChain/LangGraph) | `Skill -> tool`, `AgentSpec -> agent`, LLM factory |
| `orchestration/` | no (LangGraph) | Supervisor wiring + `create_robot_agent_system` |
| `app.py` / `__main__.py` | no | CLI REPL |

## Install

```bash
pip install -r lerobot_agents/requirements.txt
pip install -r lerobot_sdk/requirements.txt   # numpy, placo (for poses/IK), etc.
export OPENAI_API_KEY=...                      # or configure another provider
```

## Run

Safe simulated mode (no hardware, default):

```bash
python -m lerobot_agents --dry-run --goal "open the gripper and report the pose"
```

Interactive REPL:

```bash
python -m lerobot_agents --dry-run
goal> move the arm to the home pose, then tell me the joint angles
```

Drive the real arm (serial port must be free; arm calibrated for `--id`):

```bash
python -m lerobot_agents --no-dry-run --port /dev/ttyACM0 --id so101_arm
```

### Configuration

CLI flags override environment variables:

| Env var | Flag | Default |
|---|---|---|
| `ROBOT_PORT` | `--port` | `/dev/ttyACM0` |
| `ROBOT_ID` | `--id` | `so101_arm` |
| `DRY_RUN` | `--dry-run` / `--no-dry-run` | `true` |
| `MAX_RELATIVE_TARGET` | - | none |
| `JOINT_LIMIT_DEG` | - | `180` |
| `LLM_PROVIDER` | `--provider` | `openai` |
| `LLM_MODEL` | `--model` | `gpt-4o-mini` |

## Use the agents WITHOUT LangChain (custom orchestration)

Because the core is framework-agnostic, you can drive skills directly:

```python
from lerobot_agents.config import RobotConfig
from lerobot_agents.robot_service import RobotService
from lerobot_agents.agents import all_agents

service = RobotService.instance(RobotConfig(dry_run=True))
service.connect()

agents = all_agents(service)                 # framework-free AgentSpec list
motion = next(a for a in agents if a.name == "motion_agent")

# Call a skill directly (returns a human-readable string, never raises):
print(motion.skill_map()["move_to_zero"]())
print(motion.skill_map()["move_arm_joints"](shoulder_pan=15.0))
```

Plug these `AgentSpec`/`Skill` objects into any orchestrator (your own router, a
different agent framework, a state machine) by writing a small adapter analogous
to `adapters/`.

## Safety

- `--dry-run` is the default: motions update an in-memory simulation, not the arm.
- `RobotService` clamps arm joints to `JOINT_LIMIT_DEG`, the gripper to 0-100, and
  honours `MAX_RELATIVE_TARGET` per-step clamps from the SDK.
- Skills catch exceptions and return `ERROR: ...` strings so an autonomous agent
  can recover instead of crashing.
- Free the serial port before `--no-dry-run` (close the SDK GUI / MoveIt driver).

## Specialist agents

| Agent | Responsibility | Skills |
|---|---|---|
| `motion_agent` | Move the arm | `move_arm_joints`, `move_to_pose`, `move_to_zero`, `move_to_saved_pose`, `solve_ik` |
| `state_agent` | Read state / poses | `get_joint_positions`, `get_end_effector_pose`, `list_saved_poses`, `save_current_pose` |
| `gripper_agent` | Operate the gripper | `open_gripper`, `close_gripper`, `set_gripper_opening` |
