# Production Open-Ends — Robot Swarm Integration

This document records the gaps between the **experimental** agent-orchestration-playground
and a **production** robot-control system, discovered while wiring the
`lerobot_agents` motion / gripper / state specialists into the swarm via
[`orchestration/robot_swarm.py`](../orchestration/robot_swarm.py).

The playground is explicitly "not a production framework" (see
[`README.md`](../README.md) and [`project_overview.md`](../project_overview.md));
these notes make the specific work-to-productionize concrete, ordered roughly by
risk.

## 1. Hardware is a global singleton, but the platform is multi-tenant (HIGH / safety)

`RobotService` is a process-wide singleton owning a single serial port
(`/dev/ttyACM0`) — see
[`lerobot_agents/robot_service.py`](../lerobot_agents/robot_service.py)
(`_singleton`, `instance()`). The playground, however, is built around tenant
isolation ([`orchestration/tenant.py`](../orchestration/tenant.py)) and a
concurrent job queue + worker pool
([`orchestration/queue.py`](../orchestration/queue.py),
[`orchestration/worker_pool.py`](../orchestration/worker_pool.py)).

- Two tenants' jobs would contend for the **same physical arm** with no
  isolation; the service lock serializes packets but not *intent*.
- Open-end: a per-device broker / resource lease (one `RobotService` per arm,
  arms allocated to tenants), or restrict robot workflows to a single-tenant,
  single-worker deployment.

## 2. The retry loop re-executes physical motion (HIGH / safety)

The inherited loop in
[`orchestration/swarm.py`](../orchestration/swarm.py) (`_run_retry_loop`) re-runs
the builder up to `max_attempts=2` ([`orchestration/retry_policy.py`](../orchestration/retry_policy.py)).
For text drafts this is harmless; for a robot it **repeats real moves**.

- No idempotency, no rollback, no "return to safe pose" between attempts.
- No e-stop, no collision checking, no human-in-the-loop confirmation gate
  before `--no-dry-run`.
- Open-end: make retries safety-aware (re-home first, require confirmation,
  cap motion magnitude), and gate hardware execution behind explicit approval.
  Today the only safety net is `dry_run=True` being the default
  ([`lerobot_agents/config.py`](../lerobot_agents/config.py) `RobotConfig`).

## 3. All runtime state is in-memory (HIGH / durability)

These lose everything on restart:

- `EventBus` — [`orchestration/event_bus.py`](../orchestration/event_bus.py)
- `TraceRecorder` / `TraceStore` — [`orchestration/tracing.py`](../orchestration/tracing.py), [`orchestration/trace_store.py`](../orchestration/trace_store.py)
- `RuntimeMetrics` — [`orchestration/metrics.py`](../orchestration/metrics.py)
- `AuthManager` API keys — [`orchestration/auth.py`](../orchestration/auth.py)
- `InMemoryJobQueue` + `WorkerPool` threads — [`orchestration/queue.py`](../orchestration/queue.py), [`orchestration/worker_pool.py`](../orchestration/worker_pool.py)

Durable backends are only partially wired: [`memory/postgres_store.py`](../memory/postgres_store.py)
and [`orchestration/redis_queue.py`](../orchestration/redis_queue.py) exist but
are optional/unused by default (the API constructs the in-memory variants in
[`orchestration/api.py`](../orchestration/api.py)).

- Open-end: route traces/metrics/events/jobs through durable stores; the JSON
  vs SQLite split in `SwarmOrchestrator.__post_init__` is a start but does not
  cover traces, events, metrics, or the queue.

## 4. No dependency injection for agents (MEDIUM)

Agents are hard-instantiated in `SwarmOrchestrator.__post_init__`; the only way
to swap them is subclassing (which is exactly what `RobotSwarmOrchestrator`
does). This is acknowledged in [`project_overview.md`](../project_overview.md).

- Open-end: constructor injection / a builder registry so robot vs text agents
  are configuration, not subclassing.

## 5. The inner LLM is unbounded and untested (MEDIUM)

The executor drives the `lerobot_agents` LangGraph supervisor, which calls a
real LLM ([`lerobot_agents/adapters/llm.py`](../lerobot_agents/adapters/llm.py),
[`lerobot_agents/orchestration/supervisor.py`](../lerobot_agents/orchestration/supervisor.py)).

- No per-run timeout, token budget, cost cap, or cancellation.
- LLM nondeterminism is not covered by tests; our suite uses an injected
  `FakeRobotSystem` ([`tests/test_robot_orchestrator.py`](../tests/test_robot_orchestrator.py))
  precisely because the real path is nondeterministic and needs credentials.
- Open-end: add guardrails (timeouts, budgets), retries/backoff for transient
  LLM/API errors, and contract tests against a recorded transcript fixture.

## 6. API surface is not production-hardened (MEDIUM)

In [`orchestration/api.py`](../orchestration/api.py):

- `/auth/bootstrap` returns a live admin key (self-described as demo-only).
- The `/ws/events` websocket is unauthenticated.
- No rate limiting, no request size limits, no CORS policy, no audit logging.
- Open-end: remove the bootstrap key path, authenticate the websocket, add rate
  limiting and structured audit logs before exposing this externally.

## 7. Replay semantics are undefined for physical actions (MEDIUM / safety)

[`orchestration/replay.py`](../orchestration/replay.py) /
[`orchestration/replay_engine.py`](../orchestration/replay_engine.py) replay the
*trace text*, not the robot. "Replaying" a robot trace must NOT silently re-issue
motions.

- Open-end: define robot replay as either a pure simulation/inspection, or an
  explicit, confirmed re-execution with the safety gates from item 2.

## 8. No persisted robot telemetry (LOW)

The executor captures `tool_calls`, `tool_errors`, and a transcript into the
draft, but only span-level timing lands in the trace. There is no durable record
of commanded vs achieved joint states, force, or timing.

- Open-end: persist structured robot telemetry per action for debugging and post-hoc review.

## 9. Scheduler runs in-process (LOW)

[`orchestration/scheduler.py`](../orchestration/scheduler.py) /
[`orchestration/scheduler_runtime.py`](../orchestration/scheduler_runtime.py)
are in-process; recurring robot workflows would stop with the process and have
no leader election / distributed locking.

## 10. Configuration & secrets (LOW)

Robot + LLM config come from env vars / CLI flags only
([`lerobot_agents/config.py`](../lerobot_agents/config.py)). No secrets
manager, no per-tenant config, no validation of port ownership before
`--no-dry-run`.

---

## What this integration already does well

- Reuses the playground's governance loop verbatim (memory recall/persist,
  bounded retry, span tracing, tenant tagging, event bus) by subclassing rather
  than forking `SwarmOrchestrator`.
- Keeps the robot core framework-agnostic: the executor only depends on a
  `stream(goal)` interface, so the real supervisor and the test fake are
  interchangeable.
- Defaults to `dry_run=True` everywhere (demo + CLI), so the safe path is the
  default path.
