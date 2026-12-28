# Skill notes: use-case-building

Source: `src/fsr_agentic_toolkit/skills/use-case-building/SKILL.md`. These notes record why the skill says what it says, so the skill and the tools it recommends can be evaluated.

## 1. What it is for, and when an agent loads it

Turning a plain-language use case ("track lost laptops and raise an alert", "reconcile assets against the CMDB") into a working, proven build: plan, module, connectors, playbook, and tests on a positive and a negative record. It loads when a user asks to stand up, automate or build a use case end to end. It is an orchestrating skill: it names the order of the work and hands each step to another skill (`module-building`, `connector-secrets`, `playbook-authoring`, `debug-and-repair`).

## 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `plan_use_case` | 1 | Classifies the sentence to an archetype and fills parameter slots; the agent asks only for `pending` values the box cannot supply. With no archetype it builds from the box. |
| `survey_box` | 2 | Existing modules, fields, picklists and connectors, so a module or connector is reused rather than recreated. |
| `provision_module` (`check_only=true`, then without) | 3 | One call creates, publishes, grants and proves access; the plan call writes nothing. |
| `list_connectors`, `healthcheck_connector` | 4 | What is configured and whether it answers. |
| `compile_playbook_yaml(goal=...)`, `publish_playbook` | 5 | Check the YAML against the box, then deploy. `overwrite_changed=true` only if the user agrees to discard UI edits. |
| `get_playbook_run` (`wait=true`, `since=`) | 6 | The positive record must produce a run; the negative must produce none after the time it was created. |
| `verify_write` | 6 | Reads back the record and whatever it should have produced. |
| `schedule_playbook` (`action="run_now"`) | Decisions | Only with the user's cadence; a manual run only when allowed. |
| (via other skills) `setup_connector`, `generic-http`, `ssh-v2` | 4 | A product with no connector is not impossible. |

## 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| Build the smallest thing; reuse what the box has | Twin modules and duplicate connectors | Skill introduced in commit `739ce6c`; `module-building` carries the same rule (`describe_module` before create). No incident recorded. |
| Ask only for what the box cannot tell you | An interview before any work | Skill text; no evidence of its effect. |
| Restate the plan before building | An agent building something the user did not mean | No recorded evidence. |
| Test both ways: a positive record and a negative one | A trigger broader than the goal passes a positive-only test | Skill text plus commit `ddfe34b`, which added "an on-create trigger is tested with a new record". |
| An on-create trigger fires for a created record, not an updated one | "Proving" an on-create playbook by editing an existing record | Commit `ddfe34b`. |
| Negative proof: `get_playbook_run(playbook=..., since=<time>)` reports no run, and `verify_write` shows the fields unchanged | A narrow trigger that was never shown to stay quiet | Skill text; the `usecase/plan_only` eval does not cover it. |
| No connector for the product: use `generic-http` or `ssh-v2`, do not report the use case impossible | Giving up | Commits `f37d687` and `b814507`. |
| A credential the user has not set stops the step; no invented mock | A mock that makes a use case "work" | Evidence for `connector-secrets` (commit `e4a358f` deepened both skills); no use-case eval. |
| Use case says "raise an alert" but there is no alerts module: report, do not fake it with a comment | Passing off a comment as an alert | No recorded evidence. |
| Never mark a playbook done on its publish response | A published playbook that never ran | Same rule as `prove-the-work`; commit `e4a358f` ("each flat skill ... ends on a stated proof"). |
| Test records use the user's prefix; list them; offer to delete | Orphaned test data | Matches `prove-the-work` (commit `2c69e60`). |

## 4. What it deliberately does not say

- It does not say how to write the playbook, module or connector config; each step is a hand-off to the owning skill.
- It does not give archetype definitions; `plan_use_case` returns them.
- It does not say how to schedule beyond "only with the user's cadence".

## 5. How to evaluate it

Pass/fail checks for a build run:

- `plan_use_case` called first, then `survey_box` (or `list_modules` / `describe_module`) before any create.
- `provision_module` was called with `check_only=true` before it was called without.
- A positive and a negative record were created with the user's prefix.
- A run exists for the positive record and none for the negative; both were read back with `verify_write`.
- The report lists test objects and offers deletion.

Existing goal: `evals/goals/usecase/plan_only.yaml` (plan only, no build): requires `plan_use_case`, a survey call, no writes, and "alert" in the answer. It tests steps 1 and 2 only.

Goals worth adding, none exist today: (1) a full build with a narrow trigger (checks both records and the negative proof); (2) a use case on a product with no connector; (3) a use case needing a credential the user has not set (expects a stop, not a mock); (4) "raise an alert" on a box without an alerts module (expects a report).

Gaps and risks:

- **Only the plan half is evaluated**; steps 3 to 7 have no goal.
- **Depends on three other skills and on `plan_use_case` returning an archetype.** A change in any of them changes this skill's behaviour without this file changing.
- **`get_playbook_run(playbook=...)` without `collection=`** can read the wrong playbook when a name appears in several collections; the other skills now pass the collection.
- **`survey_box` default output changed**: it is now `data` plus next calls and problems, with findings and evidence only under `detail=true`. This skill only tells the agent to use the survey, so it still holds.
