# Playbook traps

Read the section that matches what you are writing. `SKILL.md` in this folder is the workflow.

## Contents

- The compiler fixes these for you
- Traps that compile clean and fail on the box
- Traps the blind evals found

## The compiler fixes these for you

`compile_playbook_yaml` rewrites these slips in place and warns, so the playbook runs as meant. Fix the
source when you see the warning:

- `.items`, `.keys`, `.values`, `.get` (any dict method name) read without `()`: becomes `["items"]`.
  Bare `data.items` is the dict METHOD, so the step reads `<built-in method items ...>`.
- `| default(x)` right before `length`, `join`, `first` and similar: becomes `default(x, true)`, because a
  key that is present but null is not replaced by `default(x)`.
- `set_variable` names with `-` or `.`: renamed to `_`, with every reference rewritten.
- A `find_record` filter on a picklist label: becomes the item's IRI.
- An empty `config` on a connector whose only configuration is on an agent: bound to that agent.
- `vars.inputs.<name>` for a declared input: becomes `vars.input.params.<name>`.

And it refuses these, which fail or misbehave live: `for_each` over a value that is not a list, `| int` on
non-numeric text, a decision on a variable nothing sets.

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
