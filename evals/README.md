# Robot Eval Mode

Eval mode runs the normal robot orchestration pipeline, prints a compact summary,
asks for human labels, appends one JSONL record, and prints cumulative metrics.

## Run

```bash
python3 -m orchestration.robot_cli --eval
```

For one goal:

```bash
python3 -m orchestration.robot_cli --eval --goal "move 10cm upwards"
```

By default records are appended to:

```text
evals/runs.jsonl
```

Override with:

```bash
python3 -m orchestration.robot_cli --eval --eval-output evals/my_run.jsonl
```

## Human Labels

After each goal, eval mode asks for:

- Expected tools.
- Forbidden tools.
- Memory relevance for every recalled memory: `relevant`, `irrelevant`, or `harmful`.
- True task success: `yes`, `partial`, or `no`.
- Final response accuracy: `accurate`, `semi-accurate`, `misleading`, or `wrong`.
- Optional note.

## Metrics

Metrics are computed cumulatively from the JSONL file:

- `memory_precision_at_k`
- `memory_noise_rate`
- `irrelevant_memory_count`
- `retry_improvement`
- `retry_success_rate`
- `task_success_rate`
- `tool_precision_rate`
- `forbidden_tool_rate`
- `approval_precision_rate`
- `approval_recall_rate`
- `average_attempts`
- `final_response_accuracy`

Use these labels to tune memory retrieval: promote relevant memories, suppress
harmful memories, and add regression tests for recurring failures.
