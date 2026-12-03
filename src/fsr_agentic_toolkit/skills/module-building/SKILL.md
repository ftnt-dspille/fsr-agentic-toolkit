---
name: module-building
description: >-
  Create or change a FortiSOAR custom module (its fields, picklists, role
  permissions) and prove records can be written to it. Use when asked to add a
  module, add fields to one, or when a new module rejects record writes.
---

# Building a FortiSOAR module

## The loop

1. `survey_box(goal=..., modules=[<name>])`: does the module exist, is anything else
   staged, which picklists exist. Reuse an existing picklist (Severity, Status...)
   over inventing values.
2. `provision_module(module=..., label=..., fields=[...])` with no `confirm`. It
   changes nothing and returns `confirmation_required` with the plan. Show the user
   the fields and the roles it will grant.
3. Call again with `confirm=true` only after the user agrees. One call creates,
   publishes, grants and proves read and create. Never hand-roll create_module +
   publish_module_changes + a role grant: a module without a grant looks created and
   answers 403 to every record write.
4. Read the result: `status: answered` with "the caller can create ... records" is
   the proof. Then create the user's own first record and read it back.

## Rules

- **Publish is box-wide.** It ships every staged schema change, not only yours.
  provision_module refuses when other changes are staged: tell the user whose they
  are, never publish them yourself.
- **Field specs:** `{"name": "hostname", "type": "text", "required": true}`. Types:
  text, richtext, integer, decimal, boolean, date, picklist (with `"picklist":
  "Severity"`), lookup. Names are lowercase with underscores.
- **Roles:** the default grant is Full App Permissions. Pass `roles=[...]` when the
  user's login uses another role; `whoami` shows it.
- **Already exists:** call provision_module with just the module name. It skips the
  create, grants and re-proves access. Use `check_only=true` to read the state without
  changing anything.
- **Status partial:** follow its `next_action`. "publish did not make the module live"
  means re-check with `check_only=true`; do not create the module again.
- **Picklist values in records:** pass the label ("High"); the record tools resolve it.
