# Investigation reference

Companion to `SKILL.md`. Sources: NIST SP 800-61 Rev. 2 (incident handling),
the SANS PICERL flow, the MITRE ATT&CK matrix, and David Bianco's Pyramid of Pain.

## Contents

- Dispositions
- Confidence and severity
- Pyramid of pain (indicator quality)
- Analyst questions (who, what, when, where, how)
- ATT&CK follow-up hints
- Correlation and scoping checklist
- Escalation criteria
- Recommended next actions
- Write-up template

## Dispositions

| Disposition | Meaning | What the evidence must show |
|---|---|---|
| True Positive (TP) | The activity is malicious or policy-violating and matches the alert's logic. | Observed behaviour that the detection describes, confirmed by a second source where possible. |
| Benign True Positive (BTP) | The detection fired correctly, but the activity is authorised or expected. | The alert's logic matched; a business reason is confirmed (a scanner, a known admin job, an approved tool). Record who or what confirmed it. |
| False Positive (FP) | The detection fired on something that does not match what it was meant to catch. | Show the mismatch: the field, value or context that the rule misread. |
| Undetermined | The evidence does not settle it. | Name the missing evidence and the lookup or source that would settle it. |

Use Undetermined rather than guess. Do not mark FP only because one lookup came
back clean.

## Confidence and severity

- Confidence: high when two independent sources agree; medium when one strong
  source supports the claim; low when the claim rests on inference or on a
  single weak indicator.
- Severity rationale: name what raised or lowered the level (asset criticality,
  privileged user, many hosts, confirmed malware, data egress). Severity is the
  record's; a change needs the analyst's agreement.

## Pyramid of pain (indicator quality)

From the bottom to the top, the cost to the attacker rises:

1. Hashes: trivial to change. A known-bad hash is strong for that file only.
2. IP addresses: cheap to rotate. Reputation on an IP alone is weak; check it
   against the behaviour.
3. Domains: costlier, still changeable.
4. Network and host artifacts (user agents, paths, registry keys, service names).
5. Tools: the attacker's software. Matching it is a strong signal.
6. TTPs: the behaviour. The strongest evidence, and the hardest to fake.

Weigh a finding by the level it sits on. Two hashes and an IP reputation hit are
weaker than one confirmed TTP that the endpoint or SIEM saw directly.

## Analyst questions (who, what, when, where, how)

Answer each with a cited source or an explicit gap:

- Who: the user, the account's privilege, the process owner.
- What: the action, the object touched, the data involved.
- When: first and last seen, the order of events, the time zone.
- Where: host, subnet, destination, cloud account.
- How: the process chain, the vector, the technique (ATT&CK).

## ATT&CK follow-up hints

After a mapped behaviour, look for the next stage. Each row is a question to put
to the lookups and correlations, not an assumption that the stage happened.

| Observed | Look next for | Where to look |
|---|---|---|
| Execution (T1059 command interpreters, T1204 user execution) | Persistence (T1547 run keys, T1053 scheduled tasks, T1543 services), credential access (T1003), discovery (T1087, T1082) | Endpoint or EDR lookup on the host; audit of the host's process and service records |
| Initial access by phishing (T1566) | The same sender or subject to other users; execution from the attachment; mailbox rules (T1114.003) | `find_records` on alerts by email; mail-security lookup |
| Credential access or valid accounts (T1078, T1110) | Logons from new sources, privilege changes, lateral movement (T1021 remote services) | Auth logs in the SIEM (an MCP tool if registered); `find_records` on the user across hosts |
| Lateral movement (T1021, T1570) | The source host's own alerts; the same account on the destinations | Correlate by user and by destination host |
| Command and control (T1071, T1572) | Other hosts contacting the same domain or IP; beaconing intervals | Correlate by destination over a window; domain reputation as a supporting signal only |
| Exfiltration (T1041, T1567) | Volume and destination; the data classification of the source | Traffic logs (MCP tool if registered); asset record for criticality |
| Impact (T1486 encryption, T1490) | Scope: how many hosts, shadow copies, backups | Count alerts by host; treat as a case and escalate |
| Defence evasion (T1562 impair defences, T1070 indicator removal) | Whether logging or EDR was altered on the host | Audit of the host's agent status and logs |

Mark each ATT&CK mapping as observed (a tool result shows it) or inferred (the
behaviour suggests it). Only observed mappings go in the evidence list.

## Correlation and scoping checklist

- Same indicator (IP, domain, hash, URL) across alerts in a window: `find_records`
  with `where` and `count_only`.
- Same host or user across alerts and incidents: `find_records` grouped by host
  or user.
- Duplicates by source ID (the same upstream event ingested twice):
  `find_records(duplicates_only=true, group_by='sourceId')`.
- Prior incidents with the same pattern: `find_records(module='incidents', text=...)`.
- Scope: one host, one user, a subnet, or many. Many is a reason to escalate.
- Always write what was searched and what it returned, including empty results.

## Escalation criteria

Escalate to an incident or tier 2 when any of these holds, and say which:

- Confirmed true positive with a privileged account, a critical asset, or data
  leaving the environment.
- Execution, persistence or lateral movement observed (not only suspected).
- The same pattern on more than one host or user.
- Ransomware or destructive behaviour, or defence evasion on the affected host.
- Evidence that the activity is still running.
- Unresolved conflict between the analyst's read and the lookups, where the
  asset is important.

Do not escalate a false positive or an authorised benign true positive. Say why
it closes, and let the analyst close it.

## Recommended next actions

List them in priority order. Mark each one:

- `[read]`: a lookup or correlation you can run now.
- `[needs approval]`: a containment, eradication or recovery step (block an IP,
  isolate a host, disable an account, reset a credential). Never run it without
  the analyst's yes, and give the exact change.
- `[analyst]`: a question or check only a human can answer (was this change
  authorised, who owns this host).

## Write-up template

Post with `add_comment`. Keep each section short.

```
Disposition: <TP | BTP | FP | Undetermined>   Confidence: <high | medium | low>
Severity: <level> -- rationale: <what raised or lowered it>
Summary: <two sentences>

Timeline (UTC):
- <time> <who/what/where> [source: <record or lookup>]

ATT&CK:
- <tactic / technique> -- observed | inferred -- evidence: <source>

Evidence (facts, each with its source):
- <fact> [source]

Inference (not proven):
- <interpretation> -- basis: <facts above>

Scope: <what was searched, over what window, and what it returned, including nothing>

Gaps: <lookups or sources not configured or failed, and what they would have settled>

Recommendations:
- [read] ...
- [needs approval] ...
- [analyst] ...

Escalate: <yes to incident/tier 2 because <criterion> | no because <reason>>
```
