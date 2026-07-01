# Memory Agent for Robots — Discussion & Implementation Notes

This document captures a planning discussion about implementing the **"Memory Agent
for Robots"** research plan (`memory agent for robots.pdf`, June 2026) on top of this
repository's LeRobot + agent-orchestration stack. It records the plan as understood,
how each piece maps onto the existing code, the open design decisions, and how memory
gets *fed* (the RL "data-collection session" analogy).

It is a **discussion artifact**, not a spec or a commitment. Nothing here has been
implemented.

---

## 1. The plan in one thesis

> **Reinforcement learning creates capabilities. Memory creates continuity.**
> RL teaches a robot *how to act*; memory helps it *remember what happened*.

Memory is positioned as the complement to RL, with deliberately opposite properties:

| Memory | Reinforcement Learning |
|---|---|
| Stores experiences | Updates policies |
| Changes behavior through recall | Changes behavior through training |
| Can adapt after a single event | Typically requires many interactions |
| Explicit and inspectable | Often implicit in model weights |
| Easy to transfer between robots | Harder to transfer across embodiments |
| Reversible (delete memory) | Difficult to reverse learned behavior |
| Preserves continuity | Builds capability |

## 2. The four pillars

The plan decomposes "robot memory" into four independent research pillars.

| # | Pillar | Core idea | Stores | Success criterion |
|---|---|---|---|---|
| 1 | **Experience Compression** | Don't store every episode; cluster similar ones into prototypes | Raw episodes → clusters → ~20 prototypes | 1000 episodes → ~20 prototypes, robot performs similarly |
| 2 | **Muscle Memory** | Remember *execution patterns*, not plans; live **below** planning | Successful corrections, grasp / timing / force adjustments as procedural memory | Same plan, different execution, higher reliability |
| 3 | **Delta Memory** | Remember *corrections* (`observed − expected`), not absolute actions | `+3mm offset`, `−10% speed`, `+15% force` | Adapts faster using remembered corrections than remembered actions |
| 4 | **Shared Memory** | Experience belongs to the memory system, not the robot | Shared episode format + memory server + cross-robot retrieval | Robot A learns a correction, Robot B benefits with no retraining |

**How they connect (slide 13–14):**

- Experience Compression → *remember less* (reduce memory volume)
- Delta Memory → *remember what changed* (store only corrections)
- Muscle Memory → *remember how to move* (successful execution habits)
- Shared Memory → *remember once, use everywhere* (portable experience)

## 3. How it maps onto the existing system

The `agent-orchestration-playground` is already a **memory-in-the-loop orchestrator**,
which is the right skeleton for this plan.

| Plan needs | Already exists | File(s) |
|---|---|---|
| Recall-before-act → execute → store-after loop | `MemoryAgent.recall()/remember()` + keyword-based `MemoryStore` | `agents/memory_agent.py`, `memory/memory_store.py` |
| Robot execution path (motion / gripper / state) | `RobotSwarmOrchestrator` driving `lerobot_agents` specialists on an SO-101 | `orchestration/robot_swarm.py`, `lerobot_agents/capabilities/*` |
| Corrections fed back into the next execution | Retry loop folds `recalled_feedback` into the next instruction | `agents/robot_executor.py` (`_compose_instruction`) |
| Success label / verdict | `RobotStateVerifierAgent.review()` → `approved` / `score` / `feedback` | `agents/robot_verifier.py` |
| Pluggable, durable persistence | JSON / SQLite / Postgres backends behind a common interface | `memory/base.py`, `memory/*_store.py` |
| Multi-tenant substrate for a shared server | Tenant isolation + job queue + worker pool | `orchestration/tenant.py`, `orchestration/queue.py` |
| Safe default | `dry_run=True` everywhere; joint clamps | `lerobot_agents/config.py` (`RobotConfig`) |

**Net:** the orchestration, recall/store cycle, retry feedback, success verdict, and
persistence are already present. What's missing is the **episode/telemetry data model**
and the **memory-specific logic** (compression, delta extraction, execution bias).

## 4. Design pointers / open decisions

These are the tensions worth resolving before building.

1. **Episode schema is "pillar 0."** Today memory stores `{goal, reviewer_feedback,
   score, approved}` — prose-shaped. All four pillars need a richer **episode record**:
   commanded vs achieved joint states, gripper force, timing, success/failure, and
   context (object, pose). This is exactly `production_open_ends.md` item #8 ("no
   persisted robot telemetry"). Nothing else works without this.

2. **Start with Delta Memory.** It's the cheapest, highest-leverage pillar and you're
   ~30% there already (corrections are passed forward within a run). Promoting that to
   *persisted, context-keyed deltas* is a small extension. Compression, by contrast,
   needs a corpus first (chicken-and-egg).

3. **Where does memory inject — prompt layer vs. parameter layer?**
   - Delta / Compression naturally inject at the **planning/instruction layer**
     (text fed to the LLM supervisor — today's approach).
   - **Muscle Memory explicitly wants to live *below* planning** (slide 7): bias the
     *skill parameters* (e.g. `move_to_pose` args, force) **after** the LLM decides.
     That's a deterministic shim around `RobotService`, not a prompt tweak.
   - Decision: is muscle memory a prompt augmentation (easy, fits today) or a real
     parameter-bias interceptor (closer to the paper, more work)?

4. **Compression needs a similarity/clustering choice** the deterministic playground
   currently avoids. Define the feature space (trajectory features? task-context
   embeddings?) and method (k-means? DTW on joint curves?), and whether prototypes are
   **centroids or medoids** (medoids are more inspectable and directly replayable).

5. **Safety collides with this plan.** `production_open_ends.md` items #2 and #7: the
   retry loop **re-executes physical motion**, with no e-stop / rollback / return-to-safe-pose.
   Memory that biases force/offset sharpens this risk. Any such memory needs clamping
   (`max_relative_target`, `joint_limit_deg` already exist) plus a confidence/decay model
   so stale deltas don't accumulate.

6. **"Shared / cross-embodiment" scope.** Cross-robot transfer is trivial for identical
   SO-101 arms; the research question ("transfer independently of embodiment") only gets
   interesting across *different* hardware. Clarify the demo scope: same-model fleet
   (easy, real) vs. genuine cross-embodiment (needs a normalized, hardware-agnostic
   episode format and likely a second robot type).

7. **An evaluation harness does not exist yet.** Every success criterion is comparative
   ("performs similarly", "adapts faster", "higher reliability"). A repeatable eval loop
   in `dry_run` — fixed task, with-memory vs without-memory, N trials — is required to
   prove any claim. Current metrics are in-memory and run-level only.

## 5. How memory gets fed (the RL "data-collection session" analogy)

The key insight: **memory has no training step**, so feeding it resembles RL data
collection on the *input* side but differs entirely on *consumption*.

| | RL data collection | Memory feeding |
|---|---|---|
| When | Dedicated sessions, then offline | Continuously, *during* normal operation |
| What | `(obs, action, reward)` transitions | `(context, commanded, achieved, outcome)` episodes |
| Consumption | Batch gradient update → weights | Write a record → recalled by lookup at runtime |
| Label | Reward signal | Success verdict (already have one) |

In RL you collect *then* train. With memory, **the write is the update** — each executed
goal can append one episode.

### Two layers — only one has the numbers

- **LLM / transcript layer** (`RobotExecutorAgent`): only *strings* (`tool_calls`,
  `tool_results`, transcript). Lossy. This is what `MemoryAgent.remember()` stores today.
- **`RobotService` layer** (`lerobot_agents/robot_service.py`): the real telemetry.
  `move_to_joints()` knows both the **commanded** target (after `_sanitize_targets`) and
  the **achieved** state (hardware return, or `get_joints()` / `get_tcp()`).

**Pointer:** commanded-vs-achieved — the Delta Memory signal — exists only at the
`RobotService` layer, so the feeding hook belongs there (wrap `move_to_joints`,
`move_to_pose`, `set_gripper`), **not** in the executor. In `dry_run`,
commanded == achieved (no error), so real deltas appear only on hardware or via human
correction.

### Four ingestion modes (increasing "RL-session-likeness")

1. **Passive / online (default, mostly free).** Each `RobotSwarmOrchestrator.run(goal)`
   already ends in `MemoryAgent.remember()`. Promote it from "store feedback text" to
   "store a structured episode." Memory grows as you operate — no separate session.

2. **Verifier verdict = the label (exists).** `RobotStateVerifierAgent.review()` already
   yields `approved`/`score`. That's the label that lets Muscle Memory keep only
   *successful* traces. A truer success signal (force / vision / human-confirm) is better
   long-term than "a skill ran without erroring."

3. **Explicit collection sessions (the direct RL analog).**
   - **Teleop demonstrations** — LeRobot's native record pipeline into a
     `LeRobotDataset`; then *ingest* those episodes as seed prototypes/deltas. Same rig
     as imitation learning, different destination.
   - **Scripted sweeps** — run the same task N times (even in `dry_run`), capture N
     episodes; that corpus is what **Experience Compression** clusters.

4. **Human-in-the-loop corrections.** Operator nudges the arm after a move ("+3mm").
   That nudge *is* the delta — store `observed − expected` directly. Highest-quality
   Delta source; no RL equivalent.

### The asymmetry

Only **Experience Compression** needs an RL-like "accumulate then offline pass" (cluster
episodes into prototypes). **Delta, Muscle, and Shared** are fed incrementally per
episode — write-on-execute, recall-on-lookup, no training loop.

## 6. Suggested first decisions

1. **Episode schema + telemetry** — blocks everything; anchor on `RobotService`-level
   commanded/achieved + context + verdict (also closes `production_open_ends.md` #8).
2. **Delta Memory as the first vertical slice** — smallest path to a working demo.
3. **Muscle-memory injection layer** — prompt augmentation vs. parameter interceptor.
4. **Shared / cross-embodiment scope** — driven by how many arms / arm types exist.

### Two open questions that shape the build order

- **Feed primarily from teleop demonstration sessions (RL-style, up front) or from
  autonomous execution runs (organic, in-loop)?** → decides whether the first artifact
  is a `LeRobotDataset` ingestion script or a `RobotService` telemetry wrapper.
- **More than one physical arm (or arm type) available?** → decides whether Shared Memory
  is a real research target or just a serialization exercise.

---

## Related documentation

- `docs/production_open_ends.md` — gaps between this playground and a production robot
  system (safety, durability, telemetry); items #2, #7, #8 are directly relevant here.
- `project_overview.md` — agent contracts, orchestration loop, customization paths.
- `docs/memory_flow.md` — how recall and persistence work today.
