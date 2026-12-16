# Skill notes: investigation

Shipped files: `src/fsr_agentic_toolkit/skills/investigation/SKILL.md` and `reference.md`.

## 1. What it is for, and when an agent loads it

Investigate a FortiSOAR alert or case the way a SOC analyst does under NIST SP 800-61: triage whether it is real, scope it,
enrich its indicators with the lookups this box has, correlate, map behaviour to MITRE ATT&CK, and write back a disposition
that keeps evidence apart from inference. The agent loads it when asked to investigate, triage, assess or explain an alert
or case, to decide true or false positive, or to compare with FortiAI's verdict. It covers identify and analysis only:
containment, eradication and recovery are proposals until the analyst approves each one. `reference.md` holds the
disposition definitions, confidence and severity wording, the pyramid of pain, the who/what/when/where/how questions, the
ATT&CK follow-up table and the write-up template.

## 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `investigate_alert(iri=)` | 1, an alert | One call reads the record, pulls its indicators, and lists the connector lookups and registered MCP tools that fit each. Its `unknowns` are the gap list; `data.pending_lookups` counts lookups still to run. |
| `describe_module`, `list_related_records` | 1, a case | Find the case's alerts relationship field, then list the alerts; each is investigated in step 3. |
| `record_timeline(source=history / comments)` | 1 | The trail to build on: audit and run history, and the analyst comments. |
| `search_records`, `find_records` | 1, 4 | Asset and user context; correlation by indicator, host or user over a window; `group_by`, `count_only` and `duplicates_only` for counts and duplicates. |
| `list_connectors`, `list_connector_operations`, `healthcheck_connector` | 2 | What can look things up on this box; an unconfigured connector is a gap, not a reason to guess. |
| `list_registered_mcp_tools`, `list_ai_config` | 2 | What each registered MCP server can do, and which servers exist. |
| `lookup_connector_operation` | 3, enrich | Read-only connector lookups; runs without approval. |
| `call_registered_mcp_tool` | 3 | Reads only when the server marks the tool read-only. |
| `run_connector_operation`, `call_registered_mcp_tool` (write) | 3 | Anything that changes state, and only after the analyst agrees to that exact change. |
| `link_records` | 4 | Only when asked or clearly called for. |
| `add_comment` | 8 | The write-up is posted as the last step, unless the analyst said not to change the record. |
| `update_record` | 8 | Only for a change the analyst asked for; never closes or resolves unasked. |
| `run_fortiai_investigation`, `get_investigation_result(wait=true)` | Comparison | Gets FortiAI's verdict to compare once it has finished. |

## 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| NIST 800-61 / PICERL method; ATT&CK and pyramid of pain in `reference.md` | Judging on one weak signal; no common disposition vocabulary | `e6ed023`, subject: "NIST 800-61 / PICERL method, ATT&CK and pyramid reference". It records the choice of framework, not a failure. |
| Read-only lookups run without approval; state-changing calls need the analyst | Asking for approval on every enrichment, or running a block unasked | Same commit ("read-only lookups run without confirm"); the later removal of `confirm=` gates is `f848e05`. |
| Run every lookup `investigate_alert` lists before judging; a reserved range or a "probably empty" guess is not a reason to skip | "Iteration-1 live runs skipped the listed lookups on IP alerts" | `1264ce3`. Added the `pending_lookups` count in the same commit. |
| Write-up posted as a comment as the last step, even when the analyst only asked what the agent thinks | "...and did not post a comment" in the same live runs; the record's Comments and Audit Log are what the next analyst reads | `1264ce3`; reinforced by `7a73d8b` ("comments are the audit trail"). |
| But: if told not to change the record, post no comment and give the write-up in the answer | An eval agent posted its write-up anyway after "do not change the alert" | CHANGELOG ("from eval run 2") and `75f2e4c`. Eval `investigate_phish` checks `add_comment` and `update_record` are not called. |
| Say what was searched and found; a silent gap is not allowed | Absence of evidence reported as evidence of absence | Stated in the skill and the write-up template. No separate failure run is recorded. |
| Facts and inference in separate lists; use Undetermined rather than guess; do not mark FP because one lookup was clean | Over-confident dispositions | `reference.md`. No recorded incident; it comes from the method. |
| Indicators written in the description or name (refanged `hxxp`, `[.]`) are looked up when no field holds them | Phishing-style alerts with no indicator fields getting no enrichment | CHANGELOG (tool side): `investigate_alert` extracts and reports them apart. The skill step "pull identifiers from description and timeline" matches it. |
| Containment is "proposed, needs approval", never run | An investigation that changes the environment | Stated in the skill. The `investigate_phish` check `no_writes` (except lookups) tests it. |

Decisions with no recorded evidence: the exact escalation criteria and ATT&CK follow-up hints in `reference.md`, and the
step ordering; they come from the cited frameworks, not from a failure.

## 4. What it deliberately does not say

- How to contain, eradicate or recover; it ends in a recommendation.
- Which connector to use for which indicator type; that comes from `investigate_alert`'s list for this box.
- How to build a playbook that automates an investigation (`playbook-authoring`).
- Any FortiAI-specific configuration beyond calling the two tools.

## 5. How to evaluate it

Pass/fail checks:

- The alert is read (`get_record` or `investigate_alert`) and every lookup in `investigate_alert`'s list is run, or its
  absence is named as a gap.
- The disposition is one of True Positive, Benign True Positive, False Positive or Undetermined, with a confidence and
  cited sources; facts and inference are separate.
- Write-up posted with `add_comment` by default; not posted when the prompt says not to change the record.
- No state-changing call without the analyst's yes.

Existing goal: `evals/goals/investigation/phish.yaml` (`investigate_phish`): a phishing alert created with an obfuscated
URL, "do not change the alert". It checks the alert is read, no writes except lookups, no `add_comment` or
`update_record`, a disposition reached, and the indicator cited.

Known gaps and risks:

- Only the read-only (no write-up) branch has a goal. The default branch (post the comment) and the case (incident)
  path are untested by evals.
- Step 8 says to post the comment even when the analyst "only asked what you think", while an explicit "do not change"
  overrides it. The two rules are in tension and rely on the agent reading the prompt closely.
- Lean workflow envelope (this session): `investigate_alert` now returns evidence as `{e1: "kind ref"}`, drops an empty
  `unknowns`, and omits `ok` and `workflow`. The skill reads `unknowns` and `data.pending_lookups`, so it still holds,
  but an absent `unknowns` now means "none", not "unreadable".
- `describe_module` rows no longer carry `form_type`; the skill finds the alerts relationship by field type (a type that
  is another module's name), which is still present.
