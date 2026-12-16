# `debug_playbook_run`

## In one minute

`debug_playbook_run` answers "why did this playbook not do what it should?" in one call. Give it a playbook name (or a run number) and it reads the run, finds the step that failed, quotes the error, and checks the playbook's own arguments for the likely root cause. When there is no failing run to read, it checks why a record trigger did not fire, or why a schedule did not start the playbook.

It only reads. Its answer includes an id, and `repair_playbook` takes that id to fix the playbook.

```
debug_playbook_run(playbook_or_id="Close stale alerts")
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `playbook_or_id` | A playbook name, a playbook uuid, or a run pk / task id (a run number such as `28141`). A name resolves to the playbook's **latest failed run**, or its latest run when none failed. |
| `run` | A specific run (pk or task id) when you do not want the default pick. |
| `yaml_text` | The playbook's YAML. Lets the tool re-render each step's Jinja against the run's own variables, and diagnose a playbook that has never run. |
| `record` / `module` | A record uuid or IRI (with `module` for a bare uuid). Checks why the record trigger did not fire when no run has started since the record. |
| `schedule` | A schedule name. Audits it: enabled, target playbook still exists, and whether it fired. |
| `run_limit`, `wait_for_fire`, `timeout` | Schedule audit only: how many recent runs to list (default 10), whether to poll until the schedule fires, and how long (default 360 seconds). |

At least one of `playbook_or_id`, `run`, `schedule` or `record` is required.

### What it does

1. **Resolves the run.** A run number is used as given. A name is looked up in the playbook's last 20 runs and the newest failed one is chosen; if none failed, the newest run. The answer says which (`resolved`). A playbook with no runs is reported as blocked, unless you passed `yaml_text`, in which case it is checked statically.
2. **Reads the run.** It reads the run with its per-step results and takes the failing step and its error text. A run that finished is reported as finished, and a run waiting on a manual input is reported with the pending input and the call that answers it.
3. **Re-renders the playbook's arguments.** With the playbook's Jinja and the run's own variables, every step argument is rendered again. The first one that does not render is named as the likely root cause; the runtime error is the symptom. A rendered value that shows up inside the runtime error (a URL, an id) is flagged too, and a doubled `/api/3/<module>//api/3/...` IRI is recognised and carries a machine-applicable fix for `repair_playbook`.
4. **Classifies connector failures.** If the failing step is a connector call and the error is a 401/403, an unreachable host or a missing configuration, the answer says it is a connector problem, not a playbook problem, and points at `healthcheck_connector` and `setup_connector` rather than at the playbook.
5. **Looks for quiet failures.** A step that finished but whose output reports HTTP 401 or similar (the run continued because the step ignores errors) is reported. A green run whose connector asked for a time window and got zero rows names the window as the suspect. A write refused with 403 names the module and the role grant that fixes it.
6. **Explains missing step errors.** A failed run with no step error or output usually means the box is not keeping step logs. The tool reads the box's log settings and says so, and offers `set_playbook_log_config`.
7. **Diffs the definition against the run** (`definition_vs_run`): which defined steps ran, which did not, and which failed.
8. **Checks the trigger or the schedule** when you pass `record` or `schedule`.

### What comes back

```json
{
  "id": "debug_playbook_run-0a4d838dfb89",
  "status": "answered",
  "findings": [
    {"claim": "The run failed at step 'Calc': CS-WF-8: The Jinja '{{ 1 / 0 }}' threw an error: 'division by zero'.",
     "evidence": ["e1", "e2"], "confidence": "high"}
  ],
  "evidence": {"e1": "run 28257", "e2": "step Calc"},
  "next": [
    {"action": "repair_playbook(follow_up='debug_playbook_run-0a4d838dfb89')",
     "why": "edit the step(s) named above, then verify", "tier": 3}
  ],
  "data": {
    "pb_execution": "28257",
    "playbook": "Demo broken playbook",
    "playbook_uuid": "<playbook uuid>",
    "run_status": "failed",
    "resolved": "latest failed run",
    "steps": [
      {"name": "Calc", "status": "failed", "step_type": "SetVariable",
       "error": "CS-WF-8: The Jinja '{{ 1 / 0 }}' threw an error: 'division by zero'."},
      {"name": "End", "status": "incipient", "step_type": "Connectors"},
      {"name": "Start", "status": "finished", "step_type": "cybersponse.abstract_trigger"}
    ],
    "definition_vs_run": {"not_reached": ["End"], "failing_step": "Calc"}
  }
}
```

### Reading the answer

- **`findings`** are the conclusions, highest confidence first. `evidence` is a map from id to *where to open it* (`run 28257`, `step Calc`); the long excerpt is left out because the claim already says it. A finding about an argument that does not render is the root cause; the finding about the failing step is the symptom.
- **`data.steps`** has each step once, with its status, step type and, for the failing one, its error. A step whose output only repeated the error, and the trigger's bare debug stub, are left out. `incipient` means the step was never reached.
- **`data.pb_execution`** is the run number. Pass it to `get_playbook_run(run_pk=...)` to read one step in full.
- **`definition_vs_run`** keeps only what `steps` does not already say (`not_reached`, `failing_step`, and `executed_not_defined` when the run ran steps the definition no longer has). Its `verdict` appears only when it differs from `data.run_status` (for example `no_definition`).
- **`status`**: `answered` when it has findings and nothing left unknown, `partial` when it has findings and also something it could not read (listed in `unknowns`) or could only check the playbook statically, `blocked` when there is nothing to read (no runs, unknown playbook).
- **`next`** lists the calls to make. `tier` is the safety tier of that call (1 read, 2 write, 3 destructive-class).
- **`id`** is what `repair_playbook` takes as `follow_up`. The server keeps it for the session.

When a record or schedule check ran, its answer sits under `data.trigger` or `data.schedule`, with each of its own keys kept as the check returned them.

### Former names

`debug_run`, `diagnose_playbook_run`, `diagnose_run`, `diagnose_trigger`, `diagnose_schedule` and `schedule_audit` still work. Called by an old name, the tool answers in that tool's old shape (for example `diagnose_run` returns the `definition_vs_run` block alone).

### What it does not do

It does not change the playbook, the box or the run. It cannot read a step's error when the box did not store one (it says why instead). It does not re-run the playbook; use `run_playbook` for that.

### When to use it

Right after a run failed, finished without its effect, or never started. A playbook that "stopped doing anything" is checked with `schedule=` or `record=`.

See also: [`repair_playbook`](repair_playbook.md), [`get_playbook_run`](../reference/tools.md#get_playbook_run), [`set_playbook_log_config`](set_playbook_log_config.md), [`verify_write`](verify_write.md), and the [debug-and-repair skill](../reference/skills/debug-and-repair.md).
