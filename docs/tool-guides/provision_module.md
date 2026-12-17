# `provision_module`

## In one minute

`provision_module` creates a custom module and leaves it usable, in one call. Creating a module by hand means staging the schema, publishing it (which is appliance-wide and slow), granting a role, and then discovering whether anyone can actually read or write it. This tool does all of that in order and proves each step: it creates the module, publishes it when nothing else is waiting to ship, grants the roles, then checks that the caller can read it, create a record in it, and that a playbook can write to it.

It also has three smaller modes: `check_only` (writes nothing, names what is wrong with a module), `stage_only` (stage the schema, nothing else) and `publish_only` (commit every staged change on the box).

```
provision_module(
  module="laptops",
  label="Laptop", plural="Laptops",
  fields=[{"name": "serial", "type": "text", "required": True},
          {"name": "status", "type": "picklist", "picklist": ["In use", "Lost", "Retired"]}],
)
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `module` | The module's API name: letters, digits and underscores, lowercase by convention. Not needed for `publish_only`. |
| `label`, `plural` | Display names for the module. |
| `fields` | A list of `{name, type[, picklist][, required][, label]}`. `picklist` is either a list of values (the picklist is created) or the name of an existing picklist. |
| `picklists` | `{picklist name: [values]}`. Creates each picklist that does not exist yet; one that exists is left as it is, values unchanged. |
| `roles` | Roles to grant read, create, update and delete on the module. Default: `Full App Permissions`. Check the names with `list_roles` first. |
| `probe_record` | The record used to prove the caller can create in the module. By default one is built from the required fields. |
| `check_only` | Write nothing. Report whether the caller can use the module and, if not, which of three breaks it is. |
| `stage_only` | Stage the schema only: no publish, no role grant, no probe. `grant_to` and `options` apply only here. |
| `publish_only` | Publish every staged schema change (see the warning below). No `module` needed. `poll_interval` and `precheck` apply only here. |
| `timeout` | Seconds to wait for the publish (default 600). |

### What a full call does, in order

1. **Checks the name and the client.** The name must be letters, digits and underscores. The client must be able to administer modules.
2. **Checks picklists before writing anything.** A field bound by name to a picklist that does not exist stops the call with the field and list named. A list named in `picklists` is created first (an existing one is left alone).
3. **Reads the module's state**: published, staged, or neither.
4. **Creates the module** (staged) when it is neither published nor staged. A module that already exists is not created again, so a re-run after an interrupted call carries on.
5. **Publishes**, only when the module is not live yet *and* nothing else is staged. Publishing is appliance-wide: if other modules have staged changes, they would ship too, so the call stops with status `partial`, names them, and does not publish. It waits out a publish already in progress, so you never sleep or poll yourself, and reports the progress states it saw.
6. **Marks the playbook compiler's catalogue stale**, so the next compile sees the new fields.
7. **Grants each role** read, create, update and delete. A role that already has all four is left alone.
8. **Verifies as the caller**: a read of the module, then a create of a probe record (created, then removed).
9. **Verifies as a playbook**: runs a one-step playbook that writes a probe record, then removes the record and the playbook. A playbook runs as the playbook engine, a different account from the caller, so a grant that works for you can still refuse a playbook. Right after a publish the engine can refuse the module for a short while, so a refusal is retried for up to two minutes before it is reported as a missing grant.

The result is `answered` when read, create and the playbook write all work, and `partial` when something is missing, with the finding saying which and the fix.

### The three breaks (`check_only`)

A module the caller cannot use fails in three ways that look alike in a generic error:

| `access` | What it means | Fix it names |
|---|---|---|
| `unpublished` | The module is staged but never published. | Publish it (appliance-wide: check the staged changes first). |
| `role` | Published, but the caller's roles grant nothing on it. A role made before the module never covers it. | Grant the role the module. |
| `team` | The role allows it, but the record's owning team does not include the caller. | Put the record on a team the caller is on, or add the caller to the team. |

### `publish_only` is not scoped

`publish_only=true` commits **all** staged schema changes on the box at once, including staged deletes, whatever module they belong to. The tool is marked destructive for that call. Say what is staged and who it belongs to before calling it.

### What comes back

Checking a module that exists, and one that does not:

```json
{"id": "provision_module-…", "status": "answered",
 "findings": [{"claim": "the caller can read alerts", "evidence": ["e1", "e2"], "confidence": "high"}],
 "evidence": {"e1": "module alerts", "e2": "permission /api/3/alerts"},
 "data": {"module": "alerts", "access": "ok"}}
```

```json
{"id": "provision_module-…", "status": "answered",
 "findings": [{"claim": "laptops is not usable: unpublished. Fix: publish the module (modules_admin.publish; appliance-wide, so first confirm pending_changes holds only this module)",
               "evidence": ["e1", "e2"], "confidence": "high"}],
 "evidence": {"e1": "module laptops", "e2": "permission /api/3/laptops"},
 "next": [{"action": "provision_module(module='laptops')", "why": "publish the module (…)", "tier": 3}],
 "data": {"module": "laptops", "access": "unpublished"}}
```

A full call returns one finding per step (created, published, granted, can read, can create, a playbook can write), each citing its evidence, and ends with `next: compile_playbook_yaml(goal=..., modules=[...])` when the module is ready for automation.

### What it does not do

It does not add fields to an existing published module, rename or delete modules (`delete_module` does that), or choose roles for you. It creates picklists, but never changes the values of one that exists. It does not unstage or discard other people's staged changes.

### When to use it

Whenever a build needs a module that does not exist yet. Run `survey_box(modules=[...])` first to check that an equivalent module is not already there. Use `check_only` when records of a module fail with 403 or "No route found" and you need to know which break it is.

See also: [`survey_box`](survey_box.md), [`list_roles`](../reference/tools.md#list_roles), [`delete_module`](../reference/tools.md#delete_module), [`provision_module` in the full reference](../reference/tools.md#provision_module), and the [module-building skill](../reference/skills/module-building.md).
