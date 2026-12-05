---
name: playbook-authoring
description: >-
  Write, check and publish a FortiSOAR playbook with the fsr-agentic-toolkit.
  Use when asked to build a playbook from a goal, change one, or automate a
  task on records (on-create/on-update triggers, scheduled or manual runs,
  Python code steps, sweeps over many records).
---

# Authoring a FortiSOAR playbook

## The loop

1. `survey_box(goal=..., modules=[...])`: the real field names, picklist values and
   your access. Never guess a field name. To find one field in a big module, filter instead of
   paging: `describe_module(module="alerts", match="ip", compact=true)` lists every IP-like field in one call.
2. `playbook_yaml_reference(topic=<step type>)` for any step you have not written before.
3. Write the YAML, then `compile_playbook_yaml`. Fix every `errors`, `required_fixes`
   entry, read every warning, and compile again until `ok` is true.
4. `publish_playbook` (or `run_playbook_yaml` for a one-off test run that cleans up).
5. Prove it: create a test record that should trigger it, `get_playbook_run(wait=true)`,
   then read the record back. The read-back is the proof, not the run status. A
   scheduled playbook has no test record: `schedule_playbook`, then
   `debug_playbook_run(schedule=..., wait_for_fire=true)` and read its last run.

**Changing an existing playbook** (including one built or edited in the designer):
start from `get_playbook_yaml(playbook=<name>)`, edit that, compile, publish. It
keeps the playbook's uuids, so the publish updates it in place. Do not rewrite it
from scratch under the same name. If it fails or stops running, the
`debug-and-repair` skill takes over.

## A complete playbook to start from

This compiles as is. Change the module, the filter and the step; keep the shape.

```yaml
collection: Agent Lab
description: Agent Lab playbooks
visible: true
playbooks:
  - name: Tag Agent Lab Alerts
    description: Append a note to alerts whose name starts with "Agent Lab".
    is_active: true
    steps:
      - name: On Alert Created
        type: start_on_create          # also start_on_update, start_on_delete; manual: start + module
        module: alerts
        when:
          logic: AND
          filters:
            - field: name
              op: like                 # eq, neq, in, like ("%" is the wildcard), ...
              value: "Agent Lab%"
        next: Tag Alert
      - name: Tag Alert
        type: update_record
        module: alerts
        record: "{{ vars.input.records[0]['@id'] }}"   # the triggering record
        fields:
          description: "{{ (vars.input.records[0].description or '') ~ '\nTriaged by the playbook' }}"
        next: Done
      - name: Done
        type: end
```

- An empty field renders as the text `None`: write `(field or '')` before you join text to it.
- `vars.input.records[0]` is the record that triggered the run; an earlier step's
  output is `vars.steps.<Step_Name>` (spaces become underscores).
- Every step but the last names its `next`; a step with no path to it never runs.
- Look up only what this example lacks, by exact topic: `playbook_yaml_reference(topic=
  "<step type>")` for a step type you have not used (create_record, find_record,
  code_snippet, connector, decision, set_variable, manual_input...), "Variables and
  Jinja" for expressions. Do not read the whole reference first.

## Traps that compile clean and fail on the box

The compile check flags these; know why so you fix them right:

- A `code_snippet` step's output is what its code **prints**. Assigning a variable
  hands the next step nothing. `print(dict)` keeps the type.
- The snippet sandbox rejects some names outright: `all`, `map`, `set`, `isinstance`,
  `seq`. Use `or []` / `or {}` instead of type checks.
- A `find_record` step's result **is** the row list. `hydra:member` on it is always
  empty, so a sweep built on it runs clean and changes nothing.
- Never compare a picklist field to its text in a trigger, condition or filter
  (`severity == "Critical"`): it silently never matches. Compare `severity.itemValue`,
  or the value's `@id` from `{{ "Severity" | picklist("Critical", "@id") }}`.
- Dates are epoch seconds on the box. The record tools convert ISO for you; inside a
  playbook, convert explicitly.
- `set_variable` takes its variables under `vars:` (`vars: {win_start: "..."}`). A `variables:`
  key is refused by the compiler: a variable with that name is not the wrapper, and the names under
  it would stay unset.
- A connector `datetime` parameter (FortiAnalyzer `start`/`end`) is not given a format in the
  operation metadata. The FortiAnalyzer connector wants ISO 8601 with milliseconds and a Z:
  `2026-12-04T00:00:00.000Z`. A bare `...T00:00:00Z` fails at run time with "does not match format".
- A connector `select` parameter takes exactly one of its listed values. Read them with
  `list_connector_operations(connector=..., operation=<name>)`: each select lists its `options`
  (FortiAnalyzer `time-order` is `ASC` or `DESC`, not `Descending`). Copy them exactly; the
  compile check names the allowed set when you miss.
- A `code_snippet` may not `import` anything unless the connector config allows imports
  (`code-snippet` `allow_imports`). The box has them off, so `import datetime` (or `time`,
  `date`) fails the compile. Do not import it to compute a window: use Jinja, which renders
  before Python runs. Live-verified on the box: `"{{ '%s' | strftime }}"` is the current
  epoch seconds and `"{{ '%Y%m%d' | strftime }}"` a formatted date. the `now` helper is not defined
  there. Set the value in a `set_variable` step, read it in the snippet as `vars.<name>`, and
  do the arithmetic on that; or use the connector's own relative time option in the params.
- A connector `datetime` parameter takes ISO 8601 with milliseconds and a Z; a bare
  `...T17:28:44Z` is refused with "does not match format". Pass `2026-12-04T17:28:44.000Z`.
- FortiManager (`fortinet-fortimanager-json-rpc`) reads go through `json_rpc_get` with a `url`:
  `/dvmdb/adom/<adom>/device` for managed devices, `/pm/pkg/adom/<adom>` for policy packages,
  `/pm/config/adom/<adom>/pkg/<package>/...` for policies, `/pm/config/adom/<adom>/obj/firewall/address`
  for address objects. Those are reads and need no confirm. Do not install or edit a package.
- FortiGate `create_address` needs different parameters for each `address_category` and then
  each `type`. `list_connector_operations(connector=..., operation="create_address")` lists
  `always` (every call) and one `when` entry per choice, for example
  `address_category = IPv4 Address and type = Subnet` needs `subnet`. Send exactly the set for
  the choice you made. A FortiGate address group (`create_address_group`) needs a starter
  member: `member` is required at creation, so name an existing address; add more later with
  `update_address_group`.
- A value an operator starts a playbook with is read as `vars.input.params.<name>`, on every
  start path: declare it under `parameters:` and the start step's `inputVariables:`. The
  runner's `inputs=` also fills `vars.inputs.<name>`, but a parent playbook's call and the
  Execute dialog do not, so `vars.inputs.<name>` is only for the runner. The compiler rewrites a
  declared `vars.inputs.<name>` to `vars.input.params.<name>` and warns about it.
- Connector operations that start a search task (FortiAnalyzer `start_..._log_search_request`,
  then `fetch_log_search_result_by_task_id`) only read. `lookup_connector_operation` runs
  them without a confirm; a write-named operation still needs `run_connector_operation`.

## Scope every trigger

Trigger conditions must be as narrow as the goal: if the goal says "Critical alerts
named X", the trigger checks both the name and the severity. Test the negative case
too (a record that must be left alone) and show both results.

## Ingestion: dedup, watermark, proof

A playbook that pulls from a feed on a schedule runs again and again, so it must not
create the same record twice.

- **Dedup by a unique key.** Give every ingested record the source's own id (for alerts,
  `sourceId`) and write it with an upsert: `upsert_record` with `key="sourceId"`, or
  `upsert_record` with `on_conflict="keep"` on that key. Never a
  plain `create_record` in a loop. `sourceId` on an alert is unique, so a repeat pull
  updates the row instead of adding one.
- **Last-pull watermark.** Store the time of the last successful pull (a `last_pull`
  value in the playbook's own store or a config record) and ask the source only for what
  is newer. Advance it only after the batch is written, so a failed run pulls the same
  window again instead of skipping it.
- **Prove it.** Run the ingestion twice on the same source window and count the records
  before and after: the second run must add zero and update in place. Show both counts.
  A count that doubles is a dedup failure, whatever the run's status says.

