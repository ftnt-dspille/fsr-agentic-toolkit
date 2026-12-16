"""The eval harness scores agent runs: parsing both agents' streams, matching calls, and every check type."""
import json
import sys
from pathlib import Path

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
