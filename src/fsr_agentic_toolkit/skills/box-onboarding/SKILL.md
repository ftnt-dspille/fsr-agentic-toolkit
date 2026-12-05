---
name: box-onboarding
description: >-
  Map an unfamiliar FortiSOAR box, explain a record's history, or compare two
  boxes. Use for "what is this box", "who changed this record", and
  "what differs between staging and production".
---

# Orienting on a box

## Map the box (read-only)

`survey_box` first: version, FortiAI state, registered MCP servers, configured
connectors. Then `healthcheck_connector` on each configured connector,
`list_modules` for custom modules, and report what looks broken with the
result that shows it. Nothing here needs an approval; if you are asked to approve a
change during a survey, something is wrong.

## Find the operation before you use it

A connector does not necessarily have the lookup you expect. Before a playbook calls
one, run `list_connector_operations(connector=...)` on this box and use an operation it
lists by name. Live example: VirusTotal on 8.0.1 has no domain-reputation operation, so
a domain lookup must use the one it has (or another connector) instead of guessing.
If the operation you need is missing, say so; do not reuse a similar name.

## Record forensics

`record_timeline(module, ref)` merges audit rows and playbook runs;
`record_timeline(source="activity")` is the raw audit log and `source="comments"` the comments. Build the timeline in order:
when, which fields, and who (a person, an API user, or a playbook by name). Mark
any change you cannot attribute instead of guessing.

## Two boxes

`list_instances` names the configured boxes; every tool takes `instance`. Compare
version, connectors and versions, playbook collections, and custom modules, read-only.
Call out the differences that would break promoted content: a connector or version
missing on the target, a module field a playbook writes that the target lacks.
