# `survey_box`

## In one minute

`survey_box` is the first call an agent makes on a FortiSOAR box. It answers three questions before anything is built or written:

1. **What are the real field names?** For each module you name, the actual field names and types, and the allowed values of the picklists the goal touches. Agents that guess a field name get an empty result or a silent no-op; this removes the guess.
2. **Can the caller reach it?** Whether the account the agent runs as can read the module, and what it may create, update and delete. If it cannot read it, the answer says why (module not published, role missing, team missing) and what fixes it.
3. **What can I connect to?** The connectors that are configured on the box and whose name or label matches the goal, with the next calls to check them.

It only reads. It changes nothing on the box.

```
survey_box(goal="create alerts from ServiceNow incidents", modules=["alerts"])
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `goal` | Plain words for what you are about to do. Its words pick which fields to show on a large module and which configured connectors match. |
| `modules` | The API names of the modules to look at (`alerts`, `incidents`, a custom module). With none, only the box facts and connectors come back, and the answer lists `list_modules()` as a next call. |
| `fresh` | The answer is cached for two minutes per goal and module list. Pass `true` after you changed the box (published a module, granted a role). |
| `detail` | Adds every finding and the evidence behind it. The default leaves them out because `data` already holds the same facts. |

### What it reads

| Source | Used for |
|---|---|
| Box context | FortiSOAR version, whether FortiAI is enabled, how many MCP servers are registered, and the playbook log level. |
| Each module's schema | Field names, types and which picklist a field uses. A module with 30 fields or fewer lists all of them. A larger module (an alert has about 125) lists only the fields the goal's words name plus the required ones, and says how many it left out. |
| Picklists | The allowed values of up to five picklist fields among the fields shown. |
| A read of the module | Whether the caller can read it. A failure is classed as unpublished, role or team, each with its fix. |
| The caller's roles | Create, update and delete rights on each module, and which role grants them. |
| Configured connectors | How many connectors have a saved configuration, and which of them match the goal. Health is not probed; `healthcheck_connector` does that. |

If the box has playbook logging set so that failed runs keep no step errors, the answer says so and offers `set_playbook_log_config`, since debugging a failed run would otherwise find nothing.

### What comes back

The answer is the `data` block, plus `unknowns` (things it could not read), `next` (suggested calls, each with a tier) and, only when something is wrong, a `findings` entry with the fix.

```json
{
  "id": "survey_box-2054525212ff",
  "status": "answered",
  "next": [
    {"action": "describe_module(module='alerts', match='<word>', compact=true)",
     "why": "find a field of alerts the goal did not name (cheaper than the full 126)", "tier": 1},
    {"action": "healthcheck_connector(connector='servicenow')",
     "why": "confirm the connector you will use is reachable", "tier": 1},
    {"action": "list_connector_operations(connector='servicenow')",
     "why": "the operations it offers, read live from this box", "tier": 1}
  ],
  "data": {
    "box": {"version": "8.0.1", "ai_enabled": true, "mcp_servers": 6,
            "playbook_logs": "debug=false, failed_workflow=true, allow_pb_to_override=true"},
    "modules": {
      "alerts": {
        "field_count": 126,
        "fields": {"name": "string", "incidents": "incidents", "closureReason": "picklists"},
        "picklists": {"closureReason": ["False Positive", "Escalated to Case", "Invalid", "Resolved",
                                        "Duplicate", "Tasks Completed"]},
        "fields_note": "3 of 126 fields: the ones the goal names, plus required ones. describe_module(...) finds any other.",
        "access": {"read": "ok", "create": true, "update": true, "delete": true,
                   "granted_by": ["Full App Permissions"]}
      }
    },
    "connectors": {
      "configured_count": 28,
      "matches": [{"name": "servicenow", "label": "ServiceNow", "version": "3.7.0", "config_count": 2}],
      "list_all": "list_connectors"
    }
  }
}
```

(Trimmed for length: a real answer lists every field the goal names.)

### Reading the answer

- `fields` maps a name to its type. A type that is another module's name (`incidents`) is a relationship to that module.
- `access.read` is `ok`, or the reason the caller cannot read: `unpublished` (the module exists but was never published), `role` (the caller's roles do not grant it) or `team` (the record team blocks it). `next` carries the fix.
- `access.create`, `update` and `delete` are `true`, `false`, or `null` when the roles could not be read.
- `status` is `answered` when everything was read, and `partial` when something is listed under `unknowns`.

### What it does not do

It does not describe every field (use `describe_module` with `match=`), check that a connector can reach its server (`healthcheck_connector`), read records, or list the playbooks on the box.

### When to use it

At the start of any build: a playbook that touches a module, a widget that reads one, a new custom module (to see whether one already exists), or an investigation of an unfamiliar box. Results are cached for two minutes, so repeating the call is free; `fresh=true` forces a re-read.

See also: [`describe_module`](../reference/tools.md#describe_module), [`list_connectors`](../reference/tools.md#list_connectors), [`provision_module`](../reference/tools.md#provision_module), and the [box-onboarding skill](../reference/skills/box-onboarding.md).
