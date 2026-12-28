# `verify_write`

## In one minute

A write that reports success proves little: FortiSOAR ignores unknown field names and still answers 200, a picklist label can be refused after approval, and a playbook can finish green without touching the record. `verify_write` reads the record back and checks each field you expected, one finding per field.

Name a record and the values the write should have set. Any field that does not match makes the answer `partial` and names the field. It only reads.

```
verify_write(module="alerts", uuid="<alert uuid>", fields={"severity": "High", "status": "Closed"})
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `module` | The record's module (`alerts`). |
| `uuid` | The record's uuid. |
| `fields` | Field name to the value it should hold. A picklist value may be its label (`"High"`). To compare by item instead, pass `{"@id": "<picklist item IRI>", "itemValue": "<label it had>"}`: the same item under a new label is then reported as "value renamed", not as a failed write. |
| `assertions` | A list of checks that do not need a record id. See below. |

Pass `module` + `uuid` + `fields`, or `assertions`, or both.

### What it does

**Field check.** It reads `/api/3/<module>/<uuid>` and, for each field you named:

- A field the record does not have is a mismatch (the platform dropped it).
- A picklist or link is compared by its label or IRI, not by the object. Text compares ignoring case and surrounding spaces. An IRI matches its uuid.
- A picklist item that is the same item as the one you named, under a changed label, is reported as renamed.
- Anything else that differs is a mismatch, and when the record's value is a picklist item the answer adds how to confirm a rename.

**Assertions.** Three kinds, each run against the box:

| Kind | Passes when |
|---|---|
| `record_exists` | at least one record in `module` matches `filters` |
| `record_count` | the number of matches satisfies `op` (`eq`, `ne`, `gt`, `gte`, `lt`, `lte`) against `value` |
| `field_equals` | exactly one record matches `filters` and its (dotted) `field` equals `value` |

`filters` is a plain `{field: value}` dictionary, AND-combined. Use assertions to prove what a playbook did without knowing the record's uuid.

### What comes back

One finding per field or assertion, and `status` is `partial` if any failed:

```json
{
  "id": "verify_write-9ccc24aae6ac",
  "status": "partial",
  "findings": [
    {"claim": "severity is 'Low', expected 'High': the write did not take effect (the record holds item <picklist item uuid>, labelled 'Low'; if the write set that item, the value was renamed: expect {'@id': '/api/3/picklists/<picklist item uuid>', 'itemValue': 'High'} to confirm it)",
     "evidence": ["e1"], "confidence": "high"}
  ],
  "evidence": {"e1": "record /api/3/alerts/<alert uuid>#severity"},
  "next": [
    {"action": "debug_playbook_run(...) or repair_playbook(...)",
     "why": "the effect is missing; find why before retrying the write", "tier": 1}
  ]
}
```

A passing field reads `"severity is 'Low' as expected"`. A field the record lacks reads `"'nosuchfield' is not a field on the record, so the write did not set it"`. An assertion reads `"record_count on alerts does not hold: count 1 not gte 3"`.

### Reading the answer

- **`status: answered`**: every field and assertion held.
- **`status: partial`**: at least one did not; the finding names it. `next` points at `debug_playbook_run` or `repair_playbook` to find out why before retrying the write.
- **`status: blocked`**: nothing to check (no fields and no assertions were passed).
- **`evidence`** names the exact field that was read (`record /api/3/alerts/<uuid>#severity`).
- If the record could not be read, `unknowns` says the HTTP code, and no finding is made for that record's fields.

### What it does not do

It does not write, retry or fix. It checks only the fields you name, so a write that changed a field you did not list is not noticed. It does not wait: if a playbook is still running, wait for it first (`get_playbook_run` with `wait=true`).

### When to use it

After `create_record`, `update_record`, a bulk update, or a playbook run that should have changed a record. `create_record` and `update_record` already read back what they wrote; `verify_write` is the check you run later, or after a playbook, or with assertions.

See also: [`update_record`](../reference/tools.md#update_record), [`debug_playbook_run`](debug_playbook_run.md), [`repair_playbook`](repair_playbook.md), and the [prove-the-work skill](../reference/skills/prove-the-work.md).
