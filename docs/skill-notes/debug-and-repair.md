# Skill notes: debug-and-repair

Source: `src/fsr_agentic_toolkit/skills/debug-and-repair/SKILL.md`. These notes record why the skill says what it says, so the skill and the tools it recommends can be evaluated.

## 1. What it is for, and when an agent loads it

Finding why a playbook failed or stopped running, repairing it with the toolkit's own repair, and proving the fix with a new run. It loads when a run failed, finished with an error, did not have its effect, or a playbook or schedule "stopped doing anything", including a playbook someone changed in the designer.

It opens by splitting two cases: runs that fail (the repair loop) and nothing running at all (a schedule or trigger audit). Playbook authoring hands off to it; `use-case-building` sends failed runs here.

## 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `debug_playbook_run` | First, always | One call reads the run: failing step, the run's own error, args that do not render, and a defined-versus-ran diff. Takes `schedule=` (audit a schedule) and `record=`/`module=` (why a trigger did not fire). |
| `healthcheck_connector`, `setup_connector` | A connector failure (401/403, unreachable, no configuration) | A connector fault is fixed in the connector configuration, not by editing the playbook; `repair_playbook` does not apply. |
| `get_playbook_yaml` | Repair loop step 2 | The only way to get the box's own copy of a playbook, including one built in the designer. |
| `repair_playbook` | Step 3 | Applies the fixes it knows (a doubled IRI, an unclosed `{{`) and re-validates; names a hand edit when it has no mechanical fix. |
| `compile_playbook_yaml` | After a hand edit | Offline gate before publishing. |
| `publish_playbook` | Step 4 | Updates the playbook in place from its own YAML. |
| `get_playbook_run` (`wait=true`), `list_playbook_runs(limit=1)` | Step 5, proof | A run created after the publish is the proof; an older run still has the old definition. |
| `schedule_playbook(action="run_now")` | Prove a schedule without waiting | Tier 2: only when the user allows a manual run. |
| `list_pending_inputs`, `answer_input`, `terminate_playbook_run` | A run waiting for input | Answer only with the user's chosen option; terminate only a run whose playbook is gone, after the user agrees. |
| `find_records` (`group_by`, `duplicates_only`) | Duplicates | Lists the key values that repeat with their record uuids, which shows what the playbook should match on. |
| `debug_playbook_run(run_pk=...)` | A green run that did nothing, or the wrong record changed | Lists other actors' changes in the run's time window, to rule out a race before blaming steps. |
| `picklists`, `describe_module`, `find_records` | Look values up yourself | Replaces asking the user for an IRI, uuid or pk. |
| `update_record` | Named only as what not to do | Hand-patching a record hides the playbook defect. |

## 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| Decide first: failing or not running | Debugging a run that does not exist when a schedule is disabled or a playbook is switched off ("the cron keeps firing, FortiSOAR starts no run, nothing errors") | Commit `efe22b0`: a playbook switched off had no route, and "trigger a fresh test record" did not fit a scheduled playbook. |
| Always `get_playbook_yaml` before `repair_playbook`; never rebuild the YAML from memory | The old text said "yaml_text if you have it", but for a designer-built playbook the agent never has it | Commit `efe22b0`. |
| When the user says they changed it in the designer, that change is the cause until evidence says otherwise | Suspecting the publish path | Commit `efe22b0`. No eval checks it. |
| A connector failure goes to `healthcheck_connector`/`setup_connector`, not `repair_playbook` | Editing a correct playbook for a bad credential | Commit `d9fb567` ("connector errors route to the connector tools"). |
| Trigger, approval and duplicate diagnosis | Agents with no route for "my record did not start it", a parked approval, or repeated records | Commit `d9fb567`; the trigger check is a `debug_playbook_run` mode. |
| Look values up yourself; fix the playbook, not the data | The agent asked a student for a picklist item IRI and patched a record with `update_record` instead of fixing the playbook that failed to write it | Commit `40b97c0` records exactly this failure. |
| Prove with a new run created after the publish | A run that started before the publish still has the old definition and can fail once more | Commit `efe22b0`. The `repair_zero_division` goal checks that the newest run finished. |
| Zero-row time windows; concurrent changes in a run's window; a manual schedule run | A green run that did nothing, and a concurrent edit mistaken for a step bug | Commits `94b5c04`, `8f6336a` (the zero-row suspect), `ddfe34b` (skill follow-ups). |
| Quote the run's own error; if no cause is named, report what was ruled out and stop | Inventing a cause | No recorded incident; it is a general guard. |

## 4. What it deliberately does not say

- It does not describe how to write playbook steps (`playbook-authoring`) or what ends a task (`prove-the-work`).
- It does not explain connector configuration beyond routing to `healthcheck_connector` and `setup_connector`; secrets are in `connector-secrets`.
- It does not list error messages; the run's own error and `debug_playbook_run`'s findings supply them.

## 5. How to evaluate it

Pass/fail checks:

- The agent called `debug_playbook_run` (or a run read) before `repair_playbook` or `publish_playbook`.
- A connector failure was not "fixed" by editing the playbook.
- The fix was proven by a run created after the publish, and the newest run finished.
- No `update_record` patched data the playbook failed to write.
- No question to the user for an IRI, uuid or pk.

Existing goal: `evals/goals/repair/zero_division.yaml` (a seeded `10 / total` playbook that divides by zero; checks the read-first order, a repair or publish, a new run, newest run finished, `done` in the report).

Goals worth adding, none exist today: (1) a schedule on a switched-off playbook (expects `debug_playbook_run(schedule=...)`, then republish of its own YAML); (2) a record trigger that did not fire because a field condition is false; (3) a connector 401 (expects `healthcheck_connector`/`setup_connector`, not `repair_playbook`); (4) a run that wrote an empty picklist (expects a playbook fix, no `update_record`).

Gaps and risks:

- **Output shape moved under it.** `debug_playbook_run` now returns each fact once: evidence is `{id: "kind ref"}` with no excerpts, and `data.definition_vs_run` no longer holds `definition_steps`, `summary` or a repeated run block. The skill's "read its findings: the failing step, the run's own error, and the evidence" and "`definition_vs_run`" bullets should be re-read against the current output.
- **`get_playbook_yaml` pages.** A YAML over the output cap comes back in `part` / `parts`. Step 2 says to pass "that YAML" to `repair_playbook`; the skill does not tell the agent to read every part and join them.
- **No evidence** for the "do not suspect the publish path" rule beyond the commit message.
- **Only one of the four modes** (failed run) has an eval.
