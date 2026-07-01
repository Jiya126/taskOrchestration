# Robot Memory Agent — Plan & Integration Discussion

This document captures a working discussion about implementing the **"Memory Agent
for Robots"** research plan (June 2026) on top of the existing
`agent-orchestration-playground` + `lerobot_agents` stack driving a LeRobot
SO-101 arm.

It covers three things:

1. What the plan proposes (the four memory pillars).
2. How those pillars map onto the code we already have.
3. How memory gets **fed** (the RL-data-collection analogy) and the key design
   decisions that follow.

---

## 1. The core thesis

> **Reinforcement learning creates capabilities. Memory creates continuity.**
> RL teaches a robot *how to act*; memory helps it *remember what happened*.

Memory is positioned as the complement to RL, not a replacement:

| Memory | Reinforcement Learning |
|---|---|
| Stores experiences | Updates policies |
| Changes behavior through recall | Changes behavior through training |
| Can adapt after a single event | Typically requires many interactions |
| Explicit and inspectable | Often implicit in model weights |
| Easy to transfer between robots | Harder to transfer across embodiments |
| Reversible (delete memory) | Difficult to reverse learned behavior |
| Preserves continuity | Builds capability |

This inspectable / explicit / reversible framing aligns directly with the
playground's stated philosophy (deterministic, inspectable coordination — see
[`project_overview.md`](../project_overview.md)).

---

## 2. The four memory pillars

| Pillar | Core idea | Stores | Success criterion |
|---|---|---|---|
| **1. Experience Compression** | Don't store every episode; cluster similar ones into prototypes | Raw episodes → clusters → ~20 prototypes | 1000 episodes → ~20 prototypes, robot performs similarly |
| **2. Muscle Memory** | Remember *execution patterns*, not plans | Successful corrections, grasp / timing / force adjustments as procedural memory | Same plan, different execution, higher reliability |
| **3. Delta Memory** | Remember *corrections* (`observed − expected`), not absolute actions | `+3mm offset`, `−10% speed`, `+15% force` | Adapts faster using remembered corrections than remembered actions |
| **4. Shared Memory** | Experience belongs to the memory system, not the robot | Shared episode format + memory server + cross-robot retrieval | Robot A learns a correction, Robot B benefits with no retraining |

**How they connect (from the plan):**

- Experience Compression → *remember less*
- Delta Memory → *remember what changed*
- Muscle Memory → *remember how to move*
- Shared Memory → *remember once, use everywhere*

Each pillar has its own deliverables (episode store, compression engine,
prototype generator/retrieval; execution-trace logger, trace retrieval, bias
layer; delta extractor/store/retrieval/bias engine; shared episode format,
memory server, cross-robot retrieval, transfer evaluation).

---

## 3. How this maps onto the current system

The existing stack is already a **memory-in-the-loop orchestrator**, which is the
right skeleton for this plan.

- **Memory loop already exists.** `MemoryAgent.recall()/remember()`
  ([`agents/memory_agent.py`](../agents/memory_agent.py)) + `MemoryStore`
  ([`memory/memory_store.py`](../memory/memory_store.py)) implement
  *recall → execute → store*. Today they store **reviewer feedback keyed by goal
  keywords** — a prose-shaped version of the recall/store cycle the plan needs.
- **Robot execution path exists.** `RobotSwarmOrchestrator`
  ([`orchestration/robot_swarm.py`](../orchestration/robot_swarm.py)) swaps in
  `RobotPlannerAgent → RobotExecutorAgent → RobotStateVerifierAgent`, driving the
  `lerobot_agents` motion / gripper / state specialists on an SO-101, with
  `dry_run=True` as the safe default.
- **Feedback already loops back into execution.**
  `RobotExecutorAgent._compose_instruction`
  ([`agents/robot_executor.py`](../agents/robot_executor.py)) folds
  `recalled_feedback` into the goal — a primitive, in-episode version of Delta
  Memory already works.
- **Pluggable persistence + tenant isolation** ([`memory/base.py`](../memory/base.py),
  JSON / SQLite / Postgres) are the natural substrate for a Shared Memory server.

### Key gaps

- **Episode-centric vs. feedback-text-centric.** Memory today stores
  `{goal, reviewer_feedback, score, approved}`. All four pillars need a richer
  **episode record**: commanded vs. achieved joint states, gripper force, timing,
  success/failure, and context. This is already flagged as
  [`production_open_ends.md`](production_open_ends.md) item #8 ("No persisted
  robot telemetry"). **Designing the episode schema is effectively pillar 0** —
  nothing else works without it.

---

## 4. How memory gets fed (the RL analogy)

The user's question: *"How will I feed the memory? In RL we have data-collecting
sessions."*

The inputs look similar to RL; the **consumption model is fundamentally
different** — memory has no training step.

| | RL data collection | Memory feeding |
|---|---|---|
| **When** | Dedicated sessions, then offline | Continuously, *during* normal operation |
| **What you collect** | `(obs, action, reward)` transitions | `(context, commanded, achieved, outcome)` episodes |
| **Consumption** | Batch gradient update → weights | Write a record → recalled by lookup at runtime |
| **Label needed** | Reward signal | Success verdict (already produced by the verifier) |

In RL you collect, *then* train. With memory, the **write is the update** — every
executed goal can append one episode. The default mode isn't a session at all;
it's a side-effect of operating the robot ("continuity, not capability").

### Two layers — only one has the numbers

- **LLM / transcript layer** (`RobotExecutorAgent`): only *strings*
  (`tool_calls`, `tool_results`, transcript). Lossy. This is what
  `MemoryAgent.remember()` currently stores.
- **`RobotService` layer** ([`lerobot_agents/robot_service.py`](../lerobot_agents/robot_service.py)):
  where the real telemetry lives. `move_to_joints()` has both the **commanded**
  target (after `_sanitize_targets`) and the **achieved** state
  (hardware return value, or `get_joints()` / `get_tcp()` for observed).

> **Crucial pointer:** commanded-vs-achieved — i.e. the Delta Memory signal —
> only exists at the `RobotService` layer, not in the transcript. The feeding
> hook belongs there (wrap/log `move_to_joints`, `move_to_pose`, `set_gripper`),
> not in the executor. In `dry_run`, commanded == achieved (no error), so real
> deltas only appear on hardware or when injected by a human correction.

### Four ingestion modes (increasing "RL-session-likeness")

1. **Passive / online (default, mostly free).** Every
   `RobotSwarmOrchestrator.run(goal)` already ends in `MemoryAgent.remember()`.
   Promote it from "store feedback text" to "store a structured episode". Memory
   grows as you operate; no separate session.
2. **Verifier verdict = the label (already exists).**
   `RobotStateVerifierAgent.review()` produces `approved`/`score` — the label
   attached to each episode, letting muscle memory filter "store **successful**
   execution traces." Real tasks will eventually want a truer success signal
   (force / vision / human-confirm) than "a skill ran without erroring."
3. **Explicit collection sessions (the direct RL analog).**
   - **Teleop demonstrations** — LeRobot's native record pipeline into a
     `LeRobotDataset`; ingest those episodes as seed prototypes/deltas. Same rig
     as imitation learning, different destination.
   - **Scripted sweeps** — run the same task N times (even in `dry_run`), capture
     N episodes; that corpus is what Experience Compression clusters into ~20
     prototypes.
4. **Human-in-the-loop corrections.** Operator nudges the arm after a move
   ("actually +3mm"). That nudge *is* the delta — store `observed − expected`
   directly. Highest-quality Delta Memory source; no RL equivalent.

### The asymmetry to remember

The only pillar that genuinely needs an RL-style "session + offline pass" is
**Experience Compression** (accumulate episodes, then cluster). Delta, Muscle, and
Shared memory are all fed *incrementally per episode* — write-on-execute,
recall-on-lookup, no training loop.

---

## 5. Design pointers / open decisions

These are the tensions worth resolving before building:

1. **Episode schema first.** Anchor it on `RobotService`-level commanded/achieved
   + context + verifier verdict. This blocks all four pillars.
2. **Delta Memory is the cheapest, highest-leverage starting point** — we're
   already ~30% there (corrections are passed forward within a run). Promoting to
   *persisted, context-keyed deltas* is a small extension of
   `MemoryAgent`/`MemoryStore`, and it has the clearest single-arm demo.
   (Compression has a chicken-and-egg corpus problem; start elsewhere.)
3. **Where does memory inject into execution?**
   - Delta / Compression → at the **planning / instruction layer** (today's
     prompt-augmentation approach).
   - **Muscle Memory explicitly wants to live *below* planning** — biasing skill
     *parameters* after the LLM decides, not in the prompt. That's an
     architectural fork: prompt augmentation (easy, weak) vs. a deterministic
     parameter-bias interceptor around `RobotService` (closer to the paper's
     intent, more work).
4. **Compression similarity metric.** The repo is deliberately deterministic/
   inspectable. Clustering implies a feature space (trajectory features? task-
   context embeddings?) and method (k-means vs. DTW). Prefer **medoids** over
   centroids — they're inspectable and directly replayable.
5. **Safety collides with memory.** `production_open_ends.md` items #2 and #7:
   the retry loop re-executes physical motion; there's no e-stop / rollback /
   return-to-safe-pose. Memory that biases force/offset sharpens this. Any such
   memory needs clamping (existing `max_relative_target`, `joint_limit_deg` in
   `RobotConfig`) plus a confidence/decay model so stale deltas don't accumulate.
6. **Shared Memory ≈ tenant/server infra, but "embodiment-independent" is the
   hard part.** Cross-robot transfer is trivial for identical SO-101 arms; the
   research question only bites across *different* hardware (needs a normalized,
   hardware-agnostic episode format and likely a second robot type). Clarify demo
   scope: same-model fleet (easy, real) vs. genuine cross-embodiment.
7. **Evaluation harness is missing.** Every success criterion is comparative
   ("performs similarly", "adapts faster", "higher reliability"). A repeatable
   `dry_run` eval — fixed task, with-memory vs. without-memory, N trials — is
   required to prove any claim. Metrics today are in-memory and run-level only.

---

## 6. Suggested sequencing

1. **Episode schema + telemetry write hook** around `RobotService` motion methods
   (also closes `production_open_ends.md` #8).
2. **Delta Memory vertical slice** — extract/store/recall context-keyed
   corrections; smallest path to a working demo on one arm.
3. **Muscle-memory injection-layer decision** — prompt vs. parameter interceptor.
4. **Evaluation harness** — with/without memory comparison in `dry_run`.
5. **Experience Compression** — once a corpus exists, cluster into prototypes.
6. **Shared Memory** — scope per available hardware (same-model vs. cross-embodiment).

---

## Open questions for the next discussion

- Feed primarily from **teleop demonstration sessions** (RL-style, up front) or
  from **autonomous execution runs** (organic, in-loop)? This decides whether the
  first build is a `LeRobotDataset` ingestion script or a `RobotService`
  telemetry wrapper.
- Is more than one physical arm (or arm *type*) available? This determines whether
  Shared Memory is a real research target or just a serialization exercise.
- What is the real **success signal** for target tasks (verifier heuristic vs.
  force / vision / human-confirm)?
