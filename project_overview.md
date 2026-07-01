# Agent Orchestration Playground — Project Overview

This document explains what the project does, how it works, and how to use it with your own custom agents.

## What This Project Is

This is an **experimental, inspectable multi-agent orchestration playground** — not a production framework. The agents are deliberately **deterministic** (no LLM calls). The focus is on making coordination **visible**: event logs, execution traces, memory influence, retries, tenant isolation, and replay.

Most agent demos optimize for spectacle. This repo optimizes for **inspectability**:

- Which workflow executed?
- Which tenant triggered it?
- Which replay reconstructed it?
- Which policy governed it?
- Which trace captured the failure?

No fake autonomy theater. No hidden prompt orchestration. No opaque agent magic.

## What It Does

The default workflow takes a **user goal** (for example, "Create a landing page outline for an AI consulting service") and runs it through a **commander → workers → review → memory** loop:

```text
User Goal
   ↓
CommanderAgent      — validates & normalizes the goal
   ↓
MemoryAgent         — recalls prior reviewer feedback (keyword match)
   ↓
PlannerAgent        — builds a task graph (adds a memory step if feedback exists)
   ↓
BuilderAgent        — produces a deterministic draft artifact
   ↓
ReviewerAgent       — critiques the draft (score, approval, feedback)
   ↓  (retry loop if not approved, up to 2 attempts)
MemoryAgent         — stores feedback for future runs
   ↓
Final result + event log + trace + run history
```

Run it twice with the same goal and you will see **memory-aware planning**: the planner adds an "Apply recalled reviewer feedback" step, and the builder adds a "Memory-Informed Revision Notes" section.

## Core Components

| Layer | Role |
|---|---|
| `agents/` | Five role-separated agents (`Commander`, `Planner`, `Builder`, `Reviewer`, `Memory`) |
| `orchestration/swarm.py` | `SwarmOrchestrator` — wires agents, retry policy, tracing, event bus |
| `orchestration/event_bus.py` | Audit trail of every step |
| `memory/` | JSON or SQLite persistence for feedback recall |
| `orchestration/dag.py` | Dependency-aware DAG executor (alternative orchestration style) |
| `orchestration/plugins.py` | Plugin registry for small extension hooks |
| `orchestration/api.py` | FastAPI service + job queue + WebSocket events |
| `dashboard/` | Streamlit dashboard for tenants, replays, timelines |

## Agent Roles

| Agent | Responsibility |
|---|---|
| `CommanderAgent` | Accepts and validates the user goal |
| `MemoryAgent` | Recalls prior feedback and stores new feedback |
| `PlannerAgent` | Converts the goal into a task plan |
| `BuilderAgent` | Creates a deterministic draft output |
| `ReviewerAgent` | Critiques the draft and returns feedback |
| `SwarmOrchestrator` | Coordinates the full loop and returns the trace |

## How to Run It

### Quick demo

```bash
cd agent-orchestration-playground
pip install -r requirements.txt
export PYTHONPATH=$(pwd)
python run_demo.py
```

### CLI with a custom goal

```bash
python -m orchestration.cli --goal "Review an API design for a memory-aware agent service."
python -m orchestration.cli --goal "Your goal here" --json   # full JSON output
python -m orchestration.cli --backend sqlite                 # SQLite persistence
```

### Dashboard

```bash
streamlit run dashboard/streamlit_dashboard.py
```

### Other demos

```bash
python demos/multi_tenant_showcase.py
python demos/replay_visualization_demo.py
python demos/dag_workflow_demo.py
```

### Tests

```bash
pytest
```

## How the Orchestrator Works

`SwarmOrchestrator.run()` in `orchestration/swarm.py` is the heart of the system:

1. Starts a trace span and logs to the event bus
2. Calls each agent in sequence
3. Runs a **build → review → retry** loop via `RetryPolicy` (max 2 attempts)
4. Persists memory, trace, and run history
5. Returns a rich result dict

### Result payload

```python
{
    "goal": "...",
    "task_graph": {...},
    "draft": {...},
    "review": {"approved": bool, "score": int, "feedback": [...]},
    "event_log": [...],      # every agent action
    "trace": {...},          # span-based execution trace
    "run_record": {...},     # persisted run summary
    "attempts": 1,
}
```

Each agent is a simple `@dataclass` with one method — easy to read and test in isolation.

## Using Your Own Custom Agents

There are three integration paths, from simplest to most flexible.

### 1. Swap agents in `SwarmOrchestrator` (same pipeline)

Agents are instantiated in `SwarmOrchestrator.__post_init__` — there is no built-in dependency injection yet. To plug in custom agents, **subclass and override**:

```python
# my_orchestrator.py
from dataclasses import dataclass
from orchestration.swarm import SwarmOrchestrator

@dataclass
class MyBuilderAgent:
    name: str = "MyBuilderAgent"

    def build(self, goal: str, task_graph, recalled_feedback=None):
        # Your logic here — call an LLM, run tools, etc.
        return {
            "goal": goal,
            "artifact_type": "my_custom_artifact",
            "sections": [{"title": "...", "content": "..."}],
        }

class CustomSwarmOrchestrator(SwarmOrchestrator):
    def __post_init__(self):
        super().__post_init__()
        self.builder = MyBuilderAgent()   # swap one agent
        # self.planner = MyPlannerAgent()
        # self.reviewer = MyReviewerAgent()

# Usage
orchestrator = CustomSwarmOrchestrator()
result = orchestrator.run("Your custom goal")
```

#### Agent contracts

| Agent | Method | Returns |
|---|---|---|
| Commander | `accept_goal(goal: str)` | `{"goal": str, "success_criteria": str}` |
| Planner | `plan(goal, recalled_feedback)` | `TaskGraph` object |
| Builder | `build(goal, task_graph, recalled_feedback)` | dict with at least `"sections"` |
| Reviewer | `review(draft)` | `{"approved": bool, "score": int, "feedback": list[str]}` |
| Memory | `recall(goal)` / `remember(goal, review, draft)` | list / dict |

The reviewer output drives the retry loop — `approved` and `score` control whether another build attempt runs.

### 2. Compose agents manually (no orchestrator)

For full control, wire agents yourself (as in `tests/test_agents.py`):

```python
from agents import CommanderAgent, PlannerAgent, BuilderAgent, ReviewerAgent
from agents.memory_agent import MemoryAgent
from memory import MemoryStore

commander = CommanderAgent()
planner = PlannerAgent()
builder = MyBuilderAgent()      # your custom agent
reviewer = MyReviewerAgent()    # your custom agent
memory = MemoryAgent(MemoryStore("memory/shared_state.json"))

brief = commander.accept_goal("Your goal")
recalled = memory.recall(brief["goal"])
graph = planner.plan(brief["goal"], recalled)
draft = builder.build(brief["goal"], graph, recalled)
review = reviewer.review(draft)
memory.remember(brief["goal"], review, draft)
```

Use this when you want a different flow order or extra steps.

### 3. Use `DAGExecutor` (most flexible for custom workflows)

`demos/dag_workflow_demo.py` shows the pattern: define **handler functions** as DAG nodes with explicit dependencies:

```python
from orchestration.dag import DAGExecutor, DAGNode

def my_research_step(context: dict) -> dict:
    goal = context["goal"]
    # Your agent logic
    return {"findings": [...]}

def my_write_step(context: dict) -> dict:
    research = context["dependency_outputs"]["research"]
    return {"draft": "..."}

nodes = {
    "research": DAGNode("research", "Research", my_research_step),
    "write": DAGNode("write", "Write", my_write_step, dependencies=["research"]),
}

result = DAGExecutor(nodes).execute({"goal": "Analyze competitor pricing"})
print(result.execution_order)   # ['research', 'write']
print(result.node_results)
```

Each handler receives:

- `context["goal"]` — initial input
- `context["dependency_outputs"]` — outputs from upstream nodes
- `context["node_id"]` — current node id

This is the best path for **non-linear workflows**, parallel branches, or completely custom agent topologies.

### 4. Register plugins (small utility hooks)

For lightweight extensions (not full agents):

```python
from orchestration.plugin_registry import PluginDefinition, PluginRegistry

registry = PluginRegistry()

def my_classifier(goal: str, **_) -> dict:
    return {"category": "backend" if "api" in goal.lower() else "general"}

registry.register(PluginDefinition(
    name="my_classifier",
    description="Classify goals",
    handler=my_classifier,
    tags=["analysis"],
))

result = registry.execute("my_classifier", goal="Build a REST API")
```

Built-in plugins live in `orchestration/plugins.py`; the API exposes them at `/plugins`.

## Adding LLM-Backed Agents

The README roadmap mentions optional LLM-backed implementations. Today the pattern is:

1. Keep the same method signatures (`build`, `plan`, `review`, etc.)
2. Call your LLM inside those methods
3. Return the same dict shapes the orchestrator expects

Example skeleton:

```python
from dataclasses import dataclass

@dataclass
class LLMBuilderAgent:
    name: str = "LLMBuilderAgent"
    model: str = "gpt-4"

    def build(self, goal, task_graph, recalled_feedback=None):
        prompt = f"Goal: {goal}\nTasks: {[n.title for n in task_graph.nodes]}"
        if recalled_feedback:
            prompt += f"\nPrior feedback: {recalled_feedback}"
        # response = call_llm(prompt)
        return {
            "goal": goal,
            "artifact_type": "llm_generated",
            "sections": [{"title": "...", "content": "..."}],
        }
```

The orchestration layer stays deterministic and inspectable; only the agent internals become non-deterministic.

## Orchestration Patterns

### Commander-worker

A commander accepts the goal and coordinates a set of specialized worker agents. Each worker has one clear responsibility.

### Review loop

The builder does not directly finalize the output. The reviewer critiques it first, producing feedback that is both returned to the user and stored in memory.

### Memory-aware planning

Prior reviewer feedback is recalled before planning. When memory exists, the planner turns it into an explicit planning step so future runs can improve without hidden behavior.

### Event logging

`EventBus` records major actions from the commander, memory agent, planner, builder, reviewer, and orchestrator. This creates an audit trail for debugging and demonstration.

## What to Explore Next

| If you want to… | Start here |
|---|---|
| See the full loop end-to-end | `python run_demo.py` |
| Understand agent contracts | `agents/*.py` + `tests/test_agents.py` |
| Customize the pipeline | Subclass `SwarmOrchestrator` |
| Build a custom workflow graph | `orchestration/dag.py` + `demos/dag_workflow_demo.py` |
| Multi-tenant / scheduling / policies | `demos/multi_tenant_showcase.py` |
| HTTP API integration | `orchestration/api.py` |
| Memory behavior across runs | Run the demo twice; read `docs/memory_flow.md` |

## Related Documentation

- [`architecture.md`](architecture.md) — Commander-worker flow details
- [`memory_flow.md`](memory_flow.md) — How memory recall and persistence work
- [`orchestration_patterns.md`](orchestration_patterns.md) — Core coordination patterns

## Summary

This project teaches **how to coordinate agents with visible traces, memory, and retries** — not how to call models. Your custom agents slot in by matching the method contracts above, either via subclassing `SwarmOrchestrator`, manual composition, or the `DAGExecutor` for fully custom topologies.

This is not a production orchestration framework. It is an experimental architecture playground for understanding reliable, memory-aware multi-agent coordination.
