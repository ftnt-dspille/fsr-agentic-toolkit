"""Time every read-only MCP tool against a live box and count the FortiSOAR calls each one makes.

    python scripts/bench_tools.py --env /path/to/.env.<box> [--only name,name] [--json out.json] [--repeat 2]

Each tool runs through ``tools.dispatch`` exactly as the MCP server runs it. The FortiSOAR client's
``get``/``post``/``put``/``delete`` are wrapped to count calls per endpoint shape, so a slow tool shows
*why* it is slow (one heavy call, or many small ones). Arguments come from the box itself: a recent
alert, run, playbook, dashboard and connector are looked up first, so the script needs no fixtures.
Write tools are never called.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from typing import Any

from pyfsr import FortiSOAR

from fsr_agentic_toolkit.verbs.tools import REGISTRY, dispatch

_ID = re.compile(r"^(\d+|[0-9a-f]{32}|[0-9a-f-]{36})$")


def _shape(endpoint: str) -> str:
    path = str(endpoint).split("?")[0].rstrip("/")
    return "/".join("<id>" if _ID.match(p) else p for p in path.split("/"))


class Counting:
    """Wraps the client's HTTP verbs; ``calls`` counts per (verb, endpoint shape)."""

    def __init__(self, client: FortiSOAR) -> None:
        self.calls: Counter[str] = Counter()
        for verb in ("get", "post", "put", "patch", "delete"):
            orig = getattr(client, verb, None)
            if orig is None:
                continue

            def wrapped(endpoint, *a, _orig=orig, _verb=verb, **k):
                self.calls[f"{_verb.upper()} {_shape(endpoint)}"] += 1
                return _orig(endpoint, *a, **k)

            setattr(client, verb, wrapped)


def fixtures(c: FortiSOAR) -> dict[str, Any]:
    """Real ids on this box for the tools' arguments."""
    fx: dict[str, Any] = {"module": "alerts"}
    alerts = c.records("alerts").list(limit=1, raw=True).members
    if alerts:
        fx["alert_uuid"] = alerts[0]["uuid"]
        fx["alert_iri"] = alerts[0]["@id"]
    runs = c.playbooks.execution_history(limit=5)
    for r in runs:
        d = r.model_dump(by_alias=True)
        if d.get("pk"):
            fx["run_pk"] = str(d["pk"])
            fx["playbook"] = d.get("name")
            break
    dashes = c.dashboards.list() if hasattr(c, "dashboards") else []
    if dashes:
        d0 = dashes[0]
        fx["dashboard"] = d0.get("name") if isinstance(d0, dict) else getattr(d0, "name", None)
    fx["connector"] = "code-snippet"
    fx["operation"] = "python_inline_code_editor"
    return fx


def cases(fx: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Arguments per read tool. A tool missing here runs with no arguments if it needs none."""
    a, run, pb = fx.get("alert_uuid"), fx.get("run_pk"), fx.get("playbook")
    return {
        "whoami": {},
        "list_modules": {},
        "list_roles": {},
        "list_ai_config": {},
        "survey_box": {},
        "survey_box(goal)": {"goal": "triage phishing alerts"},
        "describe_module": {"module": "alerts"},
        "describe_module(compact)": {"module": "alerts", "compact": True},
        "get_record": {"module": "alerts", "ref": a},
        "get_record(summary)": {"module": "alerts", "ref": a, "summary": True},
        "search_records": {"module": "alerts", "term": "test", "limit": 10},
        "find_records": {"module": "alerts", "where": "severity=High", "limit": 10},
        "find_records(count)": {"module": "alerts", "where": "severity=High", "count_only": True},
        "find_records(group_by)": {"module": "alerts", "group_by": "status"},
        "find_records(duplicates)": {"module": "alerts", "duplicates_only": True, "group_by": "name"},
        "list_related_records": {"module": "alerts", "ref": a, "field": "indicators", "limit": 10},
        "verify_write": {"module": "alerts", "uuid": a, "fields": ["name"]},
        "record_timeline": {"ref": fx.get("alert_iri"), "limit": 20},
        "picklists": {},
        "picklists(name)": {"name": "AlertStatus"},
        "list_connectors": {},
        "list_connectors(configs)": {"configs": True},
        "list_connector_operations": {"connector": fx["connector"], "names_only": True},
        "lookup_connector_operation": {"connector": fx["connector"], "operation": fx["operation"]},
        "healthcheck_connector": {"connector": fx["connector"]},
        "list_playbook_runs": {"limit": 20},
        "list_playbook_runs(playbook)": {"playbook": pb, "limit": 10},
        "get_playbook_run": {"run_pk": run},
        "get_playbook_run(steps)": {"run_pk": run, "steps": True},
        "debug_playbook_run": {"playbook_or_id": run},
        "get_execution_context": {"run_pk": run},
        "get_playbook_yaml": {"playbook": pb},
        "list_pending_inputs": {},
        "list_dashboards": {},
        "get_dashboard": {"dashboard": fx.get("dashboard")},
        "find_widgets": {"query": "chart", "limit": 10},
        "list_agent_sessions": {"limit": 10},
        "render_jinja": {"template": "{{ 1 + 1 }}"},
        "find_pyfsr_method": {"task": "list alerts"},
        "playbook_yaml_reference": {"topic": "loops"},
        "find_recipe": {"query": "enrich ip"},
        "get_step_type": {"name": "set_variable"},
        "search_content_hub": {"search": "virustotal", "limit": 5},
        "investigate_alert": {"iri": fx.get("alert_iri")},
        "plan_use_case": {"use_case": "track lost laptops and raise an alert"},
    }


def run_one(c: FortiSOAR, counter: Counting, name: str, args: dict[str, Any]) -> dict[str, Any]:
    tool = name.split("(")[0]
    counter.calls.clear()
    t0 = time.perf_counter()
    result = dispatch(c, tool, {k: v for k, v in args.items() if v is not None})
    secs = time.perf_counter() - t0
    error = result.get("error") if isinstance(result, dict) else None
    size = len(json.dumps(result, default=str))
    return {
        "case": name,
        "seconds": round(secs, 2),
        "calls": sum(counter.calls.values()),
        "result_kb": round(size / 1024, 1),
        "error": (error.get("message") or str(error))[:120] if isinstance(error, dict) else None,
        "by_endpoint": dict(counter.calls.most_common(6)),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--env", required=True, help="pyfsr env file for the box")
    ap.add_argument("--only", help="comma-separated case names")
    ap.add_argument("--json", help="write the rows here")
    ap.add_argument("--repeat", type=int, default=1, help="runs per case; the fastest is kept (warm caches)")
    opts = ap.parse_args()

    c = FortiSOAR.from_env_file(opts.env)
    fx = fixtures(c)
    counter = Counting(c)
    all_cases = cases(fx)
    for name, spec in REGISTRY.items():  # surface read tools this script has no case for
        if not spec.mutating and not any(k.split("(")[0] == name for k in all_cases):
            print(f"  (no case: {name})", file=sys.stderr)
    wanted = set(opts.only.split(",")) if opts.only else None
    rows = []
    for name, args in all_cases.items():
        if wanted and name not in wanted and name.split("(")[0] not in wanted:
            continue
        best = None
        for _ in range(max(1, opts.repeat)):
            row = run_one(c, counter, name, args)
            best = row if best is None or row["seconds"] < best["seconds"] else best
        rows.append(best)
        flag = f"  ERROR {best['error']}" if best["error"] else ""
        print(f"{best['seconds']:7.2f}s {best['calls']:4d} calls {best['result_kb']:7.1f} KB  {name}{flag}", flush=True)
    rows.sort(key=lambda r: -r["seconds"])
    print("\nslowest:")
    for r in rows[:15]:
        print(f"  {r['seconds']:6.2f}s {r['calls']:3d} calls  {r['case']:32} {r['by_endpoint']}")
    if opts.json:
        with open(opts.json, "w") as fh:
            json.dump({"fixtures": fx, "rows": rows}, fh, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
