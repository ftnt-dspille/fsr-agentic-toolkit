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
  `diagnose_schedule(name=...)`: it reports a disabled schedule, a deleted or
  **switched-off (inactive) playbook** (the cron keeps firing, FortiSOAR starts
  no run, nothing errors), and a cron that never fired. For a triggered playbook,
  `get_playbook_yaml` shows `is_active`. An inactive playbook is fixed by
  republishing its own YAML (`get_playbook_yaml` -> `publish_playbook`), which
  sets `is_active: true` and changes no step.

## The repair loop

1. `debug_playbook_run(playbook_or_id=<name or run id>)`. Read its findings: the
   failing step, the run's own error, and the evidence.
2. Get the playbook's YAML with `get_playbook_yaml(playbook=<name>)`. It works for
   a playbook built or edited in the designer, holds only that playbook (with its
   uuids), and publishing it updates it in place without touching the collection's
   other playbooks. Never rebuild the YAML from memory or from what you published
   earlier: the box's copy is the one that broke.
3. `repair_playbook(follow_up=<the debug result id>, yaml_text=<that YAML>)`. It
   applies the fixes it knows (a doubled IRI, an unclosed `{{ ...`) and re-validates.
   **Do not hand-edit** what it fixed. A finding it returns as a hand edit names the
   step: make only that edit, then `compile_playbook_yaml`.
4. `publish_playbook` the repaired YAML.
5. Prove it with a **new** run that finishes and has its effect:
   - triggered on a record: a fresh test record, then `wait_for_playbook_run`;
   - scheduled: wait for the next fire (`diagnose_schedule(wait_for_fire=true)` or
     `last_playbook_run`), and only use `trigger_schedule_now` if the user allows a
     manual run.
   A run that started before the publish still has the old definition: it can fail
   once more, so judge by a run created after it.

Rules:

- Quote the run's own error; do not paraphrase a guess as the cause.
- When the user says they changed the playbook in the designer, the change is the
  cause until the evidence says otherwise: do not suspect the publish path.
- `diagnose_playbook_run` compares defined steps with what ran; use it when a run
  "finished" but skipped steps.
- If `debug_playbook_run` names no cause, report what it ruled out and stop: do not
  invent one.
