# `repair_playbook`

## In one minute

`repair_playbook` turns a diagnosis into a corrected playbook. You pass it the id that `debug_playbook_run` returned and the playbook's YAML. For the problems it can fix by rule it edits the YAML and checks the result still validates; for everything else it says which step needs a hand edit and what is wrong.

It does not publish. It hands back the repaired YAML, and you push it with `publish_playbook` as a separate, approved step.

```
repair_playbook(follow_up="debug_playbook_run-0a4d838dfb89", yaml_text=<the playbook's YAML>)
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `follow_up` | Required. The `id` of a `debug_playbook_run` answer from this session. An id from another tool, or one the server does not know, is refused. |
| `yaml_text` | Required. The playbook's YAML. Read it back from the box with `get_playbook_yaml` if you did not write it. |

### What it does

It works from the findings the diagnosis already made, and reuses that diagnosis's evidence instead of reading the box again.

1. **Applies the machine fixes the diagnosis stated.** Each carries an exact old text and new text; if the old text is in your YAML, it is replaced.
2. **Fixes two mistakes by rule.**
    - A doubled IRI: a template that puts `/api/3/<module>/` in front of a value that is already a full IRI. The prefix is dropped.
    - An unfinished Jinja expression (`{{ ...` with no `}}`, reported by the platform as "end of template"). The missing `}}` is added.
3. **Names everything else as a hand edit.** Every finding that has no rule becomes "Needs a hand edit", with the original claim, so nothing the diagnosis said is lost.
4. **Does not edit for a connector failure.** If the diagnosis said the failure is the connector's (authentication, an unreachable host, a missing configuration), no playbook edit would help; the answer says so and points at the connector tools.
5. **Re-validates.** When it changed the YAML, the result is checked with the playbook validator, and the answer says whether the repaired playbook validates.

### What comes back

When it fixed something, the corrected YAML is in `data.yaml`. When it could not, `data` is absent and `unknowns` says `no change made`:

```json
{
  "id": "repair_playbook-8f4fca9c28bf",
  "status": "partial",
  "findings": [
    {"claim": "Needs a hand edit (no mechanical fix): The run failed at step 'Calc': CS-WF-8: The Jinja '{{ 1 / 0 }}' threw an error: 'division by zero'. Edit that step in the YAML, then compile_playbook_yaml and publish_playbook.",
     "evidence": ["e1", "e2"], "confidence": "medium"}
  ],
  "evidence": {"e1": "run 28257", "e2": "step Calc"},
  "unknowns": ["no change made"],
  "next": [
    {"action": "edit the step(s) named in the findings, then compile_playbook_yaml(yaml_text=...)",
     "why": "the fix is a hand edit", "tier": 3},
    {"action": "publish_playbook(yaml_text=...)", "why": "push the fix (approval-carded)", "tier": 3}
  ],
  "follow_up_of": "debug_playbook_run-0a4d838dfb89"
}
```

### Reading the answer

- **`status: answered`**: a fix was applied and the repaired playbook validates; take `data.yaml`.
- **`status: partial`**: a hand edit is listed (`unknowns` says `no change made`), or the repaired YAML did not validate.
- **`status: blocked`**: nothing to repair from: `follow_up` was missing, unknown or not a `debug_playbook_run` result, or no YAML was passed.
- **`findings`** say what was changed (`Fixed the doubled IRI: '<old>' -> '<new>'`) or what needs a hand edit.
- **`evidence`** points at the same run and step the diagnosis cited. It is carried over, not re-read.
- **`follow_up_of`** is the diagnosis the repair continued.
- **`next`** gives `publish_playbook(yaml_text=<data.yaml>)`, then `debug_playbook_run` or `verify_write` after the next run, to prove the run now succeeds and has its effect.

### What it does not do

It does not publish, run or delete anything. It only knows the fixes listed above; any other problem is a hand edit. It repairs the playbook the diagnosis described, so a diagnosis from a different playbook than your YAML changes nothing.

### When to use it

Right after `debug_playbook_run` named a failing step. If the answer is a hand edit, edit the named step yourself, check it with `compile_playbook_yaml`, and publish.

See also: [`debug_playbook_run`](debug_playbook_run.md), [`get_playbook_yaml`](../reference/tools.md#get_playbook_yaml), [`publish_playbook`](../reference/tools.md#publish_playbook), [`verify_write`](verify_write.md), and the [debug-and-repair skill](../reference/skills/debug-and-repair.md).
