"""investigate_alert: gather an alert's evidence, and make its verdict the result.

``investigate_alert`` does the deterministic half: reads the record, pulls the
indicators off it, and lists the enrichment lookups configured here for each
indicator type. It does not judge; the judging model calls those lookups and
emits a verdict card. ``from_verdict`` turns that delivered card (findings
already citing tool-call ids) into a WorkflowResult with the same evidence, so
an outside agent and the on-box assistant get one shape.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .result import Evidence, WorkflowResult, WorkflowRun

# Record fields that carry indicators, by enrichment target type.
_INDICATOR_FIELDS: dict[str, tuple[str, ...]] = {
    "ip": ("sourceIp", "destinationIp", "sourceip", "destinationip", "ipAddress"),
    "host": ("hostName", "computerName", "deviceName", "sourceHost", "destinationHost"),
    "user": ("userName", "sourceUser", "targetUser", "user"),
    "domain": ("domain", "destinationDomain"),
    "url": ("url", "destinationUrl"),
    "hash": ("fileHash", "md5", "sha1", "sha256"),
    "email": ("emailFrom", "senderEmail", "emailTo"),
}
_IRI = re.compile(r"^/api/3/[A-Za-z0-9_]+/[A-Za-z0-9-]+$")


def _indicators(record: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for kind, names in _INDICATOR_FIELDS.items():
        vals = []
        for n in names:
            v = record.get(n)
            if isinstance(v, str) and v.strip() and v.strip() not in vals:
                vals.append(v.strip())
        if vals:
            out[kind] = vals
    return out


_TEXT_FIELDS = ("description", "name", "sourcedata", "sourceData")
_RX = {
    "url": re.compile(r"\bhttps?://[^\s<>\"')\]]+", re.IGNORECASE),
    "email": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "ip": re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"),
    "hash": re.compile(r"\b(?:[A-Fa-f0-9]{64}|[A-Fa-f0-9]{40}|[A-Fa-f0-9]{32})\b"),
    "domain": re.compile(r"\b(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}\b"),
}
#: A dotted name whose last label is not a two-letter country code or one of these is not taken as a domain:
#: attack names ("MS.RDP.Brute.Force") and file names ("report.final") matched the pattern alone.
_TLDS = frozenset({"com", "net", "org", "edu", "gov", "mil", "int", "info", "biz", "name", "pro", "mobi", "xyz", "top", "site", "online", "app", "dev", "cloud", "tech", "shop", "club", "live", "store", "work", "link", "click", "zip", "mov", "onion", "local", "lan", "corp", "internal"})


def _plausible_domain(name: str) -> bool:
    tld = name.rsplit(".", 1)[-1].lower()
    return len(tld) == 2 or tld in _TLDS


def _refang(text: str) -> str:
    return (text.replace("hxxp", "http").replace("hXXp", "http").replace("[.]", ".").replace("(.)", ".")
            .replace("[:]", ":").replace("[@]", "@"))


def _text_indicators(record: dict[str, Any]) -> dict[str, list[str]]:
    """Indicators written in the record's free text (description, name, source data), refanged. Analysts and
    mail gateways put them there when no indicator field is filled."""
    text = _refang(" ".join(str(record.get(f) or "") for f in _TEXT_FIELDS))
    text = re.sub(r"<[^>]+>", " ", text)  # descriptions are often HTML
    out: dict[str, list[str]] = {}
    seen: set[str] = set()
    for kind in ("url", "email", "ip", "hash", "domain"):
        for m in _RX[kind].finditer(text):
            v = m.group(0).rstrip(".,;:")
            low = v.lower()
            if kind == "domain" and (any(low in x for x in seen) or re.fullmatch(r"[\d.]+", v)
                                     or not _plausible_domain(v)):
                continue  # part of a URL or email already taken, or an IP
            if low not in seen:
                seen.add(low)
                out.setdefault(kind, []).append(v)
    for u in out.get("url", []):  # the URL's host is a domain to look up too
        host = re.sub(r"^https?://", "", u, flags=re.IGNORECASE).split("/")[0].split(":")[0]
        if host and not re.fullmatch(r"[\d.]+", host) and host.lower() not in [d.lower() for d in out.get("domain", [])]:
            out.setdefault("domain", []).append(host)
    return out


# Parameter names that carry an indicator of each kind: an operation that takes one of these can look the
# indicator up. The name/title words below rank such operations above ones that only share a parameter.
_INDICATOR_PARAMS: dict[str, frozenset[str]] = {
    "ip": frozenset({"ip", "ip_address", "ipaddress", "ipv4", "ip_addr", "ioc", "indicator", "observable"}),
    "host": frozenset({"hostname", "host", "host_name", "endpoint", "endpoint_id", "device", "device_name",
                       "asset", "collector", "collector_id", "agent_id", "computer_name"}),
    "user": frozenset({"user", "username", "user_name", "account", "login", "user_id"}),
    "domain": frozenset({"domain", "domain_name", "fqdn", "domains"}),
    "url": frozenset({"url", "uri", "link"}),
    "hash": frozenset({"hash", "md5", "sha1", "sha256", "file_hash", "filehash", "sample", "indicator"}),
    "email": frozenset({"email", "email_address", "sender", "mail"}),
}
_KIND_WORDS: dict[str, frozenset[str]] = {
    "ip": frozenset({"ip", "reputation", "geoip", "blocklist", "ioc"}),
    "host": frozenset({"host", "endpoint", "device", "asset", "collector"}),
    "user": frozenset({"user", "account", "identity", "login"}),
    "domain": frozenset({"domain", "dns", "whois", "fqdn"}),
    "url": frozenset({"url", "web", "http"}),
    "hash": frozenset({"hash", "malware", "sample", "file"}),
    "email": frozenset({"email", "mail", "sender"}),
}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _has_param(kind: str, params: list[str]) -> bool:
    wanted = _INDICATOR_PARAMS.get(kind, frozenset())
    return any(p.lower() in wanted for p in params)


def _rank(kind: str, name: str, title: str = "") -> int:
    """0 when the operation or tool name says it is about this indicator kind, 1 when only its parameter does."""
    return 0 if _KIND_WORDS.get(kind, frozenset()) & (_words(name) | _words(title)) else 1


def _mcp_candidates(kind: str, inventory: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Registered MCP tools that can look up this kind: the tool takes an indicator parameter, or its name or
    description says it is about this kind. Both first, then parameter-only, then name-only."""
    scored = []
    for srv in inventory or []:
        for t in srv.get("tools") or []:
            params = list(t.get("params") or [])
            by_param = _has_param(kind, params)
            by_name = _rank(kind, str(t.get("name") or "").replace("_", " "), str(t.get("description") or "")) == 0
            if not (by_param or by_name):
                continue
            order = 0 if (by_param and by_name) else 1 if by_param else 2
            scored.append((order, {"server": srv.get("server"), "tool": t.get("name"),
                                   "read_only": t.get("read_only"), "params": params}))
    return [c for _, c in sorted(scored, key=lambda x: x[0])]


def investigate_alert(iri: str,
                      mcp_inventory: list[dict[str, Any]] | Callable[[], list[dict[str, Any]]] | None = None,
                      connector_lookups: Callable[[str], list[dict[str, Any]]] | None = None) -> WorkflowResult:
    """``mcp_inventory``: the registered MCP servers and their tools (``[{server, tools:[{name,
    description, read_only}]}]``), or a callable returning it: it is then read only when the alert has an
    indicator to look up (one request per registered server, about 1.5s each on an 8.0.1 box). ``connector_lookups(kind)``: the configured, read-only, healthy connector
    operations that can look up an indicator of that kind (``[{connector, operation, title, params}]``).
    Both are read by the caller from the box."""
    run = WorkflowRun("investigate_alert")
    if not _IRI.fullmatch(iri or ""):
        run.unknown(f"{iri!r} is not a record IRI (/api/3/<module>/<uuid>)")
        return run.result("blocked")
    from fsr_playbooks.mcp_server.tools_triage import get_record
    got = get_record(iri=iri)
    if not got.get("ok"):
        run.evidence("record", iri, str(got.get("message") or got)[:200], ok=False)
        run.unknown(f"could not read {iri}: {got.get('code')}")
        return run.result("blocked")
    rec = got.get("record") or {}
    rev = run.evidence("record", iri, ", ".join(
        f"{k}={rec.get(k)}" for k in ("name", "severity", "status", "type") if rec.get(k)))
    inds = _indicators(rec)
    from_text = {k: [v for v in vs if v not in inds.get(k, [])] for k, vs in _text_indicators(rec).items()}
    from_text = {k: v for k, v in from_text.items() if v}
    field_inds = {k: list(v) for k, v in inds.items()}  # what the indicator fields hold, before the text ones join
    if from_text:
        run.finding("indicators written in the record's text (not in indicator fields): " + "; ".join(
            f"{k}: {', '.join(v)}" for k, v in from_text.items()), [rev], "medium")
        for k, vs in from_text.items():
            inds.setdefault(k, []).extend(vs)
    run.data["indicators"] = inds
    run.data["indicators_from_text"] = from_text
    if not inds:
        run.finding("the record carries no indicator fields to enrich", [rev], "medium")
        run.unknown("no indicators: pivot to related records or the source system")
        return run.result()
    if field_inds:  # the text-derived ones are already in the finding above: say each indicator once
        run.finding("indicators on the record: " + "; ".join(
            f"{k}: {', '.join(v)}" for k, v in field_inds.items()), [rev], "high")

    if callable(mcp_inventory):
        mcp_inventory = mcp_inventory()
    candidates: dict[str, list[dict[str, Any]]] = {}
    pending = 0
    for kind, values in inds.items():
        rows = connector_lookups(kind) if connector_lookups else []
        if not rows:
            run.unknown(f"no configured, healthy connector lookup for {kind} ({values[0]})")
        else:
            aev = run.evidence("op", f"connector lookups for {kind}", str(rows)[:400])
            run.finding(f"{len(rows)} configured connector lookups for {kind}", [aev], "medium")
        pending += min(len(rows), 3)
        for row in rows[:3]:
            first = (row.get("params") or ["<param>"])[0]
            run.next(f"lookup_connector_operation(connector='{row['connector']}', "
                     f"operation='{row['operation']}', params={{'{first}': '{values[0]}'}})",
                     f"enrich {values[0]} ({row.get('title') or row['operation']})", 1)
        found = _mcp_candidates(kind, mcp_inventory or [])
        if found:
            candidates[kind] = found
            for c in found[:3]:
                ro = c.get("read_only")
                how = ("server marks it read-only" if ro else "a write" if ro is False
                       else "the server does not say whether it only reads: check its description")
                run.next(f"call_registered_mcp_tool(server='{c['server']}', tool='{c['tool']}')",
                         f"registered MCP tool that can look up {kind} {values[0]} ({how})", 1)
        elif mcp_inventory is not None and not mcp_inventory:
            run.unknown(f"no registered MCP servers on this box to search for {kind}")
        else:
            run.unknown(f"no registered MCP tool mentions {kind} lookups")
    if candidates:
        run.data["mcp_candidates"] = candidates
    run.data["pending_lookups"] = pending
    if pending:
        run.unknown(f"{pending} connector lookup(s) listed above have not run: run every one before you judge; "
                    "a lookup that returns nothing is still a result")
    run.unknown("no verdict yet: run the lookups, then judge and write the summary back with add_comment")
    return run.result()


def from_verdict(card: dict[str, Any], turn_registry: dict[str, dict[str, Any]]
                 ) -> WorkflowResult:
    """A delivered verdict card as a WorkflowResult. ``turn_registry`` is the
    turn's ``TurnEvidence.valid_ids()``; each cited id becomes evidence."""
    run = WorkflowRun("investigate_alert")
    for eid, info in (turn_registry or {}).items():
        run._add(eid, Evidence(kind="op", ref=str(info.get("name") or "?"),
                               excerpt=str(info.get("args") or info.get("finding") or "")[:300]),
                 ok=info.get("ok") is True)
    conf = card.get("confidence")
    level = ("high" if isinstance(conf, (int, float)) and conf >= 0.8
             else "low" if isinstance(conf, (int, float)) and conf < 0.5 else "medium")
    for f in card.get("findings") or []:
        run.finding(str(f.get("claim")), list(f.get("evidence") or []), level)
    for u in card.get("unknowns") or []:
        run.unknown(str(u))
    for a in card.get("recommended_actions") or []:
        run.next(str(a.get("tool") or a.get("label")), str(a.get("label") or ""),
                 int(a.get("tier") or 3))
    run.data.update({k: card.get(k) for k in ("disposition", "severity", "confidence",
                                              "summary") if k in card})
    return run.result()
