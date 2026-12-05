"""repair_playbook: turn a debug_playbook_run diagnosis into a corrected playbook.

Takes the debug_playbook_run result id (``follow_up``) and the playbook YAML. Each root
cause the diagnosis named either gets a mechanical fix (a doubled IRI: drop the
``/api/3/<module>/`` prefix in front of a value that is already an IRI) or is
reported as needing a hand edit. The repaired YAML is re-validated; pushing it
stays a separate, approval-carded step, followed by verify_write.
"""
from __future__ import annotations

import re

from .result import WorkflowResult, WorkflowRun, load_follow_up

_PREFIX_BEFORE_JINJA = re.compile(r"/api/3/[A-Za-z0-9_]+/(?=\{\{)")


def _fix_doubled_iri(yaml_text: str, template: str) -> tuple[str, str] | None:
    """``(new_yaml, new_template)`` with the prefix dropped, or None."""
    fixed = _PREFIX_BEFORE_JINJA.sub("", template, count=1)
    if fixed == template or template not in yaml_text:
        return None
    return yaml_text.replace(template, fixed), fixed


# CS-WF-6 quotes the template it could not parse: "Invalid Jinja syntax: '<template>' gives the error '...'".
_JINJA_SYNTAX = re.compile(r"Invalid Jinja syntax: '(?P<t>.*?)' gives the error '(?P<e>[^']*)")


def _fix_unclosed_jinja(yaml_text: str, template: str) -> tuple[str, str] | None:
    """Close a ``{{ ...`` the author left open (the parser hit the end of the template). None if it is not that."""
    if template.count("{{") <= template.count("}}") or template not in yaml_text:
        return None
    fixed = template.rstrip() + " }}" * (template.count("{{") - template.count("}}"))
    return yaml_text.replace(template, fixed), fixed


def _hand_edit(run: WorkflowRun, claim: str, evidence: list[str]) -> None:
    run.finding(f"Needs a hand edit (no mechanical fix): {claim} Edit that step in the YAML, then "
                "compile_playbook_yaml and publish_playbook.", evidence, "medium")


def repair_playbook(follow_up: str, yaml_text: str) -> WorkflowResult:
    prior, err = load_follow_up(follow_up, workflow="debug_playbook_run")
    if err is not None:
        run = WorkflowRun("repair_playbook")
        run.unknown(f"{err['code']}: {err['message']}")
        return run.result("blocked")
    if prior is None:
        # follow_up="" (or a missing id) used to reach prior.data and raise AttributeError.
        run = WorkflowRun("repair_playbook")
        run.unknown("follow_up is required: pass the id of a debug_playbook_run result "
                    "(debug_playbook_run(playbook_or_id=...) returns it as its id)")
        run.next("debug_playbook_run(playbook_or_id=<playbook name or run pk>)",
                 "diagnose the run first; repair works from its findings", 1)
        return run.result("blocked")
    run = WorkflowRun("repair_playbook", follow_up=prior)
    if not yaml_text:
        run.unknown("pass the playbook YAML to repair")
        return run.result("blocked")

    new_yaml = yaml_text
    # Structured fixes first: debug_playbook_run states the exact edit.
    applied = False
    for fx in (prior.data or {}).get("fixes") or []:
        if fx.get("kind") != "replace" or not fx.get("old") or fx["old"] not in new_yaml:
            continue
        new_yaml = new_yaml.replace(fx["old"], fx["new"])
        applied = True
        # Cite the diagnosis's own evidence (reloaded with the follow-up, not redone).
        cites = [e for e in fx.get("evidence") or [] if e in prior.evidence] or [
            run.evidence("step", f"{fx.get('step')}:fix", f"{fx['old']} -> {fx['new']}")]
        run.finding(f"{fx.get('label') or 'Applied the fix'} in step {fx.get('step')!r}: "
                    f"{fx['old']!r} -> {fx['new']!r} ({fx.get('why', '')})", cites, "high")
    connector = next((f for f in prior.findings if "not a playbook problem" in f.claim), None)
    if connector is not None and not applied:
        # A connector failure: the fix is the connector's configuration, not an edit to the playbook. Every
        # finding of that run (the failed step, the connector step) is about that connector, so none is a hand edit.
        run.unknown("no playbook edit fixes this, it is a connector failure: " + connector.claim.split(" and its failure")[0]
                    + ". Use the healthcheck_connector / update_connector_configuration / setup_connector steps")
    for f in ([] if (applied or connector is not None) else prior.findings):
        syntax = _JINJA_SYNTAX.search(f.claim)
        if syntax:
            out = _fix_unclosed_jinja(new_yaml, syntax["t"])
            if out and "end of template" in syntax["e"]:
                new_yaml, fixed = out
                run.finding(f"Closed the unfinished Jinja expression: {syntax['t']!r} -> {fixed!r} "
                            f"(the run failed with {syntax['e']!r})", f.evidence, "high")
                continue
            _hand_edit(run, f.claim, f.evidence)
            continue
        step_evs = [e for e in f.evidence if prior.evidence[e].kind == "step"
                    and "template " in prior.evidence[e].excerpt]
        if "doubled IRI" in f.claim and step_evs:
            template = prior.evidence[step_evs[0]].excerpt.split("template ", 1)[1].strip()
            out = _fix_doubled_iri(new_yaml, template)
            if out:
                new_yaml, fixed = out
                run.finding(f"Fixed the doubled IRI: {template!r} -> {fixed!r}",
                            f.evidence, "high")
                continue
        # Every finding the diagnosis made reaches the agent: one worded "The run failed at step ..." used to be
        # dropped, so repair answered "no change made" with nothing to act on (live, a broken Jinja filter value).
        _hand_edit(run, f.claim, f.evidence)

    if new_yaml == yaml_text:
        run.unknown("no change made")
        if run._findings:
            run.next("edit the step(s) named in the findings, then compile_playbook_yaml(yaml_text=...)",
                     "the fix is a hand edit", 3)
            run.next("publish_playbook(yaml_text=...)", "push the fix (approval-carded)", 3)
        return run.result("blocked" if not run._findings else "partial")

    from fsr_playbooks.mcp_server.tools_compile import validate_yaml
    v = validate_yaml(new_yaml)
    ok = bool(v.get("ok", not v.get("errors")))
    vev = run.evidence("playbook", "validate_yaml(repaired)", f"ok={ok} {str(v.get('errors') or '')[:300]}")
    if ok:
        run.finding("the repaired playbook validates", [vev], "high")
    else:
        run.unknown(f"the repaired playbook does not validate: {v.get('errors')}")
    run.data["yaml"] = new_yaml
    run.next("publish_playbook(yaml_text=<data.yaml>)", "push the fix (approval-carded)", 3)
    run.next("debug_playbook_run(...) or verify_write(...) after the next run",
             "confirm the run now succeeds and has its effect", 1)
    return run.result()
