# Memory-in-the-Loop — 2-Week Prototype Implementation Plan

**Status:** Proposed (shareable draft for the team)
**Scope:** First working prototype of three interconnected pipelines — **Task Orchestration**, **Memory Collector**, and **Memory Injector** — on top of the existing `agent-orchestration-playground` (LeRobot SO-101 + swarm orchestrator).
**Duration:** 10 working days (2 weeks).
**Safety default:** everything runs with `dry_run=True` (`lerobot_agents/config.py:RobotConfig`) and existing joint clamps; no plan step re-executes physical motion without the current safety guards.

---

## 1. Goal in one sentence

> After **every** task the orchestrator runs, automatically capture a self-describing **memory bundle** (context + response + results + human feedback), and **before** the next task inject the most relevant bundles so the agents know the prior errors and human corrections *before* they act.

We are closing the loop that already half-exists in the repo: the swarm recalls prior reviewer feedback (`MemoryAgent.recall`) and stores a compact entry (`MemoryAgent.remember`), but today's memory is prose-shaped, keyword-recalled, has no human feedback, and is not organized into inspectable bundles. This plan turns that into three explicit, testable pipelines.

---

## 2. Where we are starting from (grounded in current code)


| Capability we need                                                 | What exists today                                                  | File(s)                                                                                   |
| ------------------------------------------------------------------ | ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------- |
| Orchestration run loop (recall → plan → build → review → remember) | `SwarmOrchestrator.run()` and robot variant                        | `orchestration/swarm.py`, `orchestration/robot_swarm.py`                                  |
| Recall / store memory                                              | `MemoryAgent.recall()/remember()` over a keyword `MemoryStore`     | `agents/memory_agent.py`, `memory/memory_store.py`                                        |
| Pluggable persistence                                              | `MemoryBackend` / `RunHistoryBackend` abstract interfaces          | `memory/base.py`, `memory/sqlite_store.py`                                                |
| Execution "response" (tool calls, results, errors, transcript)     | `RobotExecutorAgent.build()` return dict                           | `agents/robot_executor.py`                                                                |
| Success verdict / auto feedback                                    | `RobotStateVerifierAgent.review()` → `{approved, score, feedback}` | `agents/robot_verifier.py`                                                                |
| Real telemetry (commanded vs achieved)                             | `RobotService.move_to_joints/set_gripper/get_joints/get_tcp`       | `lerobot_agents/robot_service.py`                                                         |
| Feedback fed into next attempt                                     | retry loop folds `recalled_feedback` into the instruction          | `orchestration/swarm.py:_run_retry_loop`, `agents/robot_executor.py:_compose_instruction` |
| Structured events / tracing                                        | `EventBus`, `TraceRecorder`, `RunHistoryStore`                     | `orchestration/event_bus.py`, `orchestration/tracing.py`, `orchestration/run_history.py`  |


**Gaps this plan fills:**

1. No canonical **episode/bundle schema** (memory is `{goal, reviewer_feedback, approved, score, artifact_type}` only).
2. No **human feedback** channel — only the auto verifier verdict.
3. No **discrete bundle storage** with descriptions (everything is appended to one `shared_state.json` list).
4. Recall is naive keyword overlap; there is no dedicated **injection** step that renders prior errors/human notes into the agent context.

---

## 3. Target architecture

Three pipelines around the existing orchestrator, connected by one data contract (the **Memory Bundle**).

```text
                         ┌──────────────────────────────────────────────┐
                         │            PIPELINE 1: ORCHESTRATION           │
   user goal ──────────► │  Commander → Recall → Plan → (build/review/    │
                         │  retry loop) → Verdict → Result                │
                         └───────┬───────────────────────────────▲───────┘
              inject before task │                               │ emit after task
                                 ▼                               │
   ┌───────────────────────────────────┐        ┌───────────────┴───────────────────┐
   │   PIPELINE 3: MEMORY INJECTOR      │        │   PIPELINE 2: MEMORY COLLECTOR      │
   │  retrieve relevant bundles →       │        │  auto-capture context/response/     │
   │  rank → render injection payload   │        │  results  +  prompt human feedback  │
   │  (prior errors, human notes,       │        │  → assemble Memory Bundle →         │
   │   deltas) → feed planner/executor  │        │  write discrete bundle + index      │
   └───────────────────▲───────────────┘        └───────────────┬────────────────────┘
                        │                                        │
                        │        ┌───────────────────────────────▼──────┐
                        └────────┤     BUNDLE STORE (discrete bundles)    │
                                 │  memory/bundles/<bundle_id>.json       │
                                 │  memory/bundles/index.json             │
                                 └────────────────────────────────────────┘
```

Design principle: **the write is the update.** There is no training step; each executed goal appends exactly one bundle, and each new goal reads bundles back. Both the collector and the injector are thin, deterministic, and inspectable — matching the repo's existing style.

---

## 4. The data contract — `MemoryBundle`

A **discrete bundle** is one self-contained, self-describing record of a single task execution. Stored as its own JSON file so bundles are diff-able, portable, and individually deletable (memory is "reversible" by design).

New module: `memory/bundle.py`

```python
# memory/bundle.py  (schema shown as a dataclass; serialized to JSON)
@dataclass
class MemoryBundle:
    bundle_id: str                 # uuid4, also the filename stem
    schema_version: int            # start at 1
    created_at: str                # ISO-8601 UTC
    tenant_id: str                 # from TenantContext
    description: str               # short human-readable summary (see 5.3)
    tags: list[str]                # keyword tags for retrieval

    # --- CONTEXT: what the agent knew going in ---
    context: dict                  # {goal, normalized_brief, task_graph,
                                   #  injected_memory_ids, robot_config_digest}

    # --- RESPONSE: what the agent decided/did ---
    response: dict                 # {tool_calls, transcript, instruction_sent,
                                   #  attempts}

    # --- RESULTS: measured outcome ---
    results: dict                  # {tool_results, tool_errors, verdict:{approved,
                                   #  score, feedback}, telemetry:[deltas...]}

    # --- HUMAN FEEDBACK: the only human-authored field ---
    human_feedback: dict | None    # {rating, note, correction, author, ts} or None

    # --- PROVENANCE ---
    provenance: dict               # {trace_id, structured_run_id, run_record_id,
                                   #  event_count, source: "auto"|"teleop"|"replay"}
```

**Serialized example** (`memory/bundles/<id>.json`):

```json
{
  "bundle_id": "6f1c...",
  "schema_version": 1,
  "created_at": "2026-07-06T09:12:44Z",
  "tenant_id": "default-tenant",
  "description": "Pick red cube from tray: gripper closed too early, human corrected +8% force.",
  "tags": ["pick", "gripper", "force", "tray", "failure-then-fix"],
  "context": {
    "goal": "pick up the red cube",
    "normalized_brief": "Pick red cube from left tray and place in bin.",
    "task_graph": {"nodes": ["read_state", "plan_motion", "position_arm", "operate_gripper", "verify"]},
    "injected_memory_ids": ["a12...", "b34..."],
    "robot_config_digest": {"dry_run": true, "joint_limit_deg": 90, "max_relative_target": 5}
  },
  "response": {
    "instruction_sent": "pick up the red cube\n\nApply these prior lessons: ...",
    "attempts": 2,
    "tool_calls": [{"name": "set_gripper", "args": {"opening": 10}}],
    "transcript": [{"node": "gripper_agent", "content": "closing gripper"}]
  },
  "results": {
    "tool_results": [{"name": "get_joints", "content": "{...}"}],
    "tool_errors": [],
    "verdict": {"approved": true, "score": 8, "feedback": ["Execution succeeded: 4 actions."]},
    "telemetry": [{"skill": "move_to_joints", "commanded": {"shoulder": 30.0}, "achieved": {"shoulder": 30.0}, "delta": {"shoulder": 0.0}}]
  },
  "human_feedback": {
    "rating": "needs_fix",
    "note": "Grip slipped; increase force next time.",
    "correction": {"gripper_force_pct": "+8"},
    "author": "operator",
    "ts": "2026-07-06T09:13:10Z"
  },
  "provenance": {
    "trace_id": "...",
    "structured_run_id": "...",
    "run_record_id": "...",
    "event_count": 24,
    "source": "auto"
  }
}
```

**Why bundles (not one big list):** discrete files give us (a) per-bundle **descriptions** for scannable retrieval, (b) portability for future "shared memory" across robots, (c) trivial deletion/decay, (d) clean git diffs during development. An `index.json` holds lightweight rows (`bundle_id`, `description`, `tags`, `created_at`, `verdict.approved`, `human_rating`) so the injector can rank without opening every file.

---

## 5. Pipeline designs

### 5.1 Pipeline 1 — Task Orchestration (extend, don't rewrite)

The orchestrator already owns the run loop. We add two **hooks** and one **context object** so collector/injector plug in without touching the governance logic.

**Changes**

- `orchestration/swarm.py`: introduce a small `RunContext` accumulator populated during `run()` (goal, brief, task_graph, recalled ids, draft, review, attempts, trace/run ids). This is assembled from data the method already has locally.
- Add two extension points:
  - `pre_task_hook(run_context) -> InjectionPayload` — called after `commander.accept_goal()` and **before** `planner.plan()`; default no-op returns empty payload.
  - `post_task_hook(run_context, result)` — called after `memory.remember()` / `_complete_run()`; default no-op.
- Wire the injector into `pre_task_hook` and the collector into `post_task_hook` (Section 6). Keep both optional (constructor-injected, default `None`) so existing tests and the deterministic swarm keep passing.
- `RobotService`: add a lightweight, thread-safe **telemetry ring buffer**. Wrap `move_to_joints`/`set_gripper`/`move_to_pose` to record `{skill, commanded, achieved, delta, ts}`. In `dry_run`, `commanded == achieved` (delta 0) — that is expected and documented; real deltas appear on hardware or via human correction. The executor/collector drains this buffer per run.

**Deliverable:** orchestrator emits a fully-populated `RunContext` and exposes both hooks; all current tests green.

### 5.2 Pipeline 2 — Memory Collector

**Purpose:** after every execution, assemble and persist one `MemoryBundle`. Everything except human feedback is captured automatically.

New modules:

- `memory/bundle.py` — the schema (Section 4).
- `memory/bundle_store.py` — `BundleStore(root="memory/bundles")` implementing:
  - `write(bundle) -> path` (atomic write: temp file + `os.replace`), and index upsert.
  - `read(bundle_id)`, `iter_index()`, `search(tags/keywords, limit)`, `delete(bundle_id)`.
  - Implements the existing `MemoryBackend` interface (`append_memory`, `recall_feedback`) so it can be dropped into `SwarmOrchestrator` alongside/behind the current store.
- `collector/memory_collector.py` — `MemoryCollector(bundle_store, feedback_prompter, describer)`:
  - `collect(run_context, result) -> MemoryBundle`
  - Maps `RobotExecutorAgent` output → `response`, verifier verdict + drained telemetry → `results`, brief/task_graph/injected ids → `context`.
  - Calls the **feedback prompter** (below) for `human_feedback`.
  - Calls the **describer** to generate `description` + `tags`.
- `collector/feedback_prompter.py` — pluggable feedback capture:
  - `CLIFeedbackPrompter` — interactive prompt at end of a run: rating (`good` / `needs_fix` / `bad`), free-text note, optional structured `correction` (e.g. `gripper_force_pct=+8`). Timeout → `None` (skips, still writes bundle).
  - `NoopFeedbackPrompter` — for automated/CI runs (records `human_feedback=None`).
  - `QueuedFeedbackPrompter` (stretch) — writes a "pending feedback" stub so a human can fill it in later and the bundle is patched. This satisfies "a pipeline which asks feedback, the rest recorded automatically."
- `collector/describer.py` — `DeterministicDescriber`: builds `description`/`tags` from goal + verdict + errors + human rating using deterministic templating (matches repo's no-LLM-by-default philosophy). Optional `LLMDescriber` behind a flag for richer summaries.

**Flow:**

```text
post_task_hook → MemoryCollector.collect():
  context   = from RunContext (goal, brief, task_graph, injected ids, config digest)
  response  = from draft (instruction_sent, tool_calls, transcript, attempts)
  results   = verdict + tool_results/errors + drained RobotService telemetry
  human     = FeedbackPrompter.request(run_context)        # asks the operator
  desc,tags = Describer.summarize(context, response, results, human)
  bundle    = MemoryBundle(...); BundleStore.write(bundle)
```

**Deliverable:** each run produces `memory/bundles/<id>.json` + updated `index.json`; human feedback captured via CLI; auto fields require zero human input.

### 5.3 Pipeline 3 — Memory Injector

**Purpose:** before a task, find the most relevant bundles and render them into the agent's working context so it "remembers what happened."

New module: `injector/memory_injector.py` — `MemoryInjector(bundle_store, ranker, renderer, k=3)`:

- `build_payload(goal, tenant_id) -> InjectionPayload`
- **Retrieve:** `bundle_store.search()` over `index.json` by keyword/tag overlap with the goal (reuse `MemoryStore._keywords` logic; upgrade path to embeddings noted in Risks).
- **Rank:** `injector/ranker.py` scores candidates by: keyword/tag overlap, recency (decay), and **priority boosts** for bundles that contain `tool_errors` or `human_feedback` with `rating != good` (we most want to remember failures and human corrections). Configurable weights.
- **Render:** `injector/renderer.py` turns the top-k bundles into a compact, deterministic block:
  ```text
  PRIOR LESSONS (most relevant first):
  1. [pick/gripper] Grip slipped on red cube → increase gripper force +8% (human).
  2. [motion] shoulder overshoot +3mm on tray approach → reduce step (auto delta).
  ```
- **Inject at two layers:**
  - *Planning/instruction layer (in scope for prototype):* payload text is passed into `recalled_feedback`, which the executor already folds in via `_compose_instruction`, and the planner already turns into an explicit "Apply recalled feedback" task. This is the lowest-risk, highest-reuse injection point.
  - *Parameter layer (documented, stretch):* structured `correction` fields (e.g. `+8% force`) could bias `RobotService` skill args deterministically. Out of scope for the 2-week prototype but the bundle schema already carries the data.
- The injector records which `bundle_id`s it used into `RunContext.context.injected_memory_ids`, so the collector closes the loop (we can later measure "did injecting bundle X help?").

**Deliverable:** before each run the agent receives a ranked, human-readable "prior lessons" block derived from real bundles, prioritizing prior errors and human feedback.

---

## 6. Interconnection (end-to-end)

```text
run(goal):
  brief = commander.accept_goal(goal)
  payload = injector.build_payload(brief.goal, tenant_id)      # PIPELINE 3
  recalled_feedback = payload.as_feedback_list()               # merges into existing recall
  task_graph = planner.plan(brief.goal, recalled_feedback)
  draft, review, attempts = retry_loop(...)                    # PIPELINE 1 (unchanged core)
  result = build_result(...); complete_run(...)
  collector.collect(run_context, result)                      # PIPELINE 2 (writes bundle)
```

Key contracts that keep the pieces decoupled:

- Collector and Injector both speak **only** `MemoryBundle` + `BundleStore`.
- Injector output is coerced into the existing `recalled_feedback: list[str]` channel → **no change** to `RobotExecutorAgent`/`RobotStateVerifierAgent` required for the prototype.
- Both hooks are optional and default to no-ops → deterministic swarm and existing test suite stay green.

---

## 7. Two-week schedule

Assumes ~2 engineers. "Owner" left blank for the team to assign. Each day lists **tasks**, **artifacts**, and **acceptance**.

### Week 1 — Data contract + Collector + Orchestration hooks

**Day 1 — Foundations & schema**

- Tasks: finalize `MemoryBundle` schema; create `memory/bundle.py`; add `memory/bundles/` layout + `.gitignore` for local bundles; ADR for "discrete bundles vs single list."
- Artifacts: `memory/bundle.py`, `docs/adr/0001-memory-bundles.md`.
- Acceptance: schema serializes/deserializes round-trip; unit test on (de)serialization.

**Day 2 — Bundle store**

- Tasks: implement `memory/bundle_store.py` (atomic write, index upsert, `search`, `read`, `delete`); implement `MemoryBackend` interface.
- Acceptance: write 100 bundles, index stays consistent; concurrent-write test passes; `search` returns by tag/keyword.

**Day 3 — Orchestrator hooks + RunContext**

- Tasks: add `RunContext`, `pre_task_hook`, `post_task_hook` to `orchestration/swarm.py`; thread through `robot_swarm.py`; keep hooks optional.
- Acceptance: existing `trash/tests/test_orchestrator.py` + robot orchestrator tests pass unchanged; new test asserts hooks fire with a populated `RunContext`.

**Day 4 — Telemetry capture in RobotService**

- Tasks: add thread-safe telemetry ring buffer + wrappers on `move_to_joints/set_gripper/move_to_pose`; `drain()` API; commanded/achieved/delta records.
- Acceptance: dry-run run yields telemetry rows with zero deltas; unit test forces a clamp and asserts commanded≠requested is captured.

**Day 5 — Collector v1 (auto fields only)**

- Tasks: `collector/memory_collector.py` + `DeterministicDescriber`; wire into `post_task_hook`; `NoopFeedbackPrompter` default.
- Artifacts: end-to-end run writes a complete bundle (human_feedback=None).
- Acceptance: `python -m orchestration.robot_cli "<goal>"` produces a valid bundle + index row; snapshot test on bundle contents.

**End of Week 1 milestone:** every orchestrated task auto-produces a discrete, described memory bundle. **No injection yet.**

### Week 2 — Human feedback + Injector + wiring + demo

**Day 6 — Human feedback pipeline**

- Tasks: `collector/feedback_prompter.py` (`CLIFeedbackPrompter` with rating/note/structured correction + timeout); optional `QueuedFeedbackPrompter` stub + patch-later flow.
- Acceptance: interactive run captures human note + correction into the bundle; timeout path writes bundle with `human_feedback=None`; CI uses Noop.

**Day 7 — Injector retrieve + rank**

- Tasks: `injector/memory_injector.py`, `injector/ranker.py`; keyword/tag retrieval over `index.json`; recency decay + failure/human-feedback priority boosts.
- Acceptance: given a seeded corpus, ranker returns error/human-corrected bundles ahead of routine successes; deterministic ordering test.

**Day 8 — Injector render + wire into orchestration**

- Tasks: `injector/renderer.py`; wire into `pre_task_hook`; merge payload into `recalled_feedback`; record `injected_memory_ids` back into `RunContext`.
- Acceptance: a second run on a related goal shows the injected "prior lessons" block in the instruction sent (assert via event log/trace); injected ids appear in the new bundle.

**Day 9 — End-to-end integration + eval harness**

- Tasks: full loop test (run A fails → human corrects → run B injects correction → verdict improves); tiny `scripts/mem_eval.py` comparing with-memory vs without-memory over N dry-run trials (fixed goal).
- Acceptance: integration test proves error/correction from run A is present in run B's context; eval script prints a with/without comparison table.

**Day 10 — Hardening, docs, demo**

- Tasks: config flags (enable/disable each pipeline, `k`, ranker weights, prompter type); bundle decay/cap policy; README section; record a short demo; write `docs/memory_pipelines_runbook.md`.
- Acceptance: `make demo` (or documented command) runs the full three-pipeline loop in dry-run; teammate can reproduce from the runbook.

**End of Week 2 milestone (Definition of Done):** an operator runs a task, gives feedback, and on the next related task the agents visibly act on the prior errors + human corrections — all captured as discrete, described bundles, with a repeatable dry-run demo and eval.

---

## 8. Testing strategy

- **Unit:** schema round-trip; `BundleStore` atomicity/index; ranker ordering; describer output; feedback prompter timeout.
- **Integration:** hooks fire with correct `RunContext`; collector writes a complete bundle from a real (injected-fake) executor; injector→executor instruction contains prior lessons.
- **End-to-end (dry-run):** fail → human correct → improve, asserted on bundle contents and verdict deltas.
- **Regression:** all current tests in `trash/tests/` stay green (hooks default to no-ops).
- **Eval:** `scripts/mem_eval.py` — with-memory vs without-memory over N trials on a fixed goal; report approval rate / avg score / attempts.

---

## 9. Config & flags (added to `RobotConfig`/orchestrator)

- `memory.collector.enabled` (default true)
- `memory.collector.feedback = cli | noop | queued` (default `noop` in CI, `cli` for operators)
- `memory.collector.describer = deterministic | llm` (default `deterministic`)
- `memory.injector.enabled` (default true)
- `memory.injector.k` (default 3)
- `memory.injector.weights = {overlap, recency, error_boost, human_boost}`
- `memory.bundles.root` (default `memory/bundles`)
- `memory.bundles.max_keep` / decay policy (default keep all for prototype)

---

## 10. Risks & open decisions

1. **Retrieval quality.** Keyword/tag overlap is a deterministic starting point (reuses `MemoryStore._keywords`). If precision is poor, upgrade the ranker to embeddings — schema and `BundleStore.search` are designed to allow this without touching collector/injector.
2. **Human-feedback friction.** A blocking CLI prompt slows autonomous runs. Mitigation: `QueuedFeedbackPrompter` + patch-later, plus timeout→skip.
3. **Dry-run has zero deltas.** Commanded==achieved in simulation, so the richest "delta" signal only appears on hardware or via human correction. The demo therefore leans on human feedback + forced-clamp cases.
4. **Safety.** Injecting corrections that bias force/offset must respect existing clamps (`joint_limit_deg`, `max_relative_target`). Prototype injects at the **text/instruction layer only**; parameter-layer biasing is explicitly deferred.
5. **Bundle growth.** No decay in the prototype; add a cap/decay policy before any long-running use.
6. **Tenancy.** Bundles carry `tenant_id`; injector must filter by tenant to avoid cross-tenant leakage. Covered by an integration test.

---

## 11. Deliverables checklist

- [ ] `memory/bundle.py` — `MemoryBundle` schema
- [ ] `memory/bundle_store.py` — discrete bundle store + index (`MemoryBackend`)
- [ ] `orchestration/swarm.py` — `RunContext` + `pre/post_task_hook`
- [ ] `lerobot_agents/robot_service.py` — telemetry ring buffer + `drain()`
- [ ] `collector/memory_collector.py`, `collector/feedback_prompter.py`, `collector/describer.py`
- [ ] `injector/memory_injector.py`, `injector/ranker.py`, `injector/renderer.py`
- [ ] `scripts/mem_eval.py` — with/without-memory eval
- [ ] Tests (unit + integration + e2e) and updated CI
- [ ] `docs/adr/0001-memory-bundles.md`, `docs/memory_pipelines_runbook.md`, README section
- [ ] Dry-run demo command

---

## 12. Related docs

- `docs/memory_agent_plan.md` — research framing (four pillars; episode schema is "pillar 0"; delta/feed analysis).
- `docs/memory_flow.md` — how recall/write work today.
- `docs/architecture.md` — commander-worker flow.
- `docs/production_open_ends.md` — safety/telemetry gaps (items #2, #7, #8) directly relevant here.

