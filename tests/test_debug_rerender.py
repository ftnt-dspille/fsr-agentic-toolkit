"""debug_playbook_run without the decompiler: the playbook's step arguments are re-rendered from its definition JSON
against the run's recorded context (run_env), on the box's renderer (render_jinja), never from a decompiled YAML.

Covered: a failed run gets its render diagnosis; a finished run with recorded outputs flags empty, null and
method-object renders as suspects; a run without recorded outputs renders nothing and names the log setting that is
off; the run env's request and auth_info never reach the renderer or the result; globalVars are injected; caps hold."""
from __future__ import annotations

import json
from types import SimpleNamespace

import jinja2
import pytest
from fsr_playbooks.mcp_server import _shared

from fsr_agentic_toolkit.workflows import debug as D
from fsr_agentic_toolkit.workflows import rerender as R

SECRET = "TOPSECRET-token-123"


def _res(status, result):
    return SimpleNamespace(status=status, result=result)


class _Box:
    """A fake client: run_env, get_definition, render_jinja (a real Jinja engine, strict on undefined names),
    get_execution (the run record), wf_tools (dynamic variables) and system_settings (the log config)."""

    def __init__(self, *, env=None, steps=None, definition=None, status="failed", name="Extract Indicators",
                 globals_=None, debug=False, failed=False, allow=False, globals_readable=True):
        self._env = SimpleNamespace(name=name, env=env or {}, status=status, steps=steps or {})
        self._definition = {"name": name, "steps": definition or []}
        self.renders = []
        self._globals = globals_ or {}
        self._globals_readable = globals_readable
        self._cfg = SimpleNamespace(debug=debug, failed_workflow=failed, allow_pb_to_override=allow)
        self.playbooks = self
        self.system_settings = self
        self.wf_tools = self

    # playbooks
    def run_env(self, pk):
        return self._env

    def get_definition(self, name, *, relationships=True):
        return dict(self._definition)

    def render_raw(self, template, values=None):
        """The box's jinja-editor envelope: {"result": <typed value>} or {"error": ...} (wf_tools.render_raw)."""
        self.renders.append((template, json.loads(json.dumps(values or {}, default=str))))
        try:
            value = jinja2.Environment(undefined=jinja2.StrictUndefined).from_string(template).render(
                **(values or {}))
        except jinja2.TemplateError as exc:
            return {"error": str(exc)}
        # the box returns a null result as JSON null (live: `count | default(0)` on a null count)
        return {"result": None if value == "None" else value}

    def get_execution(self, pk, *, step_detail=False):
        return {"status": self._env.status, "name": self._env.name, "steps": [
            {"name": n, "status": s.status, "result": s.result} for n, s in self._env.steps.items()]}

    def run_failure(self, pk):
        return None

    # wf_tools
    def dynamic_variables(self):
        if not self._globals_readable:
            raise RuntimeError("no dynamic-variable route")
        return [SimpleNamespace(name=k, value=v, default_value=None) for k, v in self._globals.items()]

    # system_settings
    def get_playbook_log_config(self):
        return self._cfg

    def set_playbook_log_config(self, **kwargs):  # pragma: no cover - not exercised here
        raise AssertionError("debug_run must not change the log settings")


def _use(monkeypatch, box):
    monkeypatch.setattr(_shared, "_live_client", lambda: box)


FAILED_STEPS = {
    "Lookup": _res("finished", {"items": {"a": 1}, "count": None}),
    "Update Alert State": _res("failed", {"Error message": "HTTP 404 on /api/3/alerts/1"}),
}
FAILED_DEF = [
    {"name": "Lookup", "arguments": {"q": "{{ vars.steps.Lookup.count }}"}},
    {"name": "Update Alert State", "arguments": {
        "collection": "{{ vars.record_iri }}",
        "bad": "{{ vars.steps.Lookup.keys }}",
        "typo": "{{ vars.steps.Lokup.items }}",
    }},
]
FAILED_ENV = {"record_iri": "/api/3/alerts/1", "input": {"id": 1},
              "request": {"headers": {"authorization": f"Bearer {SECRET}"}},
              "auth_info": {"token": SECRET}}


# -- render_run: the render itself ------------------------------------------------------------------------------
def test_failed_run_is_rerendered_into_diagnoses():
    box = _Box(env=FAILED_ENV, steps=FAILED_STEPS, definition=FAILED_DEF)
    out = R.render_run(box, "28736")
    assert out["ok"] and out["outputs_kept"]
    by = {(d["step"], d["arg_path"]): d["code"] for d in out["step_diagnostics"]}
    assert by[("Lookup", "q")] == "empty_render"  # a null renders as "None"
    assert by[("Update_Alert_State", "bad")] == "method_object"  # dict.items, not its values
    assert by[("Update_Alert_State", "typo")] == "step_missing"  # misspelled step key
    assert by[("Update_Alert_State", "collection")] == "ok"  # the trigger IRI renders as recorded
    assert out["summary"]["render_failures"] == 3


def test_a_render_error_is_reported_as_render_error():
    box = _Box(env=FAILED_ENV, steps=FAILED_STEPS, definition=[
        {"name": "Update Alert State", "arguments": {"x": "{{ vars.steps.Lookup.nope.deeper }}"}}])
    out = R.render_run(box, "1")
    (d,) = out["step_diagnostics"]
    assert d["code"] == "render_error" and "nope" in d["message"]


def test_a_null_result_is_an_empty_render_even_though_it_is_not_text():
    steps = {"Lookup": _res("finished", {"count": None})}
    box = _Box(env={}, steps=steps, definition=[{"name": "Lookup", "arguments": {
        "n": "{{ vars.steps.Lookup.count | default(0) }}"}}])
    (d,) = R.render_run(box, "1")["step_diagnostics"]
    assert d["code"] == "empty_render" and d["rendered"] == "None"


def test_steps_that_did_not_run_are_not_checked():
    box = _Box(env=FAILED_ENV, steps=FAILED_STEPS, definition=[
        {"name": "Never Ran", "arguments": {"x": "{{ vars.steps.Lookup.count }}"}}])
    out = R.render_run(box, "1")
    assert out["step_diagnostics"] == [] and box.renders == []


# -- render_run: no outputs means no render ---------------------------------------------------------------------
def test_a_run_without_recorded_outputs_renders_nothing():
    steps = {"Lookup": _res("finished", {}), "Update Alert State": _res("finished", {})}
    box = _Box(env={}, steps=steps, definition=FAILED_DEF, status="finished")
    out = R.render_run(box, "28801")
    assert out["outputs_kept"] is False and out["step_diagnostics"] == [] and box.renders == []
    assert "no step output" in out["summary"]["reason"]


def test_run_env_failure_is_reported_not_raised():
    class Broken(_Box):
        def run_env(self, pk):
            raise RuntimeError("HTTP 500")
    out = R.render_run(Broken(definition=FAILED_DEF), "9")
    assert out["ok"] is False and out["code"] == "run_env_unavailable" and "HTTP 500" in out["message"]


# -- secrets and globals ----------------------------------------------------------------------------------------
def test_request_and_auth_info_never_reach_the_renderer_or_the_result():
    steps = {"Lookup": _res("finished", {"items": {"a": 1}})}
    definition = [{"name": "Lookup", "arguments": {
        "q": "{{ vars.steps.Lookup.items }}",
        "h": "{{ vars.request.headers.authorization }}",  # withheld, never rendered
    }}, {"name": "Lookup", "arguments": {"k": "{{ vars.auth_info.token }}"}}]
    box = _Box(env=FAILED_ENV, steps=steps, definition=definition)
    out = R.render_run(box, "1")
    sent = json.dumps(box.renders)
    assert SECRET not in sent and "authorization" not in sent and "auth_info" not in sent
    assert SECRET not in json.dumps(out, default=str)
    assert out["summary"]["skipped"]["withheld_secret_context"] == 2
    assert "request" not in R.strip_env(FAILED_ENV) and "auth_info" not in R.strip_env(FAILED_ENV)


def test_global_vars_are_injected_so_a_global_does_not_read_as_an_error():
    steps = {"Lookup": _res("finished", {"ok": True})}
    definition = [{"name": "Lookup", "arguments": {"ttl": "{{ globalVars.Default_Indicator_TTL_Days }}"}}]
    box = _Box(env={}, steps=steps, definition=definition, globals_={"Default_Indicator_TTL_Days": "30"})
    out = R.render_run(box, "1")
    (d,) = out["step_diagnostics"]
    assert d["code"] == "ok" and d["rendered"] == "30"
    assert box.renders[0][1]["globalVars"] == {"Default_Indicator_TTL_Days": "30"}


def test_unreadable_globals_skip_the_template_instead_of_failing_it():
    steps = {"Lookup": _res("finished", {"ok": True})}
    definition = [{"name": "Lookup", "arguments": {"ttl": "{{ globalVars.X }}"}}]
    box = _Box(env={}, steps=steps, definition=definition, globals_readable=False)
    out = R.render_run(box, "1")
    assert out["step_diagnostics"] == [] and out["summary"]["skipped"]["globals_unreadable"] == 1
    assert box.renders == []


# -- bounded cost ------------------------------------------------------------------------------------------------
def test_one_render_per_distinct_template_and_the_cap_holds(monkeypatch):
    steps = {"Lookup": _res("finished", {"ok": True})}
    definition = [{"name": "Lookup", "arguments": {
        "a": "{{ vars.steps.Lookup.ok }}", "b": "{{ vars.steps.Lookup.ok }}"}}]
    box = _Box(env={}, steps=steps, definition=definition)
    R.render_run(box, "1")
    assert len(box.renders) == 1  # identical templates share one render

    monkeypatch.setattr(R, "MAX_TEMPLATES", 1)
    box2 = _Box(env={}, steps=steps, definition=definition + [
        {"name": "Lookup", "arguments": {"c": "{{ vars.steps.Lookup.ok }} x"}}])
    out = R.render_run(box2, "1")
    assert out["summary"]["skipped"]["over_cap"] == 2 and out["summary"]["total_templates"] == 1


def test_a_huge_context_is_skipped_not_sent(monkeypatch):
    monkeypatch.setattr(R, "MAX_CONTEXT_BYTES", 50)
    steps = {"Lookup": _res("finished", {"blob": "x" * 500})}
    box = _Box(env={}, steps=steps, definition=[{"name": "Lookup", "arguments": {
        "q": "{{ vars.steps.Lookup.blob }}"}}])
    out = R.render_run(box, "1")
    assert out["summary"]["skipped"]["context_too_large"] == 1 and box.renders == []


# -- debug_playbook_run: the three paths -----------------------------------------------------------------------
def _debug_no_definition(monkeypatch):
    monkeypatch.setattr(D, "_diagnose", lambda target, yaml_text=None: {
        "ok": False, "code": "no_definition", "message": "decompile unavailable"})


def test_debug_on_a_failed_run_gives_a_render_diagnosis_not_no_definition(monkeypatch):
    box = _Box(env=FAILED_ENV, steps=FAILED_STEPS, definition=FAILED_DEF)
    _use(monkeypatch, box)
    _debug_no_definition(monkeypatch)
    r = D.debug_run("28736")
    claims = " ".join(f.claim for f in r.findings)
    assert "no_definition" not in claims and "no_definition" not in " ".join(r.unknowns)
    assert "(method_object)" in claims and "renders empty against the run's vars: suspect" in claims
    assert r.data["render"]["render_failures"] == 3
    assert SECRET not in json.dumps(r.to_dict() if hasattr(r, "to_dict") else str(r.findings), default=str)


def test_debug_on_a_finished_run_with_outputs_flags_bad_renders_as_suspects(monkeypatch):
    steps = {"Lookup": _res("finished", {"items": {"a": 1}, "count": None}),
             "Use": _res("finished", {"ok": True})}
    definition = [{"name": "Lookup", "arguments": {"q": "{{ vars.steps.Lookup.items }}"}},
                  {"name": "Use", "arguments": {"v": "{{ vars.steps.Lookup.keys }}",
                                                "n": "{{ vars.steps.Lookup.count }}"}}]
    box = _Box(env={}, steps=steps, definition=definition, status="finished")
    _use(monkeypatch, box)
    _debug_no_definition(monkeypatch)
    r = D.debug_run("28810")
    claims = " ".join(f.claim for f in r.findings)
    assert "(method_object): suspect" in claims and "renders empty against the run's vars: suspect" in claims
    assert "likely root cause" not in claims


def test_debug_on_a_run_without_outputs_names_the_setting_that_is_off(monkeypatch):
    steps = {"Lookup": _res("finished", {}), "Use": _res("finished", {})}
    box = _Box(env={}, steps=steps, definition=FAILED_DEF, status="finished", debug=False, failed=False)
    _use(monkeypatch, box)
    _debug_no_definition(monkeypatch)
    r = D.debug_run("28801")
    assert box.renders == []
    assert any(n.action == "set_playbook_log_config(debug=True)" for n in r.next)
    assert any("kept no step outputs" in f.claim for f in r.findings)
    assert "no_definition" not in " ".join(r.unknowns)


def test_debug_on_a_run_without_outputs_and_logging_on_gives_no_fix(monkeypatch):
    steps = {"Lookup": _res("finished", {})}
    box = _Box(env={}, steps=steps, definition=FAILED_DEF, status="finished", debug=True)
    _use(monkeypatch, box)
    _debug_no_definition(monkeypatch)
    r = D.debug_run("28802")
    assert not any(n.action.startswith("set_playbook_log_config") for n in r.next)
    assert not any("kept no step outputs" in f.claim for f in r.findings)


# -- the log-setting verdict (only a setting that is OFF is named) ----------------------------------------------
@pytest.mark.parametrize("cfg, kind, pb_debug, code, fix", [
    (None, "finished", None, "unreadable", "set_playbook_log_config(debug=True)"),
    (SimpleNamespace(debug=True, failed_workflow=False, allow_pb_to_override=False), "finished", None, "logs_on", None),
    (SimpleNamespace(debug=False, failed_workflow=True, allow_pb_to_override=False), "failed", None, "logs_on", None),
    (SimpleNamespace(debug=False, failed_workflow=True, allow_pb_to_override=False), "finished", None,
     "debug_off", "set_playbook_log_config(debug=True)"),
    (SimpleNamespace(debug=False, failed_workflow=False, allow_pb_to_override=False), "failed", None,
     "failed_run_logs_off", "set_playbook_log_config(failed_runs=True)"),
    (SimpleNamespace(debug=False, failed_workflow=False, allow_pb_to_override=False), "finished", True,
     "playbook_override_off", "set_playbook_log_config(allow_playbook_override=True)"),
])
def test_outputs_gap_names_only_a_setting_that_is_off(cfg, kind, pb_debug, code, fix):
    from fsr_agentic_toolkit.workflows import log_config as L

    got, claim, got_fix = L.outputs_gap(cfg, kind, pb_debug)
    assert (got, got_fix) == (code, fix)
    assert claim


# -- get_playbook_run carries the same hint when every output is empty -----------------------------------------
def test_get_playbook_run_hints_debug_logging_when_outputs_are_empty(monkeypatch):
    from fsr_agentic_toolkit.verbs.tools import _run_detail

    box = _Box(env={}, steps={"A": _res("finished", {}), "B": _res("finished", {})}, status="finished", debug=False)
    out = _run_detail(box, "28801")
    assert out["log_config"]["fix"] == "set_playbook_log_config(debug=True)"
    assert out["log_config"]["settings"]["debug"] is False


def test_get_playbook_run_stays_quiet_when_outputs_exist(monkeypatch):
    from fsr_agentic_toolkit.verbs.tools import _run_detail

    box = _Box(env={}, steps={"A": _res("finished", {"v": 1})}, status="finished", debug=False)
    assert "log_config" not in _run_detail(box, "28802")


def test_an_empty_render_earlier_does_not_take_the_root_cause_from_a_real_defect(monkeypatch):
    steps = {"Lookup": _res("finished", {"items": {"a": 1}, "count": None}),
             "Update Alert State": _res("failed", {"Error message": "HTTP 404"})}
    definition = [
        {"name": "Lookup", "arguments": {"q": "{{ vars.steps.Lookup.count }}"}},  # empty, often legitimate
        {"name": "Update Alert State", "arguments": {"bad": "{{ vars.steps.Lookup.keys }}"}},  # a real defect
    ]
    box = _Box(env={}, steps=steps, definition=definition)
    _use(monkeypatch, box)
    _debug_no_definition(monkeypatch)
    r = D.debug_run("28999")
    roots = [f.claim for f in r.findings if "likely root cause" in f.claim]
    assert len(roots) == 1 and "'Lookup'" not in roots[0] and "(method_object)" in roots[0]
    assert any("renders empty against the run's vars: suspect" in f.claim for f in r.findings)


def test_uncalled_timestamp_renders_as_the_runtime_int():
    # Live 8.0.1: the playbook runtime stores arrow ...timestamp as an int (old arrow property);
    # the jinja-editor endpoint (arrow 1.x) would render it as a bound method.
    from fsr_agentic_toolkit.workflows.rerender import runtime_equivalent
    t = "{{arrow.utcnow().shift(days=+(globalVars.Default_Indicator_TTL_Days | int)).timestamp}}"
    assert runtime_equivalent(t).endswith(".int_timestamp}}")
    assert runtime_equivalent("{{ x.timestamp() }}") == "{{ x.timestamp() }}"
    assert runtime_equivalent("{{ vars.timestamp_field }}") == "{{ vars.timestamp_field }}"


def test_picklist_readability_reads_one_name_not_the_catalog():
    from fsr_agentic_toolkit.verbs.tools import _picklists_readable

    class Cat:
        def __init__(self):
            self.calls = []

        def first_name(self):
            self.calls.append("first_name")
            return "AlertStatus"

        def list(self):
            self.calls.append("list")

    class C:
        schema = None
        picklists = Cat()

    c = C()
    assert _picklists_readable(c, "alerts") is True
    assert c.picklists.calls == ["first_name"]
