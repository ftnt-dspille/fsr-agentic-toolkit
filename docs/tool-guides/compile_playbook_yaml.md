# `compile_playbook_yaml`

## In one minute

`compile_playbook_yaml` is the check an agent runs on a playbook's YAML before it publishes anything. With only
`yaml_text` it compiles the YAML offline and runs the grounded checks. With a `goal` (and `modules`) it also looks at the modules the playbook touches (their real fields, whether the caller can reach them, which connectors are configured), then runs the toolkit's pre-submit check on the YAML against this box's own connector and module catalog. If the YAML is sound it says so and hands back the next two calls: publish, then prove it ran on a test record. If not, it lists what must be fixed.

It does not write the playbook and it does not publish it. Writing the YAML stays with the agent; publishing is a separate, approved call.

```
compile_playbook_yaml(goal="comment on an alert when a ServiceNow incident exists",
                      modules=["alerts"], yaml_text="<the playbook YAML>")
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `goal` | Plain words for what the playbook should do. Used to pick the fields to look at and the connectors that match. Without it the call is the offline compile alone. |
| `modules` | API names of the modules the playbook reads or writes (`alerts`, `incidents`). Each is surveyed the way [`survey_box`](survey_box.md) does. |
| `yaml_text` | The playbook collection YAML. With `goal`, leave it out to get the "write it first" answer. |

### What it does with a goal

1. **Surveys the box** for the goal and modules, exactly like `survey_box`: field names and types, picklist values, the caller's read and write access, the configured connectors that match the goal. A survey that could not read something shows up in this answer's `unknowns`, prefixed `survey_box:`.
2. **Flags unusable modules.** A module the caller cannot read adds a `provision_module(...)` call to `next`, because a playbook writing to it would fail.
3. **Stops here without YAML.** With no `yaml_text` the answer is `partial` (or `blocked` when the survey found nothing), says "no playbook YAML yet", and points at `playbook_yaml_reference()` for the YAML shape.
4. **Checks the YAML** with the pre-submit check (`verify_playbook`) against this box's catalog: the connectors it names and their configurations, the modules and picklists. The catalog is built for this YAML from the live box, not from a packaged copy, so a connector that is configured here is not reported as unknown.
5. **Checks picklist calls.** A picklist reference written the wrong way round is reported as a required fix.
6. **Decides.** No required fixes and no unreadable modules: the answer is `answered` with the finding "the playbook passes the pre-submit check". Otherwise it is `partial` and each required fix (up to ten) is a finding starting "must fix before pushing".

### What comes back

A passing playbook:

```json
{
  "id": "<result id>",
  "status": "answered",
  "findings": [
    {"claim": "the playbook passes the pre-submit check", "evidence": ["e7"], "confidence": "high"}
  ],
  "next": [
    {"action": "publish_playbook(yaml_text=<this YAML>)",
     "why": "deploy it as a named collection (confirm with the user first)", "tier": 2},
    {"action": "create_record(module=..., data=...) then get_playbook_run(playbook=..., wait=true)",
     "why": "create a test record and prove the playbook ran and changed it", "tier": 1}
  ],
  "follow_up_of": "survey_box-…",
  "data": {"verify": {"ready_to_push": true, "required_fixes": []}}
}
```

When the YAML needs work, `data.verify.required_fixes` holds up to ten entries with a `message`, and `next` offers `playbook_yaml_reference(topic=<step type>)` for the accepted keys of the step to fix, then `compile_playbook_yaml(goal=...)` again.

### Reading the answer

- `status: answered` means the YAML passed and every module is readable. `partial` means fixes remain, a module is blocked, or no YAML was given.
- `ready_to_push` is the check's own verdict. It is a static check: it proves the YAML is well formed and its references resolve against this box, not that the playbook behaves. Running it is the next step.
- `follow_up_of` is the id of the survey this answer was built on.

### What it does not do

- It does not run or publish the playbook. For a one-call gate, publish, run and read-back use [`run_playbook_yaml`](run_playbook_yaml.md).
- It does not write YAML. Without `yaml_text` the answer carries no module facts of its own; call [`survey_box`](survey_box.md) (or pass `modules` and read `describe_module`) for the field names to write from.

### When to use it

After drafting a playbook and before `publish_playbook`, and again after each fix. It is cheap and read-only.

See also: [`compile_playbook_yaml` in the tool reference](../reference/tools.md#compile_playbook_yaml), [`run_playbook_yaml`](run_playbook_yaml.md), [`survey_box`](survey_box.md), and the [playbook-authoring skill](../reference/skills/playbook-authoring.md).
