---
name: debug-and-repair
description: >-
  Find why a FortiSOAR playbook failed or stopped running and fix it with the
  toolkit's own repair, then prove the fix with a new run. Use when a playbook
  run failed, finished with an error, did not have its effect, or a playbook or
  schedule "stopped doing anything" -- including a playbook someone changed in
  the designer.
---

# Debugging and repairing a playbook

## First: is it failing, or not running at all?

- **Runs fail or misbehave** -> the repair loop below.
- **Nothing runs** -> nothing to debug yet. For a scheduled playbook call
  `debug_playbook_run(schedule=...)`: it audits the schedule and reports a disabled schedule, a deleted or
  **switched-off (inactive) playbook** (the cron keeps firing, FortiSOAR starts
  no run, nothing errors), and a cron that never fired. For a triggered playbook,
  `get_playbook_yaml` shows `is_active`. An inactive playbook is fixed by
  republishing its own YAML (`get_playbook_yaml` -> `publish_playbook`), which
  sets `is_active: true` and changes no step.

- **A record trigger did not fire** -> `debug_playbook_run(playbook_or_id=..., record=..., module=...)` (the trigger check runs when no run has started since the record).
  It checks the playbook is active, the trigger's module and kind against the record,
  each field condition (the first false one names the record's value and the expected
  one), and whether a run started after the record. `cannot evaluate` means the record
  alone cannot decide that condition (e.g. `changed`); it is not a pass.
- **A run is waiting** (`awaiting input`) -> `list_pending_inputs(run=<pk>)`, then
  `answer_input` with the user's chosen option, and `inputs={<field>: <value>}` for any form field the
  gate lists (answer only after they choose). A run whose playbook was deleted will never resume: cancel it
  with `terminate_playbook_run(run_pk=<pk>)` after the user agrees.
- **It is making duplicates** -> `find_records(module=..., group_by=<key>, duplicates_only=true)` lists the key
  values that repeat with their record uuids. The key that repeats shows what the
  playbook or ingestion must match on before it creates a record.

- **A green run that did nothing** -> read the run's `unknowns`. A connector step that finished
  with 0 rows from a time-window parameter is named as a suspect: check the window renders to the
  form the connector wants (the box has no now function; use `arrow.utcnow()...int_timestamp` or
  `'%s' | strftime`). A changed record during the run: `debug_playbook_run(run_pk=<pk>,
  window_seconds=<n>)` lists the other actors' changes in the run's window.
- **A scheduled run that should have fired** -> `schedule_playbook(action="run_now", name=<schedule>)` fires it
  once to prove the steps (tier 2: the user must allow it), then read the run it created.

## The repair loop

1. `debug_playbook_run(playbook_or_id=<name or run id>)`. A name means its latest
   failed run. Read its findings (each cites evidence ids: the run, the step) and `data`:
   the failing step, the run's own error and the steps that ran. A **connector** failure (401/403, unreachable host, missing configuration)
   is answered with `healthcheck_connector` and `setup_connector` (with its `config_id`),
   not by editing the playbook: do not run `repair_playbook` for it.
2. Get the playbook's YAML with `get_playbook_yaml(playbook=<name>)` (not sure of the exact
   name? `list_playbooks(match=<words>)` finds it). It works for
   a playbook built or edited in the designer, holds only that playbook (with its
   uuids), and publishing it updates it in place without touching the collection's
   other playbooks. Never rebuild the YAML from memory or from what you published
   earlier: the box's copy is the one that broke. A long YAML comes in parts (`part` and `parts`
   in the answer): call again with `part=2`, `3`... and join every part's `yaml_text` in order
   before you edit it.
3. `repair_playbook(follow_up=<the debug result id>, yaml_text=<that YAML>)`. It
   applies the fixes it knows (a doubled IRI, an unclosed `{{ ...`) and re-validates.
   **Do not hand-edit** what it fixed. A finding it returns as a hand edit names the
   step: make only that edit, then `compile_playbook_yaml`.
4. `publish_playbook` the repaired YAML.
5. Prove it with a **new** run that finishes and has its effect:
   - triggered on a record: a fresh test record, then `get_playbook_run(playbook=..., wait=true)`;
   - scheduled: wait for the next fire (`debug_playbook_run(schedule=..., wait_for_fire=true)` or
     `list_playbook_runs(limit=1)`), and only use `schedule_playbook(action="run_now")` if the user allows a
     manual run.
   A run that started before the publish still has the old definition: it can fail
   once more, so judge by a run created after it.

## Look values up yourself; fix the playbook, not the data

- Never ask the user for a picklist item IRI, a uuid, or a pk. Look it up: `picklists(name=<list>)` lists a
  picklist's items, `picklists(name=<list>, value=<friendly value>)` resolves one to its IRI, and
  `describe_module(module=..., match=<field>)` shows a field's allowed values. `find_records` finds the record.
  Ask the user only for what only they can decide (which value is right), and give them the friendly text.
- When the run wrote a wrong or empty value, the cause is in the playbook (the reference, the value or the
  step that writes it). Repair that and publish it. Do not `update_record` the data it failed to write unless
  the user asks for that one record: a hand-patched record hides the defect from the next alert.

Rules:

- Quote the run's own error; do not paraphrase a guess as the cause.
- When the user says they changed the playbook in the designer, the change is the
  cause until the evidence says otherwise: do not suspect the publish path.
- `debug_playbook_run` also diffs the defined steps against the run (`data.definition_vs_run`: the failing step and the steps not reached); use it when a run
  "finished" but skipped steps.
- A run whose effect is missing or that changed the wrong record may have raced a concurrent edit:
  `debug_playbook_run(run_pk=<pk>, window_seconds=<n>)` lists the record changes made by other
  actors while the run was going. Check it before you blame the steps.
- To prove a scheduled playbook without waiting for its cron, `schedule_playbook(action="run_now", name=<schedule>)`
  fires it once; it is a tier-2 action, so the user must allow it. Then read the run it created.
- If `debug_playbook_run` names no cause, report what it ruled out and stop: do not
  invent one.
