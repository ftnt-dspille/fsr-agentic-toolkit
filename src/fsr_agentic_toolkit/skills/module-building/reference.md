# Module building: reference

Companion to `SKILL.md`.

## Field specs

`{"name": "hostname", "type": "text", "required": true}`

| type | Notes |
|---|---|
| text | Short string. Use for identifiers such as an asset tag |
| richtext | Long notes |
| integer, decimal | Numbers |
| boolean | Yes/no |
| date | Stored as epoch seconds on the box; the record tools convert ISO for you |
| picklist | `"picklist": "<list name>"`; the list must exist (or pass `picklists={name: [values]}`) |
| lookup | Relationship to another module; name the target module |

Names are lowercase with underscores. Mark `required` only when a record is meaningless
without the value. Do not make every field required to be safe.

## Picklists

- Reuse first: `picklists(name=<list>)` lists values; `picklists(name=<list>, value=<label>)` resolves one.
- A new list: `provision_module(..., picklists={"Loaner Status": ["Available", "Checked Out", "Lost"]})`.
- Write records with the label. Do not compare or write a picklist by its text inside playbook
  conditions: see playbook-authoring.

## Roles

- `survey_box(modules=[...])` gives the caller's access per module. A user only sees a module if one of their roles is granted.
- Grant the narrowest role that needs read and write. Use Full App Permissions only when the user
  asks for it or the module is an admin's own.
- A module without a grant answers 403 to every record write, even when it was created.

## Staged changes and publish

- Publish ships every staged schema change on the box, not only this module's.
- provision_module refuses when other changes are staged. Report whose they are and let their owner publish.
- `publish_only=true` commits all staged changes at once; it is destructive-hinted and is for the owner of those changes.

## Proof

Module live + caller can create (from provision_module) + one record created + read back with
`verify_write` and its fields matching. A failed `verify_write` lists `mismatches`; report them.
