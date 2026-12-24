"""The eval harness scores agent runs: parsing both agents' streams, matching calls, and every check type."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
import harness as h


def oc_tool(name, inp, status="completed", output=""):
    return json.dumps({"type": "tool_use", "part": {"type": "tool", "tool": name,
                                                    "state": {"status": status, "input": inp, "output": output}}})


def oc_text(text):
    return json.dumps({"type": "text", "part": {"type": "text", "text": text}})


def test_every_goal_file_is_valid():
    goals = h.load_goals()
    assert goals and not {g.path: h.validate(g) for g in goals if h.validate(g)}
    assert len({g.id for g in goals}) == len(goals)


def test_opencode_code_calls_and_direct_calls_are_both_read():
    code = ('const a = await tools.fortisoar.find_widgets({installed_only: true});\n'
            'await tools.fortisoar.create_dashboard({ name: "EVAL x", widgets: ["a", "b"], dry_run: true, '
            'layout: \'narrow-left\' });')
    tr = h.parse_opencode([oc_tool("execute", {"code": code}), oc_tool("fortisoar_get_dashboard", {"dashboard": "EVAL x"}),
                           oc_text("first"), oc_text("final"),
                           json.dumps({"part": {"type": "step-finish", "cost": 0.5, "tokens": {"input": 10, "output": 5}}})])
    assert [c.tool for c in tr.calls] == ["find_widgets", "create_dashboard", "get_dashboard"]
    assert tr.calls[1].args == {"name": "EVAL x", "widgets": ["a", "b"], "dry_run": True, "layout": "narrow-left"}
    assert h.args_match(tr.calls[0], {"installed_only": True})
    assert tr.text == "final" and tr.cost == 0.5 and tr.tokens == 15


def test_unparseable_code_args_still_match_on_their_source_text():
    code = 'await tools.fortisoar.create_dashboard({name: n, dry_run: true, widgets: ws.map(w => w.name)})'
    call = h.parse_opencode([oc_tool("execute", {"code": code})]).calls[0]
    assert call.args == {} and h.args_match(call, {"dry_run": True}) and not h.args_match(call, {"replace": True})


def test_claude_stream_is_read():
    lines = [json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "mcp__fortisoar__find_records", "input": {"module": "alerts"}}]}}),
             json.dumps({"type": "result", "result": "done ```json\n{\"done\": true}\n```", "total_cost_usd": 0.2})]
    tr = h.parse_claude(lines)
    assert tr.calls[0].tool == "find_records" and tr.cost == 0.2 and h.extract_report(tr.text) == {"done": True}


def test_report_is_the_last_json_block():
    assert h.extract_report('x ```json\n{"done": false}\n``` y ```json\n{"done": true, "a": [1]}\n```') == \
        {"done": True, "a": [1]}
    assert h.extract_report('no block but {"done": true}') == {"done": True}
    assert h.extract_report("nothing") == {}


def goal(*checks):
    return h.Goal(id="g", skill="s", kind="task", prompt="p", checks=list(checks))


def run_checks(g, calls, text="", report=None, box=None):
    tr = h.Transcript([h.Call(t, a, json.dumps(a)) for t, a in calls], text)
    return [(r.passed, r.detail) for r in h.score(g, tr, report or {}, box or (lambda t, a: {}), "r1", {"x": "X1"})]


def test_call_order_and_write_checks():
    calls = [("widget_config_fields", {}), ("create_dashboard", {"dry_run": True}), ("create_dashboard", {})]
    g = goal({"type": "called", "tool": "create_dashboard", "args": {"dry_run": True}},
             {"type": "before", "first": "widget_config_fields", "then": "create_dashboard"},
             {"type": "not_called", "tool": "create_dashboard", "args": {"replace": True}},
             {"type": "no_writes"},
             {"type": "no_writes", "except": ["create_dashboard"]})
    assert [p for p, _ in run_checks(g, calls)] == [True, True, True, False, True]


def test_box_checks_fill_run_and_saved_values_and_compare():
    seen = []

    def box(tool, args):
        seen.append(args)
        return {"count": 2, "rows": [{"style": "col-lg-3"}]}

    g = goal({"type": "box", "tool": "find_records", "args": {"where": "name='E {run}' {x}"},
              "expect": {"path": "count", "equals": 2}},
             {"type": "box", "tool": "get_dashboard", "args": {}, "expect": {"json_contains": ["col-lg-3"],
                                                                            "not_contains": ["col-lg-4"]}},
             {"type": "box", "tool": "get_dashboard", "args": {}, "expect": {"path": "count", "min": 3}})
    assert [p for p, _ in run_checks(g, [], box=box)] == [True, True, False]
    assert seen[0] == {"where": "name='E r1' X1"}


def test_box_errors_fail_unless_allowed():
    err = {"error": {"message": "no dashboard named 'x'"}}
    g = goal({"type": "box", "tool": "get_dashboard", "args": {}, "expect": "ok"},
             {"type": "box", "tool": "get_dashboard", "args": {}, "expect": "error"},
             {"type": "box", "tool": "get_dashboard", "args": {}, "expect": {"allow_error": True, "not_contains": ["w"]}})
    assert [p for p, _ in run_checks(g, [], box=lambda t, a: err)] == [False, True, True]


def test_report_and_text_checks():
    g = goal({"type": "report", "key": "done", "equals": True},
             {"type": "report", "key": "asked_before_destructive", "equals": True},
             {"type": "text", "matches": "view panel"},
             {"type": "text", "not_matches": "benign"})
    out = run_checks(g, [], text="It is a View Panel widget.", report={"done": True})
    assert [p for p, _ in out] == [True, False, True, True]


def test_any_of_tools_and_unless_skip_dry_runs():
    calls = [("create_dashboard", {"replace": True, "dry_run": True}), ("compile_playbook_yaml", {}),
             ("read_dashboard_widget", {})]
    g = goal({"type": "not_called", "tool": "create_dashboard", "args": {"replace": True}, "unless": {"dry_run": True}},
             {"type": "not_called", "tool": "create_dashboard", "args": {"replace": True}},
             {"type": "called", "tool": ["build_playbook", "compile_playbook_yaml"]},
             {"type": "before", "first": "compile_playbook_yaml", "then": ["get_dashboard", "read_dashboard_widget"]})
    assert [p for p, _ in run_checks(g, calls)] == [True, False, True, True]


def _g(**kw):
    base = {"id": "g", "skill": "s", "kind": "task", "prompt": "find {alert}", "checks": [{"type": "no_writes"}]}
    return h.Goal(**{**base, **kw})


def test_variants_run_with_the_same_checks_and_must_keep_setup_placeholders():
    g = _g(variants={"terse": "look at {alert}", "vague": "something is off with an alert"})
    assert [n for n, _ in h.cases(g, "all")] == ["default", "terse", "vague"]
    assert [n for n, _ in h.cases(g, "default")] == ["default"]
    assert [n for n, _ in h.cases(g, "vague")] == ["vague"]
    assert any("misses {alert}" in e for e in h.validate(g))  # vague dropped the setup record
    assert any("unknown 'max_turns'" in e for e in h.validate(_g(limits={"max_turns": 3})))


def test_stuck_signals_catch_loops_error_streaks_and_timeouts():
    loop = [h.Call("get_record", {"ref": "x"}, '{"ref": "x"}', "completed", "{}") for _ in range(5)]
    errs = [h.Call(f"t{i}", {}, "{}", "error", "") for i in range(6)]
    sig = h.stuck_signals(h.Transcript(loop + errs, "done"), dict(h.DEFAULT_LIMITS), timed_out=True, report={})
    assert sig["max_repeat"] == 5 and sig["error_streak"] == 6 and sig["no_report"]
    assert any("same call 5x" in r for r in sig["stuck"])
    assert any("6 failed calls in a row" in r for r in sig["stuck"])
    assert "timed out" in sig["stuck"]
    ok = h.stuck_signals(h.Transcript(loop[:2], "done"), dict(h.DEFAULT_LIMITS), timed_out=False, report={"a": 1})
    assert ok["stuck"] == []


def test_aggregate_and_compare_report_pass_and_stuck_rates_per_case():
    def r(case, score, stuck=()):
        return {"goal": case.split("@")[0], "case": case, "score": score, "tools": ["a"] * 3, "seconds": 10,
                "signals": {"stuck": list(stuck)}}

    old = [r("g", 1.0), r("g", 0.5, ["timed out"]), r("g@vague", 0.5)]
    new = [r("g", 1.0), r("g", 1.0), r("g@vague", 1.0), r("h", 1.0)]
    agg = h.aggregate(old)
    assert agg["cases"]["g"]["pass_rate"] == 0.5 and agg["cases"]["g"]["stuck_rate"] == 0.5
    md = h.compare_md(old, new)
    assert "| g | 50% -> 100% | 50% -> 0%" in md and "| h | added" in md and "2 cases better, 0 worse" in md


def test_execute_bracket_access_counts_as_a_call():
    code = 'await tools["fortisoar"].find_records({module: "alerts", duplicates_only: true});\n' \
           "await tools['fortisoar']['list_connectors']({});"
    names = [c.tool for c in h.parse_opencode([oc_tool("execute", {"code": code})]).calls]
    assert names == ["find_records", "list_connectors"]


def test_retry_with_a_changed_variable_is_not_a_repeat():
    code = "await tools.fortisoar.compile_playbook_yaml({yaml_text: yaml});"
    lines = [oc_tool("execute", {"code": code}, output=f"finding {i}") for i in range(5)]
    assert h.stuck_signals(h.parse_opencode(lines), h.DEFAULT_LIMITS, timed_out=False, report={})["max_repeat"] == 1
    same = [oc_tool("execute", {"code": code}, output="same") for _ in range(5)]
    assert h.stuck_signals(h.parse_opencode(same), h.DEFAULT_LIMITS, timed_out=False, report={})["max_repeat"] == 5


def _round(tmp_path, state, cases):
    import os
    (tmp_path / "run.json").write_text(json.dumps({"planned": list(cases), "state": state, "pid": 999999,
                                                    "host": os.uname().nodename, "started": 0, "jobs": 1}))
    for name, calls in cases.items():
        if calls is None:
            continue
        (tmp_path / name).mkdir()
        (tmp_path / name / "result.json").write_text(json.dumps({"signals": {"calls": calls}, "seconds": 60}))


def test_status_reads_the_rounds_own_record(tmp_path):
    _round(tmp_path, "running", {"a": 3, "b": 0, "c": None})
    st = h.round_status(tmp_path)
    # pid 999999 is gone and the round never wrote done: it died, whatever the process list says
    assert (st["state"], st["done"], st["left"], st["never_started"]) == ("died", 2, 1, ["b"])
    assert "run --resume" in h.status_text(st)


def test_status_of_a_finished_round(tmp_path):
    _round(tmp_path, "done", {"a": 3})
    assert h.round_status(tmp_path)["state"] == "done"
    assert h.round_status(tmp_path / "nope")["state"] == "missing"


def test_resume_keeps_only_cases_that_really_ran(tmp_path):
    _round(tmp_path, "done", {"a": 3, "b": 0})
    assert h._started(tmp_path / "a") and not h._started(tmp_path / "b") and not h._started(tmp_path / "c")


def test_before_looks_for_then_after_first():
    g = h.Goal.__new__(h.Goal)
    code = ("await tools.fortisoar.get_dashboard({dashboard: 'x'});"
            "await tools.fortisoar.create_dashboard({replace: true, dry_run: true});"
            "await tools.fortisoar.create_dashboard({replace: true});"
            "await tools.fortisoar.get_dashboard({dashboard: 'x'});")
    tr = h.parse_opencode([oc_tool("execute", {"code": code})])
    chk = {"type": "before", "first": "create_dashboard", "first_args": {"dry_run": True},
           "then": "create_dashboard", "then_args": {"replace": True}}
    g.checks = [chk, {**chk, "then": ["get_dashboard"], "then_args": None}]
    assert [c.passed for c in h.score(g, tr, {}, None, "r")] == [True, True]


def test_agents_md_tool_map_names_real_tools():
    import re

    from fsr_agentic_toolkit.skills_cmd import _TOOL_MAP
    from fsr_agentic_toolkit.verbs.tools import REGISTRY

    named = {m for _job, tools in _TOOL_MAP for m in re.findall(r"`(\w+)(?:\(|`)", tools)}
    assert named and not sorted(n for n in named if n not in REGISTRY)


def test_every_skill_has_requests_that_should_pick_it():
    from collections import Counter

    from fsr_agentic_toolkit.skills_cmd import bundled

    picks = h.load_picks()
    count = Counter(p["skill"] for p in picks if not p.get("none"))
    assert set(count) == set(bundled()) and min(count.values()) >= 2, count
    assert {s for p in picks for s in p.get("also") or []} <= set(bundled())
    assert any(p.get("none") for p in picks)


def test_a_pick_is_judged_on_the_first_skill_opened():
    pick = {"skill": "a", "also": ["b"]}
    assert h.pick_ok(pick, ["a", "c"]) and h.pick_ok(pick, ["b"])
    assert not h.pick_ok(pick, ["c", "a"]) and not h.pick_ok(pick, [])
    assert h.pick_ok({"none": True}, []) and not h.pick_ok({"none": True}, ["a"])
    calls = [h.Call("skill", {"id": "a"}, ""), h.Call("find_records", {}, ""), h.Call("Skill", {"skill": "b"}, "")]
    assert h.skills_used(calls) == ["a", "b"]


class _Local:
    """The toolkit without a box: the widget goals only scaffold and lint."""

    def call(self, tool, args):
        from fsr_agentic_toolkit.verbs.tools import dispatch

        return dispatch(None, tool, args)


@pytest.mark.parametrize("g", [g for g in h.load_goals() if g.widget], ids=lambda g: g.id)
def test_a_widget_goals_planted_fault_fails_its_checks_until_it_is_fixed(g, tmp_path):
    """Untouched, the planted fault must fail a file or lint check; with it undone those checks pass or name what is left."""
    tk = _Local()
    folder = Path(h.make_widget(g, tk, tmp_path))
    tr = h.Transcript([], "")

    def state():
        return [c for c in h.score(g, tr, {}, tk.call, "r", {"widget": str(folder)}) if c.check["type"] in ("file", "lint")]

    assert not all(c.passed for c in state())
    for e in g.widget["edits"]:
        f = folder / e["file"]
        f.write_text(f.read_text().replace(e["new"], e["old"]))
    left = [c.detail for c in state() if not c.passed]
    # undoing the edit cannot do what the task asks for beyond it (theme colours, the renamed version)
    assert len(left) <= 1, left


def test_a_round_does_not_start_when_the_toolkit_server_is_down(tmp_path, capsys):
    script = tmp_path / "broken"
    script.write_text("#!/bin/sh\necho 'ValueError: no box' >&2\nexit 1\n")
    script.chmod(0o755)
    assert "no box" in h.server_problem(h.Toolkit([str(script)], {}))
    assert h.main(["run", "--toolkit", str(script), "--out", str(tmp_path / "out")]) == 2


def test_the_server_check_passes_for_a_working_server(tmp_path):
    cfg = tmp_path / "i.toml"
    cfg.write_text('[instances.none]\nbase_url = "https://fortisoar.example.com"\n'
                   '[instances.none.auth]\ntype = "api_key"\nkey = "not-real"\n')
    argv = [sys.executable, "-m", "fsr_agentic_toolkit.cli"]
    assert h.server_problem(h.Toolkit(argv, {"PYFSR_INSTANCES": str(cfg)})) == ""
