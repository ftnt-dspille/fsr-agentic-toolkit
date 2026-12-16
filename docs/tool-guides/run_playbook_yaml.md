# `run_playbook_yaml`

## In one minute

`run_playbook_yaml` takes a playbook's YAML and proves it works: it checks the YAML, publishes it into a named collection, runs it, waits for the run to finish, and reads back what every step did. It replaces a hand-assembled chain of five tools that is easy to get wrong in the gaps. If the YAML fails the check, nothing is published. If the run fails, the answer already carries the diagnosis and the next repair call.

It writes to the box (it publishes a playbook and starts a run), so it is a write-tier tool and the agent's client asks before running it. Pass `cleanup=true` for a throwaway probe and it removes what it created.

```
run_playbook_yaml(yaml_text="<the playbook YAML>", inputs={"a": "40"}, cleanup=true)
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `yaml_text` | The playbook collection YAML. Required. |
| `playbook` | Which playbook to run when the YAML holds several. With one, it is picked for you; with several and no name, the answer is `blocked` and lists them. |
| `inputs` | Values for the playbook's declared inputs. They are sent as inputs to the run and, for the names the playbook declares, again as trigger values. Check the Start step's `result` in the answer to see exactly which names arrived. |
| `env` | Extra top-level trigger values. They win over anything the tool added. `force_debug` is always on so step results are recorded. |
| `record_uuid`, `module` | The record a record-scoped playbook should run on. |
| `answers` | For a playbook with a `manual_input` or approval gate: `{<prompt title or variable>: <value>}`. With answers the tool answers the gate and keeps waiting. |
| `timeout` | Seconds to wait for the run (default 120). |
| `overwrite_changed` | Discard live steps someone edited in the designer that the YAML lacks. Without it a conflicting publish stops. Use only when the user agrees those edits are discarded. |
| `cleanup` | Delete what this call created once the run is done. |

### What it does

1. **Gates the YAML** with the compile and reference check. Errors stop the call before anything is deployed; each one comes back as a finding "must fix before publishing", with a did-you-mean where the compiler has one. Warnings are listed under `unknowns`.
2. **Picks the playbook** to run (see `playbook`).
3. **Refuses a run that proves nothing.** A playbook that starts on a record (`start_on_create`, `start_on_update`, `start_on_delete`) and no `record_uuid` would fail inside FortiSOAR with "Record IRI is empty". The call stops with `blocked` and says to pass a test record or publish and create a matching one. A playbook with no trigger step gets a manual Start added, and the answer says so.
4. **Publishes** into its named, visible collection. It restores any rows an earlier delete left in the recycle bin first (the answer tells you), and fails closed when the box holds designer edits the YAML lacks.
5. **Triggers and waits.** With no `answers`, the wait ends at the first open `manual_input` or approval gate instead of running out the timeout; the gate (input id, options, fields) comes back under `data.pending_inputs` with a ready `answer_input(...)` call in `next`. On timeout it says the run is still going and offers `get_playbook_run(..., wait=true)`.
6. **Reads back** every step: name, status, duration and a preview of its result. For `set_variable` steps, whose own result is empty, it reads the values from the run's environment so you can see them.
7. **Looks for a green run that did nothing**: variables the YAML sets that came out empty, and steps that read a time window and returned zero rows. Each is reported under `unknowns`, and the status drops to `partial`.
8. **On failure** it runs [`debug_playbook_run`](debug_playbook_run.md) over the run and the YAML, attaches the diagnosis and offers `repair_playbook(follow_up=..., yaml_text=...)`.
9. **Cleans up** if asked. It deletes only the playbook(s) and collection this call created. If the collection already held other playbooks, it deletes nothing and says why. It does not clean up when the run never finished, so the playbook is not orphaned mid-run.

### What comes back

A run that failed (trimmed):

```json
{
  "id": "run_playbook_yaml-…",
  "status": "partial",
  "findings": [
    {"claim": "the playbook passes the compile and reference check", "evidence": ["e1"], "confidence": "high"},
    {"claim": "published 'AUDIT guide add' into collection 'AUDIT guide probe'", "evidence": ["e2"], "confidence": "high"},
    {"claim": "'AUDIT guide add' ended failed", "evidence": ["e3"], "confidence": "high"},
    {"claim": "cleanup removed what this call created", "evidence": ["e7"], "confidence": "high"}
  ],
  "next": [
    {"action": "repair_playbook(follow_up='debug_playbook_run-…', yaml_text=...)",
     "why": "apply the mechanical fixes from the diagnosis", "tier": 1}
  ],
  "data": {
    "collection": "AUDIT guide probe",
    "playbooks": ["AUDIT guide add"],
    "run": {
      "pk": "…", "status": "failed",
      "steps": [
        {"name": "Add", "status": "failed", "duration_ms": 77,
         "result": "{\"Error message\": \"CS-WF-5: Inappropriate use of Jinja key: 'dict object' has no attribute 'a' in Jinja template '{{ vars.input.params.a | int + 2 }}'.\"}"},
        {"name": "End", "status": "incipient", "result": "{}"},
        {"name": "Start", "status": "finished", "result": "{\"a\": 40, \"inputs\": {\"a\": 40}, …}"}
      ]
    },
    "debug_id": "debug_playbook_run-…",
    "diagnosis": ["The run failed at step 'Add': CS-WF-5: Inappropriate use of Jinja key: …"],
    "cleaned_up": true
  }
}
```

A YAML that fails the gate returns `status: blocked`, one finding per error, and `data.collection: null`. For example an unknown step type comes back as `must fix before publishing: unknown step type: 'set_varable' (at playbooks[0].steps[1].type) -- did you mean 'set_variable'?`.

### Reading the answer

- `answered`: the run reached a terminal state and succeeded, with nothing suspicious. `partial`: it ran but failed, timed out, is waiting on a person, or finished green with something empty. `blocked`: nothing was run (gate failure, ambiguous playbook, missing record, publish refused).
- `data.run.steps` is not in run order (the sample lists them alphabetically); read each step by `name` and `status`. A step that never ran shows `incipient`.
- `data.run.variables` holds what each `set_variable` step produced.
- The step named in a failure finding is the one to open first; `data.diagnosis` repeats the debug result's top claims.

### What it does not do

- It does not remove the playbook it published unless you pass `cleanup=true`: without it the collection and playbook stay on the box.
- It does not answer a gate for you unless you pass `answers`; a person's choice should come from the person.
- It does not prove behaviour on real data. A trial run is on the input you gave it.

### When to use it

To prove a playbook the agent just wrote, and after each repair. Use `cleanup=true` for probes. For a playbook that should keep existing, run it without `cleanup` or publish it with `publish_playbook` afterwards. To check the YAML without deploying, use [`build_playbook`](build_playbook.md) or `compile_playbook_yaml`.

See also: [`run_playbook_yaml` in the tool reference](../reference/tools.md#run_playbook_yaml), [`debug_playbook_run`](debug_playbook_run.md), [`build_playbook`](build_playbook.md), and the [playbook-authoring skill](../reference/skills/playbook-authoring.md).
