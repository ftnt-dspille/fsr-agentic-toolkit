"""compile_playbook_yaml(goal=...): orient on the box, check the playbook YAML, hand back the push.

Chains survey_box (the modules' real fields and picklists, the caller's access,
configured connectors) -> verify_playbook on the playbook YAML (the pre-submit
gate) -> the next calls: push (approval-carded) then verify_write on a test
record. Authoring the YAML stays with the model (compose_playbook and the
compiler); this workflow decides whether the playbook is ready to deploy here.
"""
from __future__ import annotations

from .orient import orient
from .result import WorkflowResult, WorkflowRun


def build_playbook(goal: str, yaml_text: str = "", modules: list[str] | None = None
                   ) -> WorkflowResult:
    facts = orient(goal=goal, modules=modules or [], connectors=bool(goal))
    run = WorkflowRun("compile_playbook_yaml", follow_up=facts)
    run.data["survey_box_id"] = facts.id
    for u in facts.unknowns:
        run.unknown(f"survey_box: {u}")
    blocked_modules = [m for m, info in (facts.data.get("modules") or {}).items()
                       if (info.get("access") or {}).get("read") not in ("ok", None)]
    for m in blocked_modules:
        run.next(f"provision_module(module='{m}')",
                 f"the caller cannot use {m}; a playbook writing to it would fail", 3)

    if not yaml_text:
        # The facts to write it from: the modules' real fields and picklists, and the matching connectors.
        run.data.update({k: facts.data[k] for k in ("modules", "connectors") if k in facts.data})
        run.unknown("no playbook YAML yet: write it from data.modules and data.connectors, "
                    "then call compile_playbook_yaml(goal=...) again with it")
        run.next("playbook_yaml_reference()", "the YAML shape and step types to write the playbook from", 1)
        return run.result("partial" if facts.findings else "blocked")

    # Check against THIS box's catalog, warmed for this YAML (the connectors it names, their
    # configurations, the modules and picklists). The packaged catalog is another box's: it
    # called fortinet-fortianalyzer an unknown connector on a box that has it configured.
    from fsr_playbooks.mcp_server import _shared
    from fsr_playbooks.mcp_server.tools_verify import verify_playbook

    from ..verbs.tools import _catalog_for

    try:
        client = _shared._live_client()
    except Exception:  # noqa: BLE001 - no box reachable: the packaged catalog, said below
        client = None
    v = verify_playbook(yaml_text, db_path=_catalog_for(yaml_text, client))
    from .picklist_idiom import reversed_picklists

    fixes = list(v.get("required_fixes") or []) + [{"message": m} for m in reversed_picklists(yaml_text, client)]
    ready = bool(v.get("ready_to_push")) and not fixes
    vev = run.evidence("playbook", "verify_playbook(playbook YAML)",
                       f"ready_to_push={ready}; required_fixes={len(fixes)}; "
                       f"warnings={len(v.get('warnings') or [])}")
    if ready:
        run.finding("the playbook passes the pre-submit check", [vev], "high")
        run.next("publish_playbook(yaml_text=<this YAML>)",
                 "deploy it as a named collection (confirm with the user first)", 2)
        run.next("create_record(module=..., data=...) then get_playbook_run(playbook=..., wait=true)",
                 "create a test record and prove the playbook ran and changed it", 1)
    else:
        for fx in fixes[:10]:
            msg = fx.get("message") if isinstance(fx, dict) else str(fx)
            run.finding(f"must fix before pushing: {msg}", [vev], "high")
        run.next("playbook_yaml_reference(topic=<step type>)", "the accepted keys for the step to fix", 1)
        run.next("compile_playbook_yaml(goal=..., yaml_text=<fixed>)", "re-check the fixed playbook", 0)
    run.data["verify"] = {"ready_to_push": ready, "required_fixes": fixes[:10]}
    if blocked_modules or not ready:
        return run.result("partial")
    return run.result()
