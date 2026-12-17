---
name: investigation
description: >-
  Investigate a FortiSOAR alert or case (incident) the way a SOC analyst does
  under NIST SP 800-61: triage whether it is real, scope it, enrich its
  indicators with the lookups this box has, correlate, map behaviour to MITRE
  ATT&CK, and write back a disposition with evidence kept apart from inference.
  Use when asked to investigate, triage, assess or explain an alert or case,
  to decide true or false positive, or to compare with FortiAI's verdict.
---

# Investigating an alert or case

Method: NIST SP 800-61 detection and analysis, then the PICERL flow (prepare,
identify, contain, eradicate, recover, lessons learned). This skill covers
identify and analysis only. It ends in a recommendation. Containment,
eradication and recovery are proposals until the analyst approves each one.
Dispositions, pyramid-of-pain weighting, ATT&CK follow-up hints and the write-up
template are in `reference.md` next to this file. Read it before the verdict.

## 1. Scope the record

- **First call:** `survey_box(goal=<the alert's subject>, modules=['alerts'])`. It warms the box's
  connectors, their operations and health in the background, so `investigate_alert` and the lookups
  after it answer in seconds instead of re-reading every connector.
- **Alert:** `investigate_alert(iri=<alert IRI>)` reads the record, pulls its
  indicators, and lists the connector lookups and registered MCP tools that fit
  each one. Read its `unknowns` as the gap list.
- **Case (incident):** `describe_module(module='incidents')` finds the alerts
  relationship field, then `list_related_records(module='incidents', ref=...,
  field=...)` lists its alerts. Run step 2 on each linked alert, then judge the
  case as a whole.
- Read the history with `record_timeline(ref=..., module=...)` (source history)
  and the analyst comments with `source=comments`. These are the trail to build on.
- Answer the triage questions before enriching: is it real (true positive,
  benign true positive, false positive or undetermined)? What is affected (the
  host or user, its criticality and privilege, found with `search_records` if
  those modules exist)? How far does it reach (one host or many)? What is the
  urgency? Write the priority as severity, scope and asset criticality together.

## 2. Discover what can look things up

- For an alert, `investigate_alert` already lists the healthy connector lookups that fit each
  indicator: use those before browsing. Otherwise `list_connectors(health=true)` shows what is
  configured and reachable in one call, and `list_connector_operations(connector=...)` what one
  connector offers. A connector that is not configured is a gap, not a reason to guess.
- `list_registered_mcp_tools(server=...)` shows what each registered MCP server
  can do (FortiSIEM, FortiAnalyzer, a threat-intel server). `list_ai_config`
  names the servers.
- `healthcheck_connector` (live) before relying on a connector that has failed before.

## 3. Enrich each indicator with the best-fitting lookup

- Run every lookup `investigate_alert` lists (up to three per indicator) before you
  judge. Do not skip one because of your own view of the indicator: a reserved
  address range, a test-looking alert name or a "probably empty" guess is not a
  reason. A lookup that returns nothing is a result, and it goes in the write-up.
  `data.pending_lookups` in the result is the count still to run.
- Reads run without approval: `lookup_connector_operation(connector, operation,
  params)` for connector reads, and `call_registered_mcp_tool` when the server
  marks the tool read-only.
- Anything that changes state (block, isolate, create, update) goes through
  `run_connector_operation` or `call_registered_mcp_tool`. Only after the analyst
  agrees to that exact change.
- Weigh what each lookup returns (reference.md, pyramid of pain). A reputation
  score on an IP is one weak signal. A hash or a behaviour matched in the
  endpoint or SIEM is strong.
- For every indicator with no fitting lookup, record the gap by name ("no
  configured lookup for user accounts") and carry on.
- No indicators on the record (a lost-device or asset alert, a case with no
  alerts): pull the identifiers from the description and the timeline (asset tag,
  owner, host name) and search those in `search_records` on the asset or endpoint
  modules. Say what that search found and did not find.

## 4. Correlate and scope

- Same indicator, host or user over a window:
  `find_records(module='alerts', where="sourceIp=<ip> and createDate > <start>", group_by=...)`
  and `count_only` for counts. Also search the same host, user and destination
  across other alerts and incidents.
- Duplicates by source ID: `find_records(module='alerts', duplicates_only=true,
  group_by='sourceId')`.
- Prior incidents with the same pattern: `search_records` on incidents by the
  key indicator.
- Say what was searched and what was found. "Searched 30 days of alerts for
  this host: nothing else" is a finding. A silent gap is not.
- Link related alerts to the case (`link_records`) only when the analyst asked
  or the workflow clearly calls for it. Otherwise list them in the write-up.

## 5. Build the timeline and answer the analyst questions

Order of work: scope (1), discover (2), enrich (3), correlate (4), timeline and
ATT&CK (5-6), judge (7), write back (8). Do not judge before step 3 is done.

Who, what, when, where, how, in time order. Each line cites its source record
or lookup result. Note where the times or sources disagree.

## 6. Map to MITRE ATT&CK

For each observed behaviour, give the tactic and technique and the evidence that
supports it. Mark a mapping as inferred when the evidence only suggests it. Use
the follow-up hints in reference.md to decide what to look for next (for example,
after execution, check persistence and lateral movement).

## 7. Judge, with evidence and inference apart

- Disposition: True Positive, Benign True Positive, False Positive, or
  Undetermined. Confidence: high, medium or low. Each with the evidence it rests on.
- Put facts (tool results with their source) in one list and interpretation in
  another. A claim with no source is inference and is labelled as such.
- Severity rationale: what raised it or lowered it.
- Escalate to an incident or tier 2 when reference.md's criteria are met. Say which
  criterion.

## 8. Write back (analysis only)

- Post the write-up as the last step, even when the analyst only asked what you
  think: `add_comment(module=..., ref=..., text=<write-up>)`, the structured summary
  from reference.md (disposition, confidence, severity rationale, timeline,
  ATT&CK mapping, evidence, gaps, recommendations). Say in your answer that you
  posted it and give the comment's reference. Skip the comment when the
  analyst asked for a read-only answer, or said not to change the record ("do not change
  the alert", "don't touch it"): a comment is a change to the record. Give the write-up in
  your answer instead and say you did not post it. The comment is how the work is seen: the
  record's Comments and Audit Log are what the next analyst, a manager and an
  auditor read, not your chat.
- Change a field with `update_record` only for what the analyst asked (for
  example, severity after their agreement). Never close or resolve the alert
  unless asked.
- Recommended containment goes in the write-up as "proposed, needs approval".
  It is not run.
- Do not delete or change other records. Do not write to records the analyst
  did not ask about.

## FortiAI comparison

`run_fortiai_investigation(ref, wait=true)`, or `get_investigation_result(task_id=...,
wait=true)` if one is already running. Compare only once `finished` is not false,
and state where your verdict and FortiAI's differ and why.
