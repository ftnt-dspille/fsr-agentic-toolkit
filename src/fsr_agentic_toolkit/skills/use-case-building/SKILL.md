---
name: use-case-building
description: >-
  Turn a plain-language FortiSOAR use case ("track lost laptops and raise an
  alert", "reconcile assets against the CMDB") into a working, proven build: plan,
  module, connectors, playbook, and tests on positive and negative records. Use
  when asked to stand up, automate or build a use case end to end.
---

# Building a use case end to end

Practice: build the smallest thing that meets the goal, reuse what the box already
has, make every trigger as narrow as the goal, and count the use case done only when
a realistic record produces its effect and a non-matching record does not. Each step's
result feeds the next. Keep the cadence of questions low: ask only for what the box
cannot tell you.

## Steps

1. **Plan.** `plan_use_case(use_case=<the user's sentence>)`. With an archetype, read its
   confidence and the `pending` parameters; ask only for pending values the box cannot
   supply. With no archetype (`archetype` null), build from the box in the steps below.
   Restate the plan as a short list before building.
2. **Survey.** `survey_box(goal=..., modules=[...])`: existing modules, fields, picklists,
   connectors. Reuse an existing module or connector over creating one.
3. **Module.** Need a new one? Follow `module-building`: `provision_module` with
   `check_only=true`, then the same call without it after the user agrees. Publish takes minutes; let it finish.
4. **Connectors.** `list_connectors(match=[...the plan's connectors], health=true)`: installed,
   configured and healthy in one call (survey_box warmed the health). Missing or failing: follow `connector-secrets` (references only).
   **No connector exists for the product** (any non-Fortinet product, or one we have not built):
   use `generic-http` for its API or `ssh-v2` for a shell. See `no-connector.md` in `playbook-authoring`. Do not report the use case as impossible.
5. **Playbook.** Follow `playbook-authoring`: `compile_playbook_yaml(goal, yaml_text, modules)` until
   it is ready, then `publish_playbook`. Use `overwrite_changed=true` only when the user agrees
   to discard UI edits the YAML lacks.
6. **Prove, both ways.** An on-create trigger fires for a record that is created, not one that is
   updated: the positive test is a new record with the prefix the user gave. Updating an existing
   record proves nothing about an on-create trigger. Create a positive record (should trigger) and a negative record (should
   not). For the positive one: `get_playbook_run(playbook=..., wait=true)`, then `verify_write` on the
   record and on whatever it should have produced. For the negative one: `get_playbook_run(playbook=..., since=<time it was created>)`
   must report no run, and its fields must be unchanged (`verify_write`).
7. **Package it** when anyone else will run it (a demo, a hand-over, a customer): follow
   `packaging.md`. Setup, Reset and Verify playbooks in the same collection, an integrations list,
   a guide with the exact clicks, a picture per guide step, and one rehearsal in the UI from a fresh Reset.
8. **Report.** What was built (module, fields, playbook, connectors), the test records and their
   proof, what is still manual or assumed, and the list of test objects, with an offer to delete them.

## Decisions and failures

- Playbook run `failed` or `partial`: use `debug-and-repair`. Do not call the use case done.
- A connector needs a credential the user has not set: stop at that step and say which
  reference to set. Do not invent a mock to get past it and call it working.
- Scheduling: `schedule_playbook` only with the user's cadence. `schedule_playbook(action="run_now")` only when the
  user allows a manual run.
- Anything that changes data beyond the use case (bulk updates, containment, deletes): ask first,
  with the exact change.
- Use case says "raise an alert" but no alerts module exists: report that, do not fake it with a
  comment.

## Never

- Never mark a playbook done on its publish response: it needs a run and a read-back.
- Never test only the positive case when the trigger has a condition.
- Never give test records generic names; use the prefix the user gave.
- Never hand over a guide that has not been walked in the UI from a fresh Reset, or whose record ids
  come from an older run.
- Never leave a schedule and a manual run able to process the same item twice (`packaging.md`).
