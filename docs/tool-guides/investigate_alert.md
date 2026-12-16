# `investigate_alert`

## In one minute

`investigate_alert` gathers the evidence for an alert and tells the agent which lookups to run. It reads the alert, finds the indicators on it (IP addresses, hosts, users, URLs, domains, hashes, email addresses), and lists, for each kind, the enrichment lookups that exist on this box: read-only connector operations on healthy connectors, and registered MCP tools. Each lookup comes back as a ready-to-run next call with the indicator already filled in.

It does the deterministic half of an investigation and **does not judge**. It never decides whether the alert is real. That is the agent's job, after it has run the lookups.

```
investigate_alert(iri="/api/3/alerts/<uuid>")
```

## In detail

### Arguments

| Argument | What it does |
|---|---|
| `iri` | The alert's IRI, `/api/3/<module>/<uuid>`. A bare uuid is refused: the module is part of the IRI. |

### What it does, in order

1. **Reads the record.** If it cannot, the call stops (`blocked`) and says which read failed.
2. **Takes indicators from the record's fields**: source and destination IP, host names, user names, domain, URL, file hashes and sender or recipient addresses, by their usual field names.
3. **Takes indicators from the record's free text** (description, name, source data), after un-defanging (`hxxp`, `[.]`, `[@]`). Analysts and mail gateways often put indicators there when no field is filled. A URL's host is added as a domain. The finding says which ones came from text.
4. **Finds lookups for each indicator kind.** From the box's configured connectors it keeps read-only operations that take a parameter of that kind (an `ip` or `indicator` parameter for an IP, and so on), only on connectors that are active and pass a live health check (up to eight connectors are checked). Operations whose name or title mentions the kind rank first. It also searches the tools of the MCP servers registered on the box.
5. **Writes the next calls.** Up to three connector lookups per kind, each as `lookup_connector_operation(connector=…, operation=…, params={…: <the indicator>})`, plus up to three registered MCP tools per kind as `call_registered_mcp_tool(...)`.

### What comes back

A trimmed example, with the indicators replaced by documentation addresses:

```json
{
  "id": "investigate_alert-…",
  "status": "partial",
  "findings": [
    {"claim": "indicators on the record: ip: 203.0.113.7, 198.51.100.4; host: mail-relay-01; user: administrator",
     "evidence": ["e1"], "confidence": "high"},
    {"claim": "17 configured connector lookups for ip", "evidence": ["e2"], "confidence": "medium"}
  ],
  "evidence": {"e1": "record /api/3/alerts/<uuid>", "e2": "op connector lookups for ip"},
  "unknowns": [
    "15 connector lookup(s) listed above have not run: run every one before you judge; a lookup that returns nothing is still a result",
    "no verdict yet: run the lookups, then judge and write the summary back with add_comment"
  ],
  "next": [
    {"action": "lookup_connector_operation(connector='virustotal', operation='query_ip', params={'ip': '203.0.113.7'})",
     "why": "enrich 203.0.113.7 (Get IP Reputation)", "tier": 1},
    {"action": "call_registered_mcp_tool(server='SOC Framework', tool='enrich_indicator')",
     "why": "registered MCP tool that can look up ip 203.0.113.7 (…)", "tier": 1}
  ],
  "data": {"indicators": {"ip": ["203.0.113.7", "198.51.100.4"], "host": ["mail-relay-01"], "user": ["administrator"]},
           "indicators_from_text": {}, "pending_lookups": 15,
           "mcp_candidates": {"ip": [{"server": "SOC Framework", "tool": "enrich_indicator", "params": ["…"]}]}}
}
```

### Reading the answer

- `data.indicators` is everything found, by kind. `data.indicators_from_text` is the part that came from free text rather than a field, which is less certain.
- `status` is `partial` whenever lookups are still to run, which is nearly always: the tool counts them in `data.pending_lookups` and says to run every one before judging, because a lookup that returns nothing is still a result.
- A kind with no healthy lookup produces an `unknowns` line (`no configured, healthy connector lookup for hash (…)`). That is a gap to report, not a reason to skip the indicator.
- An alert with no indicators returns a finding saying so, and suggests pivoting to related records.

### What it does not do

It does not run the lookups, call any MCP tool, decide a verdict, or write anything to the alert. The agent runs the lookups, judges, and writes its conclusion back with `add_comment`. Indicator extraction by pattern can misread text (a vendor attack name that looks like a domain, for example), so check the indicators before trusting a lookup on them.

### When to use it

At the start of any "investigate", "triage" or "is this real" request on an alert or case. It replaces working out by hand which connectors and tools can enrich which indicator.

See also: [`lookup_connector_operation`](../reference/tools.md#lookup_connector_operation), [`call_registered_mcp_tool`](../reference/tools.md#call_registered_mcp_tool), [`add_comment`](../reference/tools.md#add_comment), [`investigate_alert` in the full reference](../reference/tools.md#investigate_alert), and the [investigation skill](../reference/skills/investigation.md).
