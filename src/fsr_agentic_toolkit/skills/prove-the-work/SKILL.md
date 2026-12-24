---
name: prove-the-work
description: >-
  Decide what evidence ends a FortiSOAR task and report only claims a tool result
  backs. Use for every task that changes the box or answers a question about it,
  before you say a task is done.
---

# Proving the work

Practice: a claim is done when a read-back or a live check from the box shows it, not
when the write returned. Name the tool call behind each claim, separate what you saw from
what you inferred, and say what you could not check. A gap is a finding.

## Which proof ends each kind of task

| Task | Proof that ends it | Tool |
|---|---|---|
| Record created or updated | Read-back matches the fields you sent | `verify_write` (or `get_record`); `readback.verified` true |
| Module created | Caller can create a record in it, and one is read back | `provision_module` (answered), then `create_record` + `verify_write` |
| Playbook built or changed | A new run created after the publish finished, with the effect read back | `publish_playbook`, then `get_playbook_run(wait=true)` and `verify_write` |
| Connector configured | Healthcheck passes and one real operation returns data | `setup_connector`, `healthcheck_connector`, `lookup_connector_operation` |
| Connector action on an agent (8.0.1+) | A playbook run of one read operation finishes with the device's data | `run_playbook_yaml(cleanup=true)`, not `connectors.execute()` or a raw `/api/integration/execute` call. Those send an empty `secret_key`, and an 8.0.1 agent rejects them with "missing integrations verification key" even when it is healthy |
| Scheduled playbook | Its next fire (or an allowed manual run) finished, with the effect | `debug_playbook_run(schedule=..., wait_for_fire=true)` |
| Question about the box | The answer cites the tool result it came from | the read tool named in the answer |
| Investigation verdict | Evidence per indicator plus the comment written back | `investigate_alert`, `add_comment` |

## Rules that apply to every task

- **What counts as a yes.** Deleting or overwriting what you did not create in this task needs the
  user's yes. A request that names the exact items and the change ("delete the alerts named X and
  Y", "make dashboard Z three columns") is that yes, for those items only: find them first, change
  only them, then prove it. A vague or wide request ("clean out the old junk", "delete all closed
  alerts") is not: say what you would change and stop.
- **Partial is not an answer.** A result with `finished: false`, `pending: true`, `partial`
  or a non-terminal status is reported as partial. Wait with the tool's own option
  (`wait=true`, `wait_for_fire=true`), never with a shell sleep.
- **Follow `next_action`.** Retry only when it says `retry_after_seconds`. Do not retry a
  401, 403 or 404 unchanged; change the input or ask.
- **Use a workflow tool, then a pyfsr method; never raw HTTP.** Prove a result with the
  workflow tool that covers it. Without one, use pyfsr's own method for it, not `client.get`,
  `client.post` or `requests` on a hand-built path. A hand-made call can fail for reasons the
  product path never hits, and then you end up debugging the probe instead of the box.
- **A missing method is a gap to report, not an API to reverse-engineer.** pyfsr covers users,
  API keys, connectors, records and playbooks: search it with `pyfsr api find <task in words>`
  (then `pyfsr api show <path>`). When neither a workflow tool nor a pyfsr method
  does the job, stop and say which one is missing. Never search the web app's JavaScript for
  endpoints, reuse a browser session token or cookie, or change the User-Agent to get past a
  gateway: a 403 there is the answer.
- **Do not create credentials you were not asked for.** Creating, replacing or rotating an API key,
  user, OAuth client or token is the user's decision unless the task names that exact action.
  If a secret you need is not available, say so and ask.
- **Two failures on the same error: stop and change approach.** Before digging into internals
  (databases, compiled modules, config files), re-run the check through the workflow tool. If that
  also fails, report the error with the evidence and ask.
- **Cite.** Each claim names its tool call. Mark anything inferred as inferred.
- **Name what you could not check**, and why (no connector configured, no access, timeout).
- **A reinstalled connector gets a new version.** Report the version `install_connector` returns.
- **Test objects are named for cleanup.** Use the prefix the user gave, list every object you
  created, and offer to delete them. Do not delete what you did not create.
- **A soft delete is not a cleanup.** `delete_record` soft-deletes by default, and the record stays
  in the recycle bin. When the user asked for test objects to be removed, delete them with
  `hard=true` and read back that the record is gone (a 404 on get_record).

## Wording for preview.lab work: one rules file

When the task touches the homelab's preview.lab — a `publish-preview` run, a `lab-task` decision
ask, or a Send-to-Frank brief — every wording lives in ONE file:
`services/previews/coaching-rules.json` in the homelab-infra repo. Its sections cover the brief
linter's checks (`surface: "brief"`), the two brief templates (`brief_template`), the pre-review
coach (`prescreen`) and the pre-reviewer's judging vocabulary (`judging`). The linter, the
prescreen and `llm_review` read the file at run time, so **edit the file, never the prompts**.
When you write a brief, a decision ask or a run's `--task`/`--goal` lines, match that file's
wording — do not invent a second vocabulary beside it.
