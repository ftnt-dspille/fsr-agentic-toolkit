---
name: box-onboarding
description: >-
  Map an unfamiliar FortiSOAR box, explain a record's history, or compare two
  boxes. Use for "what is this box", "who changed this record", and
  "what differs between staging and production".
---

# Orienting on a box

## Map the box (read-only)

`survey_box` first: version, FortiAI state, how many MCP servers are registered, the
playbook log level, and the configured connectors that match your goal (the rest only as a
count). It also warms the box in the background (module schemas, every connector's operations and
health), so the calls after it answer from memory. Then `list_connectors(health=true)` for every
configured connector with its health in one call (not one `healthcheck_connector` per connector),
`list_modules` for custom modules, and report what looks broken with the
result that shows it. Nothing here needs an approval; if you are asked to approve a
change during a survey, something is wrong.

## When a check fails: read which half failed

`healthcheck_connector` answers in two parts. `status` / `config_status` says whether the
configuration exists and loads. `read_check` says whether a real read-only operation reached the
device. Read both before you call anything unreachable:

- `read_check.reachable: true` with `status: Success` is the proof that ends a connector's
  onboarding. A healthy `status` with `reachable: null` (`read_check.performed: false`) only means
  the configuration loads; it is not proof of a network path, so run one read operation yourself
  (`lookup_connector_operation`) before you call it working.
- `status: read_check_failed` with `error: "... Value not Provided"` means the connector has no
  default argument for its read operation. The device may be fine. Fix the configuration or pick a
  read operation that takes no argument; do not report the device as down.
- `status: Unavailable` or a network-level error means the device or the path is the problem. Check
  the configuration's address and port first, then the device.

Onboarding of a box ends when the survey lists every configured connector with its read check
passing or a named, explained exception, and you can state which device each one reached.

## Failure handling

- A login or read that answers 400 or 403 under many sessions is usually a session limit, not a
  bad credential. Make one retry after a pause; if it fails again, stop, report what you tried,
  and do not loop on login. Reuse one client for a batch of reads.
- A connector that fails its read check: stop at the first failing half (configuration or device),
  name it, and check that one only. Do not sweep every connector to find the same fault.
- A box or instance that refuses writes during a survey is a stop condition, not a retry.

## End proof

A box is onboarded when all of these hold, and you can state them:

- `list_connectors(health=true)` names every configured connector with its health, Available or a named exception (re-check a failing one live with `healthcheck_connector`);
- one read per connector, through `lookup_connector_operation`, returned data (not just a 200);
- the version, the modules you will use and the connectors' devices are written down, each with
  the call that proved it.

## Find the operation before you use it

A connector does not necessarily have the lookup you expect. Before a playbook calls
one, run `list_connector_operations(connector=...)` on this box and use an operation it
lists by name. For one operation's full parameters (including the ones that only apply to a
category, marked `when`, and every select's allowed `options`), pass `operation=<name>`; the
full listing of a big connector is paged and the paged pieces are not JSON. Live example: VirusTotal on 8.0.1 has no domain-reputation operation, so
a domain lookup must use the one it has (or another connector) instead of guessing.
If the operation you need is missing, say so; do not reuse a similar name.

## Record forensics

`record_timeline(module, ref)` merges audit rows and playbook runs;
`record_timeline(source="activity")` is the raw audit log and `source="comments"` the comments. Build the timeline in order:
when, which fields, and who (a person, an API user, or a playbook by name). Mark
any change you cannot attribute instead of guessing.

## Two boxes

Only when the server is set up for more than one box: `list_instances` names them and every tool takes
`instance`. A server bound to one box has neither; then compare the box with what the user tells you. Compare
version, connectors and versions, playbook collections, and custom modules, read-only.
Call out the differences that would break promoted content: a connector or version
missing on the target, a module field a playbook writes that the target lacks.
