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

1. Find a pattern before writing from a blank file. `find_recipe(query="<the goal in
   plain words>")` ranks the library's canonical playbooks (enrichment, containment,
   HITL approval, decision branch, parent-child, ingestion, ...), each with `when_to_use`
   and a worked example to copy. `plan_use_case(use_case="<what you want>")` classifies
   the goal to a FortiSOAR archetype and its parameter slots. Start from the closest match.
2. `survey_box(goal=..., modules=[...])`: the real field names, picklist values and
   your access. Never guess a field name. To find one field in a big module, filter instead of
   paging: `describe_module(module="alerts", match="ip", compact=true)` lists every IP-like field in one call.
3. `get_step_type(name=<step type>)` for any step you have not written before: its
   accepted YAML keys, with examples. For a trigger or `manual_input` it returns the
   complete input-field catalog — every `kind:` value, the data-source key each needs,
   and the `visible_when:` operators — so you don't guess the shapes; an unknown name
   comes back with suggestions. Use `playbook_yaml_reference(topic=...)` for the broader
   topics (variables and Jinja, routing, looping). Ask per step/topic — no call returns
   the whole catalog.
4. Write the YAML, then `compile_playbook_yaml`. Fix every `errors`, `required_fixes`
   entry, read every warning, and compile again until `ok` is true. The errors name the
   fix: an unknown `kind:`, `formType` or `visible_when:` operator comes back with the
   allowed set and the nearest match — iterate against the error.
5. `publish_playbook` (or `run_playbook_yaml` for a one-off test run that cleans up).
6. Prove it: create a test record that should trigger it, `get_playbook_run(wait=true)`,
   then read the record back. The read-back is the proof, not the run status. A
   scheduled playbook has no test record: `schedule_playbook`, then
   `debug_playbook_run(schedule=..., wait_for_fire=true)` and read its last run.

**Changing an existing playbook** (including one built or edited in the designer):
start from `get_playbook_yaml(playbook=<name>)`, edit that, compile, publish. It
keeps the playbook's uuids, so the publish updates it in place. Do not rewrite it
from scratch under the same name. If it fails or stops running, the
`debug-and-repair` skill takes over.

## Look at the real data before you write the Jinja

A connector's declared output schema is often partial or missing, and free-form results (an HTTP body, a SIEM
event list, a ticket record) have none. A path you guess compiles clean and renders **empty** at run time. So
see the data first:

1. Find the read-only operation that returns what the step needs (`list_connector_operations`), and run it with
   `lookup_connector_operation` on a realistic input. Every successful read-only call is **recorded as a sample**.
2. Read the JSON that came back. Is it a dict or a list of dicts? Where is the list (`data.events`,
   `data.body.results`)? What are the real key names (case, underscores)? The step's output is
   `vars.steps.<Step_Name>.data...`; the envelope's `status` and `message` sit beside `data`.
3. Try each expression before it goes in a step: `render_jinja(template=..., steps={"Search Events":
   {"sample": "<connector>:<operation>"}})`. It renders on the box's own Jinja engine, so filters behave as in a
   run, and it only renders: it never calls a connector and cannot write. A path that is not in the data comes
   back under `missing` with the keys that do exist. Loops, the `map` and `selectattr` filters, `[0]` and `default`
   can all be tried this way. Samples keep the first five list items, so test `| length` on a real run.
4. `compile_playbook_yaml`. With a sample recorded, it names a path the operation does not return and offers the
   nearest real key. Without a sample, an unknown free-form path passes unchecked: that is the gap, not a clean bill.
5. Publish, run, and read the result back (the read-back is the proof, as above).

**An operation that writes** (create a ticket, send an email, add a comment, block an IP) is never run just to see
its output. Decide with the user, and say which you chose:

- the user runs it (or agrees you may run it once, on a test object) and you use the real output; or
- the user pastes the output from a past run; pass it to `render_jinja` as the step's data; or
- the user skips it: build from the operation's documented output (`list_connector_operations`) and mark that
  step **unverified** in your report. The run still proves it later, with the user's go-ahead for the write.

**Offer a test event that exercises the chain.** To get real data for a playbook that starts on an alert, offer to
create a test alert or incident (for FortiSIEM, plant one: see `opera-siem-plant`), run the read-only searches
against it, and keep the JSON. One test record then proves the trigger, the lookups and the Jinja together.

## The product has no connector

Do not stop at "no connector". Any product with a REST API or an SSH login can be
automated with the stock `generic-http` and `ssh-v2` connectors (both on soarshelf).
Read `no-connector.md` in this skill before writing the steps: it has the auth mapping,
the call shapes, the output paths and the traps.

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
- Look up only what this example lacks: `get_step_type(name="<step type>")` for a step
  you have not used (create_record, find_record, code_snippet, connector, decision,
  set_variable, manual_input...), and `playbook_yaml_reference(topic="Variables and
  Jinja")` for expressions and the broader topics. Do not read the whole reference first.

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
  for address objects. Those are reads. Do not install or edit a package.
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
  A name under `parameters:` only (no `inputVariables:` row) is filled by a parent playbook's call, but a run
  started through the API (`run_playbook`, `run_playbook_yaml`) leaves `vars.input.params.<name>` and
  `vars.inputs.<name>` empty there; only `vars.<name>` holds it. Add the `inputVariables:` row for a playbook
  you will run directly.
- Connector operations that start a search task (FortiAnalyzer `start_..._log_search_request`,
  then `fetch_log_search_result_by_task_id`) only read. `lookup_connector_operation` runs
  them as reads; a write-named operation goes through `run_connector_operation`.

## Run it by name, on a record, with inputs

Always name the playbook and its collection. A name is not unique on a box (the same name can sit in several
collections) and a uuid tells nobody what ran.

```
run_playbook(playbook="Lookup ServiceNow incident", collection="EVAL err",
             record="<alert uuid>", inputs={"sys_id": "INC0010275"})
```

- `record` is the alert's uuid or `/api/3/alerts/<uuid>`. `module` is read from the playbook's trigger when it names
  one module; pass it only for a trigger that lists several.
- The tool checks before it starts anything: the playbook exists (an ambiguous name lists its collections), the record
  exists and is in a module the trigger runs on, every `inputs` name is one the start step declares (a typo gets
  "did you mean"), and a required input is not missing. A declared plain-text default is filled in for you. The error
  names what is wrong; fix that and call again.
- Values arrive as `vars.input.params.<name>` and the record as `vars.input.records[0]`. `inputs_sent` in the result
  shows exactly what was delivered.
- A playbook that fires on create or update is not started here: create the record (a fixture) and read the run.

## Traps the blind evals found

- **A picklist field renders as an object.** `get_record` shows `severity` as the text `High`, but inside a run
  `vars.input.records[0].severity` is a picklist dict, so interpolating it prints the dict. Use `.itemValue`. A recorded
  sample will not show this; only a run does, so put one picklist field in the first test run's comment.
- **A connector's result can be capped.** FortiSIEM `get_incidents` returns at most 1000 rows even for a larger `size`. A
  count made from it is a floor: write "1000 or more" when the length equals the cap, not "1000".
- **Linking a comment to a record:** `create_record` on `comments` with `content` and `alerts: [<the alert's @id>]`.
  `get_record` reads `alerts` back as null even when linked; read the link back with `record_timeline` on the alert.
- **A `code_snippet`'s printed output is at `vars.steps.<Step>.data.code_output`** (the compiler rewrites a bare
  `code_output` and warns).
- **ServiceNow:** `get_SIR` with no match returns Success and an empty `data.result` (there is no 404 to branch on:
  test `length == 0`); `create_incident` returns the number at `data.result.number`.
- **A `message:` block inside a `for_each` fails at run time** ("No record found for posting the given message"), though it
  compiles clean. Post per item from a child playbook called with `workflow_reference`; the parent may ignore the
  "child returns no data" warning. A top-level `record:` key on a step is ignored; it works only inside `message:`.
- **Reading "has no comment":** `comments` is not returned by `find_records` or `get_record` on an alert. Use
  `list_related_records` or a relation filter (`comments.uuid like '%'`). A soft-deleted comment still counts as a related
  row, so a sweep keyed on "has a comment" keeps skipping that alert.
- **A probe run must not carry `message:` steps against a real record**; it posts for real.
- **Harmless compile warnings** on a live playbook: a `mock_result` on every connector step, and `button_label` on a
  start step with a module.
- **`render_jinja` not in your tool list** (the MCP server predates it): test the template by publishing a throwaway
  playbook in an `EVAL`-style collection that swaps the connector step for a `set_variable` holding the sample, run it,
  and delete it. Say in your report that it was a real run, not an offline render.
- **Lookups on an agent-bound configuration** run through a temporary playbook on the agent. That is normal and
  writes nothing.

## Leave a trail: comment what the playbook did

A playbook that changes a record adds a comment to it saying what it changed and
why (`create_record` on `comments`, linked to the record), as its last step.
The record's Comments and Audit Log are where analysts and auditors see automated
work; a status that flips with no comment reads as unexplained. Running a
playbook on a record for someone: say what changed and quote the comment.

## Error paths: a failed step must not be silent

A step that fails halts the playbook unless you say otherwise. Decide each step that can fail
before you publish:

- **Route the failure, do not swallow it.** Give a step that may fail `ignore_errors: true` only
  when the playbook has a next step that checks its output, and an explicit `next:` path for the
  failure (a `decision` that tests the output, then a notify or record-update step). A green run
  with no effect is the failure this avoids.
- **Check before you use.** A step after an error-tolerant one reads its output through a guard
  (`{% if vars.steps.<Name>.data is defined %}`, or a `decision` on it). An empty or missing value
  renders as `None`, and a write of `None` looks like success.
- **Prove the error path** with a run that takes it on purpose (a bad parameter or an unreachable
  host), then read the record the failure path wrote. The read-back is the proof.
- Routing rules (every step needs a path to it, `next:` vs `branches:`) are in
  `playbook_yaml_reference(topic='Routing')`.

## Loops: one bad item must not lose the rest

`for_each` runs a step once per list element, and it does NOT accumulate results: each
iteration's output is only visible inside that iteration. In the last wave a single loop lost
its earlier results after one error, because the first failing item halted the loop.

- Put `ignore_errors: true` on the looped step so one failing item does not stop the others.
- Make every item leave its own outcome: a `create_record` or `update_record` per item, or a
  `workflow_reference` per item that returns its result. Do not rely on the last value of a
  loop variable.
- Prove the count: give the loop an input with one deliberately bad item, then check that
  `processed + failed` equals the input count and that every good item has its record. A loop
  that reports green with fewer outcomes than inputs is the failure to catch.

## Running a playbook that waits for a person (manual inputs)

A `manual_input` or `approval` step pauses the run until someone answers it. The flow with an agent:

1. **Start it.** `run_playbook(playbook=<name>)` (or `run_playbook_yaml(yaml_text=...)` to publish and
   run in one call). If the run pauses at a gate, the result comes back at once with
   `status: "awaiting input"`, `run_pk`, and `pending_inputs`: each open gate's `input_id`, its
   `title`, its `options`, and any form `fields`. It also carries a `hint`.
2. **Put the prompt to the user.** Show the gate's title and its options, and any form fields the
   gate asks for. Do not choose an option yourself.
3. **Answer what they chose.** `answer_input(input_id=<id>, option=<the user's choice>)`.
   `inputs=` carries any form fields. Answer only after the user has chosen.
4. **Read the run back.** `get_playbook_run(run_pk=<run_pk>, wait=true)`: check it finished and that
   its effect is on the record. A run still `awaiting input` after the answer means the answer did not
   match an open gate: list the pending inputs again with `list_pending_inputs(run=<run_pk>)`.

**Use `answers=` up front only when the user has already said what to choose.** `run_playbook` and
`run_playbook_yaml` take `answers={<prompt title>: <option>}` and decide the gate in the same call, so
a run that the user has pre-approved finishes in one step. Without the user's choice, never pass
`answers=`: a gate that matches no key is left open and reported back, and `answers=` needs `wait=true`.

Facts from the live runs:
- An option-only gate's result does not record which option was picked (its `input` is empty). If the
  decision must survive the run, give the gate a select field under `inputs:` and read
  `vars.steps.<Gate>.input.<field>` in a later step; prove it with a run before you rely on it.
- A gate's `inputs:` form takes the full friendly field surface — text sub-types, `select`,
  `picklist`, `multiselectpicklist`, `lookup`, `checkbox`, `datetime`, `email`, `file` and more,
  each via `kind:`, plus conditional fields with `visible_when:`. Don't guess the shapes:
  `playbook_yaml_reference(topic="manual_input")` returns the full field surface (kinds, data-source keys, operators).
- `get_playbook_run` returns a large record. Narrow it: `steps=["<step name>"]` returns that step's full
  output, `fields=["status", "step_digest"]` returns only the named top-level keys. For a run list use
  `list_playbook_runs`.
- `run_playbook_yaml` without `answers` stops at the first open gate and returns it inline, as
  `run_playbook` does (it does not wait out its timeout).
- A gate's form fields are in `list_pending_inputs` under `fields` (with `field_info`: label, kind,
  required). `answer_input` refuses a field name the gate does not declare, and a required field left empty.
- A run parked on a gate that will never resume (its playbook was deleted) is cleared with
  `terminate_playbook_run(run_pk=<run_pk>)`; it reads the run back and deletes the input it held.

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

