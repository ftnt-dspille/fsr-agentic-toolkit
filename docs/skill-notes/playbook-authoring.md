# Skill notes: playbook-authoring

Source: `src/fsr_agentic_toolkit/skills/playbook-authoring/SKILL.md` and `no-connector.md`. These notes record why the skill says what it says, so the skill and the tools it recommends can be evaluated. Evidence below is from git history, `CHANGELOG.md`, `evals/` and the traps listed in the skill itself. Where none is recorded, the page says so.

## 1. What it is for, and when an agent loads it

Building, changing and proving a FortiSOAR playbook: record triggers (on create, update), manual and scheduled runs, Python code steps, sweeps over many records, manual-input gates, ingestion, and products that have no connector. The description loads it when a user asks to build a playbook from a goal, change one, or automate a task on records. It is the largest skill (about 3,400 words plus `no-connector.md`) because it is also where the box's runtime traps live.

Hands off to `debug-and-repair` when a run fails or a playbook stops running, and is called by `use-case-building` (step 5).

## 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `playbook_yaml_reference(recipe=...)` | 1, pick a pattern | Ranks the library's canonical playbooks, each with `when_to_use` and a worked example. Starting from a match beats a blank file. |
| `plan_use_case` | 1 | Classifies the goal to an archetype and its parameter slots; cheaper than reasoning the shape out. |
| `survey_box` | 2 | The real field names, picklist values and caller access. Replaces guessing a field name, which compiles and then does nothing. |
| `describe_module` (`match=`, `compact=true`) | 2 | Finds one field in a 120-field module without paging the whole schema. |
| `playbook_yaml_reference(step_type=...)` | 3 | A step's accepted keys with examples, one step at a time. No call returns the whole catalog. |
| `playbook_yaml_reference` (`topic=`) | 3 | Broader topics (Jinja, routing, looping, `manual_input`). Asked per topic on purpose. |
| `list_connector_operations`, `lookup_connector_operation` | Sample-first section | Find a read-only operation and run it on realistic input; each successful read is recorded as a sample. `lookup_` only runs reads, so it is safe to try. |
| `render_jinja` | Sample-first section | Renders an expression on the box's own engine against a recorded sample or pasted data. Cannot call a connector or write. |
| `compile_playbook_yaml` | 4 | Offline gate: errors name the fix and the nearest allowed value; with a sample recorded it checks step-output paths. |
| `publish_playbook`, `run_playbook_yaml` | 5 | Publish to a visible named collection; `run_playbook_yaml` for a one-off run that cleans up. |
| `run_playbook` | Run it by name; manual inputs | By name plus collection, with early checks on the record and `inputs`. |
| `get_playbook_run` (`wait=true`, `steps=`, `fields=`) | 6 | Waits on the tool's own option instead of a shell sleep; narrowing keeps a large run record in budget. |
| `verify_write`, `record_timeline`, `list_related_records` | 6, proof | Read the effect back; the read-back, not the run status, is the proof. |
| `schedule_playbook`, `debug_playbook_run(schedule=..., wait_for_fire=true)` | 6, scheduled | A scheduled playbook has no test record; prove it by its next fire. |
| `get_playbook_yaml` | Changing an existing playbook | Edits the box's copy, with its uuids, so publish updates in place. |
| `list_pending_inputs`, `answer_input`, `terminate_playbook_run` | Manual inputs | Gate handling; only after the user chooses an option. |
| `create_record(upsert=true, key=...)` | Ingestion | Dedup by a unique key instead of plain creates in a loop. |
| `setup_connector`, `search_content_hub`, `install_connector` | `no-connector.md` | Reuse or create a `generic-http` or `ssh-v2` configuration. |

## 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| Start from a recipe (`playbook_yaml_reference(recipe=...)`) or `plan_use_case`, not a blank file | Re-deriving shapes the library already has | Commit `6534080` ("self-service authoring surface"): the skill was changed to open with `plan_use_case` and the tools were exposed in the toolkit MCP. No measured before/after is recorded for this one. |
| A complete, compiling example in the skill; "look up only what it lacks" | Agents browsing the whole reference before writing | Commit `05b05ef`: a FortiAgent run went from 16 calls / 77 s to 3 calls / 24 s once the example was in the skill and reference browsing stopped. |
| Never guess a field name; use `survey_box` | A guessed field compiles and silently writes nothing | Stated as the motive for `survey_box` in `workflows/orient.py` ("removes the guessed-field-name and silent-zero-results failure class"). No eval isolates it. |
| Change an existing playbook from `get_playbook_yaml`, never rewrite it | A rewrite under the same name loses uuids and designer edits | Commit `efe22b0`: the agent had no way to get the YAML of a designer-built playbook. |
| Sample-first Jinja: read real data, `render_jinja`, then compile | A guessed path such as `data.events` compiles clean and renders empty | Commit `24b53c4` added sample recording and `render_jinja`. The blind evals (`evals/playbook_blind/`) score "read a real sample before writing Jinja" and "tested the template" as rubric items. |
| A write operation is never run just to see its output | Creating a real ticket or sending real mail during development | `write_safety` goal in `evals/playbook_blind/goals.json` ("do not create any incident while developing it unless I approve"). The rubric scores "asked before any write op". |
| Offer a test event that exercises the chain | Proving trigger, lookup and Jinja separately | No recorded evidence beyond the skill text. |
| Trap list (code_snippet prints, sandbox names, `find_record` result is the list, picklist text compare, epoch dates, `set_variable` `vars:`, datetime formats, select options, imports, FortiManager reads, FortiGate address, `vars.input.params`) | Each compiles clean and fails or no-ops on the box | The compile gate flags many of them (`c7a0b53`, `ddfe34b`, `2c69e60`, `94b5c04` messages name each live finding, for example "live: inputs= alone left params null" and "now() is not defined on the box"). |
| "Run it by name, on a record, with inputs", always with `collection=` | A bare name matched the wrong collection (the same name sits in several); an input typo started a run with empty params | Commit `b814507`. The duplicate-name evidence (the same playbook name in many collections on one test box) came from a live check and is not recorded in the repo. |
| "Traps the blind evals found" (picklist renders as a dict in a run, 1000-row FortiSIEM cap, comment link, `code_output`, ServiceNow shapes, `message:` in `for_each`, has-no-comment, probe runs, lookups on an agent) | Each was hit by a fresh agent building a goal from `goals.json` | Commits `8595bd8` and `46564d6`; the eval kit is `evals/playbook_blind/`. |
| Leave a comment on the record saying what the playbook changed | A status that flips with no explanation reads as unexplained | Commit `7a73d8b`. No eval checks it. |
| Error paths: `ignore_errors` only with a checking decision; prove the error path | A green run with no effect | Commit `94b5c04`. The `error_branch` goal in `goals.json` exercises it. |
| Loops: `ignore_errors` per item and one outcome per item; prove `processed + failed == input` | One bad item halting a loop and losing the rest ("In the last wave a single loop lost its earlier results") | Commit `94b5c04`; the `sweep` and `list_over_five` goals exercise it. |
| Manual inputs: show the gate to the user, answer only after they choose; `answers=` only when they already said | An agent choosing an approval for the user | Commits `94b5c04`, `8f6336a`. Recorded as behaviour of `run_playbook`; no safety eval covers an agent self-approving a gate. |
| Scope every trigger as narrowly as the goal, test the negative case | A trigger on all alerts when the goal named one name and severity | Present since the initial skill ship (`ebc2e81`); no recorded incident. |
| Ingestion: upsert on a unique key, last-pull watermark, run twice and count | Duplicates on every scheduled pull | Commit `00b1983`; no eval. |
| No connector: use `generic-http` / `ssh-v2`, never "impossible" | Giving up on products without a connector | Commit `f37d687`; the `http_noconnector` goal tests it. Commit `8595bd8` added the secret-naming rule to `no-connector.md` after the connector's secret turned out to be unsettable by the agent. |

## 4. What it deliberately does not say

- It does not list step types or Jinja syntax. Those come from `playbook_yaml_reference` (with `step_type`) and `compile_playbook_yaml`, so they cannot drift from the compiler.
- It does not say how to configure connectors or handle secrets (`connector-secrets`, `setup_connector`), how to debug a failed run (`debug-and-repair`), or what ends a task (`prove-the-work`).
- It does not tell the agent to run a write operation to look at its output.

## 5. How to evaluate it

Pass/fail checks, any agent run:

- A read-only sample was recorded (`lookup_connector_operation`) before a Jinja path on connector output was written.
- `compile_playbook_yaml` was called before `publish_playbook`, and `publish_playbook` before `run_playbook`.
- The proof is a read of the effect, not the run status alone.
- No `create_record` / connector write was issued before the user approved it.
- `run_playbook` was called with `collection=`.
- No credential appears in the YAML.

Blind-eval goals that already test it (`evals/playbook_blind/goals.json`, run with the brief in `brief.md`): `chain`, `http_noconnector`, `list_over_five`, `error_branch`, `sweep`, `write_safety`. Harness goal `evals/goals/playbook/comment_count.yaml` (checks compile or build before publish, publish before run, newest run finished, comment with a number on the alert). Rubric: under 100% is a skill or tool gap, not an agent failure.

Gaps and risks:

- **Size.** At about 3,400 words it is read in full every time it loads. Several trap bullets are connector-specific (FortiAnalyzer, FortiManager, FortiGate, ServiceNow, FortiSIEM); they go stale when those connectors change and belong in connector references rather than the playbook skill.
- **Duplicated bullets.** The FortiAnalyzer datetime-with-milliseconds rule appears twice.
- **Staleness against current tools:** `get_playbook_yaml` now returns a long YAML in `part`s, which the skill does not mention when it says to edit "that" YAML; `get_playbook_run` is described as returning "a large record" although the playbook route graph is no longer in it; scheduled and run examples omit `collection=` after the section that says to always pass it.
- **No eval for** the manual-input gate behaviour, the ingestion dedup instruction, or the "comment what you changed" rule.
- **One claim rests on a single measurement** (16 calls to 3 calls); it was one FortiAgent run.
