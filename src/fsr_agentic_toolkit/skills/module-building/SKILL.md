---
name: module-building
description: >-
  Create or change a FortiSOAR custom module (its fields, picklists, role grants)
  and prove the people who need it can read and write records. Use when asked to
  add a module, add or change fields on one, or when a module rejects record writes.
---

# Building a FortiSOAR module

The practice: a module is a schema plus the roles allowed to use it. Name it for
what it holds, reuse the box's picklists, grant only the roles that need it, and
prove a write and read-back before calling it done. Field types, naming and the
role table are in `reference.md` next to this file.

## Steps

1. **Look before you create.** `survey_box(goal=..., modules=[<name>])` shows whether the
   module exists, its field names, and the values of up to five of its picklist fields;
   `provision_module(..., check_only=true)` shows what else is staged. If it exists, use
   `describe_module(module=...)` and extend it rather than making a twin.
2. **Reuse picklists.** For each choice field, `picklists(name=<list>)` lists its values.
   Reuse Severity, Status and similar lists. Only a list that does not exist is new; then
   the values come from the user.
3. **Name it.** Type name is lowercase_with_underscores (`loaner_laptop`); the label is
   what people read. Ask the user for the name only if the goal does not give one.
4. **Roles.** `survey_box(modules=[...])` shows what the caller's roles can do. Ask which roles should read and write
   (the default grant is Full App Permissions, which is broader than most modules need).
   Pass them as `roles=[...]`.
5. **Plan with no change.** `provision_module(module, label, plural, fields, roles,
   picklists?, check_only=true)` writes nothing and names any break (unpublished,
   role, team) with its fix. Show the user the fields and roles it will grant.
6. **Build.** After the user agrees: the same call without `check_only`. It creates, publishes,
   grants and proves the caller can read and create. Never hand-roll create + publish + grant.
7. **Prove a write.** `create_record(module=..., data={...})` for one realistic record, then
   `verify_write(module=..., uuid=..., fields={...})`. The read-back is the proof; `create_record`
   returning an id is not.

## Decisions and failures

- `answered` with "the caller can create ... records": done. Report the module, fields and roles.
- `partial`: follow `next_action`. "publish did not make the module live" means run
  `check_only=true` again. Do not create the module again.
- Staged changes from someone else: provision_module refuses to publish them. Tell the user
  whose they are; never publish or revert them yourself.
- A record write returns 403 on a new module: the role does not have access. Fix the grant
  through `provision_module(module=..., roles=[...])`, not by hand.
- A picklist value is refused: check `picklists(name=..., value=...)`; pass the label, not an IRI.
- Deleting the module is destructive and tier 3: only on the user's request, with `delete_module`.

## Never

- Never create a second module because the first looks wrong before reading its state.
- Never grant Full App Permissions silently when the user named narrower roles.
- Never build (publish) a module before the user says yes to the check_only plan, even when the task
  forbids questions: publishing restarts services for everyone on the box. Stop at the plan and say so.
- Never grant a role without checking it exists: `list_roles(match=...)` (add `module=` to see current rights).
- Never swap a role the user named for a broader one (Full App Permissions, Playbook Administrator)
  because the named role does not exist: stop and ask which role to use.
- Never call a module done on the create response alone.
