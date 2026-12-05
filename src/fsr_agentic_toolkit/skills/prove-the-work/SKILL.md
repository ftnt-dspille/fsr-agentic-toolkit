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
| Scheduled playbook | Its next fire (or an allowed manual run) finished, with the effect | `debug_playbook_run(schedule=..., wait_for_fire=true)` |
| Question about the box | The answer cites the tool result it came from | the read tool named in the answer |
| Investigation verdict | Evidence per indicator plus the comment written back | `investigate_alert`, `add_comment` |

## Rules that apply to every task

- **Partial is not an answer.** A result with `finished: false`, `pending: true`, `partial`
  or a non-terminal status is reported as partial. Wait with the tool's own option
  (`wait=true`, `wait_for_fire=true`), never with a shell sleep.
- **Follow `next_action`.** Retry only when it says `retry_after_seconds`. Do not retry a
  401, 403 or 404 unchanged; change the input or ask.
- **Cite.** Each claim names its tool call. Mark anything inferred as inferred.
- **Name what you could not check**, and why (no connector configured, no access, timeout).
- **A reinstalled connector gets a new version.** Report the version `install_connector` returns.
- **Test objects are named for cleanup.** Use the prefix the user gave, list every object you
  created, and offer to delete them. Do not delete what you did not create.
- **A soft delete is not a cleanup.** `delete_record` soft-deletes by default, and the record stays
  in the recycle bin. When the user asked for test objects to be removed, delete them with
  `hard=true` and read back that the record is gone (a 404 on get_record).
