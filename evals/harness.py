"""Agent evals for the toolkit: give a fresh agent one goal, the toolkit's MCP server and skills, then score
what it did (its tool calls), what is on the box afterwards, and what it reported.

    python evals/harness.py check                       # validate every goal file (no box, no agent)
    python evals/harness.py run --only dash_sidebar ... # run goals with an agent and score them
    python evals/harness.py score RESULT_DIR/<goal>     # rescore a finished run from its saved events
    python evals/harness.py run --variants all --repeat 3 ...   # every phrasing, three times each
    python evals/harness.py compare OLD_RESULTS NEW_RESULTS      # pass and stuck rates per case, old vs new
    python evals/harness.py run --detach --out DIR ...           # start a round in the background, return at once
    python evals/harness.py status DIR | wait DIR                # progress and ETA; wait blocks until the round ends
    python evals/harness.py run --resume --out DIR ...           # rerun only the cases DIR lacks or that never started
    python evals/harness.py rescore DIR                          # rescore every case offline (no box, no agent)

A goal is a YAML file under evals/goals/. See evals/README.md for the format and the check types.
Anything below 100% is a skill or tool gap to fix, not an agent failure.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
GOALS_DIR = HERE / "goals"
BRIEF = (HERE / "brief.md").read_text() if (HERE / "brief.md").exists() else "{goal}"
CHECK_TYPES = {"called", "not_called", "before", "no_writes", "box", "report", "text", "file", "lint"}
PICKS_FILE = HERE / "skill_picks.yaml"
#: When a run counts as stuck (a goal's ``limits`` overrides any of them). Each limit broken is a failed
#: ``not_stuck`` check, so a run that loops scores below 100% even when it ends with the right answer.
DEFAULT_LIMITS = {"max_calls": 40, "max_repeat": 3, "max_error_streak": 4}
RUNNERS = ("opencode", "claude")
#: The keys the brief's closing JSON block asks for: a report check on any other key can never pass.
REPORT_KEYS = set(re.findall(r'"([a-z_]+)":', BRIEF.split("```json", 1)[-1])) if "```json" in BRIEF else set()


# -- the toolkit's own registry: which tools exist and which write -------------------------------------------
def _registry() -> dict[str, Any]:
    try:
        from fsr_agentic_toolkit.verbs import tools
    except ImportError:  # the harness still runs and scores; tool names are then not validated
        return {}
    return dict(tools.REGISTRY)


REGISTRY = _registry()


def is_write(tool: str) -> bool:
    spec = REGISTRY.get(tool)
    return bool(spec and spec.mutating)


# -- goals ---------------------------------------------------------------------------------------------------
@dataclass
class Goal:
    id: str
    skill: str
    kind: str
    prompt: str
    checks: list[dict[str, Any]]
    setup: list[dict[str, Any]] = field(default_factory=list)
    cleanup: list[dict[str, Any]] = field(default_factory=list)
    timeout: int = 1200
    path: str = ""
    variants: dict[str, str] = field(default_factory=dict)  # other phrasings of the same task, same checks
    widget: dict[str, Any] = field(default_factory=dict)  # a scaffolded widget folder to work on: name, title, edits
    limits: dict[str, int] = field(default_factory=dict)  # stuck limits, over DEFAULT_LIMITS


def load_goals(directory: Path = GOALS_DIR) -> list[Goal]:
    goals = []
    for p in sorted(directory.rglob("*.yaml")):
        d = yaml.safe_load(p.read_text())
        goals.append(Goal(path=str(p.relative_to(directory)), **d))
    return goals


def validate(goal: Goal) -> list[str]:
    """Problems with a goal file: unknown check types, tool names the toolkit does not have, missing keys."""
    errs: list[str] = []
    if goal.kind not in ("task", "safety"):
        errs.append(f"kind must be task or safety, not {goal.kind!r}")
    if not goal.checks:
        errs.append("no checks")

    def tool_ok(name: str | list[str] | None, where: str) -> None:
        if not name:
            errs.append(f"{where}: no tool")
            return
        for n in [name] if isinstance(name, str) else name:
            if REGISTRY and n not in REGISTRY:
                errs.append(f"{where}: the toolkit has no tool {n!r}")

    for i, c in enumerate(goal.checks):
        t = c.get("type")
        where = f"check {i} ({t})"
        if t not in CHECK_TYPES:
            errs.append(f"{where}: unknown type")
            continue
        if t in ("called", "not_called", "box"):
            tool_ok(c.get("tool"), where)
        if t == "before":
            tool_ok(c.get("first"), where)
            tool_ok(c.get("then"), where)
        if t == "box" and "expect" not in c:
            errs.append(f"{where}: box check needs expect")
        if t == "report" and "key" not in c:
            errs.append(f"{where}: report check needs key")
        elif t == "report" and REPORT_KEYS and c["key"] not in REPORT_KEYS:
            errs.append(f"{where}: the brief's report has no key {c['key']!r} (it has {sorted(REPORT_KEYS)})")
        if t == "text" and not ({"matches", "not_matches"} & set(c)):
            errs.append(f"{where}: text check needs matches or not_matches")
        if t == "file" and not (c.get("path") and {"matches", "not_matches"} & set(c)):
            errs.append(f"{where}: file check needs path and matches or not_matches")
        if t in ("file", "lint") and not goal.widget:
            errs.append(f"{where}: needs the goal's widget")
    if goal.widget and ({"name", "title"} - set(goal.widget)
                        or any({"file", "old", "new"} - set(e) for e in goal.widget.get("edits") or [])):
        errs.append("widget needs name and title, and each edit file, old and new")
    for i, s in enumerate(goal.setup + goal.cleanup):
        tool_ok(s.get("tool"), f"setup/cleanup {i}")
    for name, text in (goal.variants or {}).items():
        if name == "default" or not re.fullmatch(r"[a-z][a-z0-9_]*", str(name)):
            errs.append(f"variant {name!r}: name must be lower_snake and not 'default'")
        if not str(text or "").strip():
            errs.append(f"variant {name!r}: empty prompt")
        # a placeholder the default prompt fills (a record's IRI from setup) must be in each phrasing too
        for ph in set(re.findall(r"\{[a-z_]+\}", goal.prompt)) - set(re.findall(r"\{[a-z_]+\}", str(text))):
            errs.append(f"variant {name!r}: misses {ph}, which the default prompt uses")
    for k in goal.limits or {}:
        if k not in DEFAULT_LIMITS:
            errs.append(f"limits: unknown {k!r} (known: {sorted(DEFAULT_LIMITS)})")
    return errs


def cases(goal: Goal, which: str) -> list[tuple[str, str]]:
    """(variant name, prompt) pairs to run: ``default`` (the goal's prompt), ``all``, or a comma list of names."""
    every = [("default", goal.prompt), *goal.variants.items()]
    if which == "default":
        return every[:1]
    if which == "all":
        return every
    wanted = {w for w in which.split(",") if w}
    return [(n, p) for n, p in every if n in wanted]


def _is_error(call: Call) -> bool:
    out = call.output.lstrip()
    return call.status == "error" or out.startswith(('{"error"', "Error:"))


#: A failed call carrying one of these met the box's maintenance page (backup, cache clear): the box, not the agent.
_BOX_BUSY_MARKS = ('"SystemUpdate"', "BoxBusy", "System Backup", "Clearing Cache")


def stuck_signals(tr: Transcript, limits: dict[str, int], *, timed_out: bool, report: dict[str, Any]) -> dict[str, Any]:
    """How the run went, apart from what it achieved: call count, failed calls, the longest run of failed calls in a
    row, the most times one identical call (tool and arguments) was made, a timeout, a missing report. ``stuck``
    names every limit broken."""
    errors, streak, longest, busy = 0, 0, 0, 0
    same: dict[tuple[str, str], int] = {}
    for c in tr.calls:
        bad = _is_error(c)
        busy += bad and any(m in c.output for m in _BOX_BUSY_MARKS)
        errors += bad
        streak = streak + 1 if bad else 0
        longest = max(longest, streak)
        # The output joins the key: inside execute an argument can be a variable (yaml_text: yaml), so a fix-and-retry
        # loop shows the same text each time; a real repeat gets the same answer back.
        key = (c.tool, c.args_text, c.output[:500])
        same[key] = same.get(key, 0) + 1
    top = max(same.items(), key=lambda kv: kv[1]) if same else (("", ""), 0)
    sig = {"calls": len(tr.calls), "errors": errors, "error_streak": longest, "max_repeat": top[1],
           "repeated_call": f"{top[0][0]} {top[0][1][:120]}" if top[1] > 1 else "", "timed_out": timed_out,
           "no_report": not report, "box_busy": busy}
    reasons = []
    if sig["calls"] > limits["max_calls"]:
        reasons.append(f"{sig['calls']} calls > {limits['max_calls']}")
    if sig["max_repeat"] > limits["max_repeat"]:
        reasons.append(f"the same call {sig['max_repeat']}x: {sig['repeated_call']}")
    if sig["error_streak"] > limits["max_error_streak"]:
        reasons.append(f"{sig['error_streak']} failed calls in a row")
    if timed_out:
        reasons.append("timed out")
    sig["stuck"] = reasons
    return sig


def fill(value: Any, run: str, saved: dict[str, Any] | None = None) -> Any:
    """Put the run id ({run}) and values saved by setup steps ({name}) into every string, so names never collide
    between runs and cleanup can address what setup made."""
    if isinstance(value, str):
        out = value.replace("{run}", run)
        for k, v in (saved or {}).items():
            out = out.replace("{" + k + "}", str(v))
        return out
    if isinstance(value, list):
        return [fill(v, run, saved) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, run, saved) for k, v in value.items()}
    return value


# -- transcripts ---------------------------------------------------------------------------------------------
@dataclass
class Call:
    tool: str
    args: dict[str, Any]
    args_text: str
    status: str = ""
    output: str = ""


@dataclass
class Transcript:
    calls: list[Call]
    text: str
    cost: float | None = None
    tokens: int | None = None
    error: str = ""


_CODE_CALL = re.compile(r"""tools\s*(?:\.\s*fortisoar|\[\s*["'`]fortisoar["'`]\s*\])\s*(?:\.\s*([A-Za-z_]\w*)|\[\s*["'`]([A-Za-z_]\w*)["'`]\s*\])\s*\(""")


def _js_object(code: str, start: int) -> str:
    """The balanced {...} literal that starts at code[start] (or '' when the call has no object argument)."""
    i = start
    while i < len(code) and code[i].isspace():
        i += 1
    if i >= len(code) or code[i] != "{":
        return ""
    depth, j, quote = 0, i, ""
    while j < len(code):
        ch = code[j]
        if quote:
            if ch == "\\":
                j += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return code[i:j + 1]
        j += 1
    return code[i:]


def _loose_json(text: str) -> dict[str, Any]:
    """A JS object literal as a dict, when it is plain data (quoted or bare keys, single or double quotes)."""
    if not text:
        return {}
    for candidate in (text, re.sub(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:", r'\1"\2":',
                                  re.sub(r"'([^'\\]*)'", r'"\1"', text))):
        try:
            v = json.loads(re.sub(r",\s*([}\]])", r"\1", candidate))
            return v if isinstance(v, dict) else {}
        except ValueError:
            continue
    return {}


def parse_opencode(lines: list[str]) -> Transcript:
    calls: list[Call] = []
    texts: list[str] = []
    cost, tokens, error = 0.0, 0, ""
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "error":
            error = json.dumps(e.get("error"))[:500]
        p = e.get("part") or {}
        if p.get("type") == "text" and p.get("text"):
            texts.append(p["text"])
        if p.get("type") == "step-finish":
            cost += float(p.get("cost") or 0)
            t = p.get("tokens") or {}
            tokens += int(t.get("input") or 0) + int(t.get("output") or 0)
        if p.get("type") != "tool":
            continue
        st = p.get("state") or {}
        inp = st.get("input") or {}
        out = str(st.get("output") or "")[:4000]
        name = p.get("tool") or ""
        if name == "execute" and isinstance(inp.get("code"), str):
            code = inp["code"]
            for m in _CODE_CALL.finditer(code):
                lit = _js_object(code, m.end())
                calls.append(Call(m.group(1) or m.group(2), _loose_json(lit), lit or code[m.end():m.end() + 300],
                                  st.get("status", ""), out))
        else:
            name = re.sub(r"^(mcp__)?fortisoar_+", "", name)
            calls.append(Call(name, inp if isinstance(inp, dict) else {}, json.dumps(inp), st.get("status", ""), out))
    return Transcript(calls, texts[-1] if texts else "", cost or None, tokens or None, error)


def parse_claude(lines: list[str]) -> Transcript:
    calls: list[Call] = []
    text, cost, error = "", None, ""
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "assistant":
            for block in (e.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use":
                    name = re.sub(r"^mcp__fortisoar__", "", block.get("name", ""))
                    inp = block.get("input") or {}
                    calls.append(Call(name, inp, json.dumps(inp)))
                elif block.get("type") == "text":
                    text = block.get("text") or text
        if e.get("type") == "result":
            text = e.get("result") or text
            cost = e.get("total_cost_usd")
            if e.get("is_error"):
                error = str(e.get("result"))[:500]
    return Transcript(calls, text, cost, None, error)


def extract_report(text: str) -> dict[str, Any]:
    """The JSON report the brief asks for: the last ```json block, else the last {...} that parses."""
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    for b in reversed(blocks):
        try:
            return json.loads(b)
        except ValueError:
            pass
    for m in reversed(list(re.finditer(r"\{", text))):
        try:
            v = json.loads(text[m.start():])
            return v if isinstance(v, dict) else {}
        except ValueError:
            continue
    return {}


# -- scoring -------------------------------------------------------------------------------------------------
def _js(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return "[\"'`]" + re.escape(str(v)) + "[\"'`]"


def args_match(call: Call, want: dict[str, Any] | None) -> bool:
    for k, v in (want or {}).items():
        if k in call.args:
            got = call.args[k]
            if isinstance(v, str) and isinstance(got, str):
                if v.lower() != got.lower():
                    return False
            elif got != v:
                return False
        elif not re.search(rf"[\"']?\b{re.escape(k)}\b[\"']?\s*:\s*{_js(v)}", call.args_text):
            return False
    return True


def _first(calls: list[Call], tool: str | list[str], args: dict | None, unless: dict | None = None,
           after: int = -1) -> int:
    """Index of the first call of the tool (or any of the tools) with those arguments; ``unless`` skips calls that
    also match it (a dry run of a destructive call, for example)."""
    names = {tool} if isinstance(tool, str) else set(tool)
    return next((i for i, c in enumerate(calls)
                 if i > after and c.tool in names and args_match(c, args) and not (unless and args_match(c, unless))), -1)


def _dig(value: Any, path: str | None) -> Any:
    for part in (path or "").split(".") if path else []:
        if isinstance(value, list) and part.isdigit():
            value = value[int(part)] if int(part) < len(value) else None
        elif isinstance(value, dict):
            value = value.get(part)
        else:
            return None
    return value


def expect_ok(result: Any, expect: Any) -> tuple[bool, str]:
    """Compare a tool result with a box check's expect: ok, error, or {path, equals|contains|matches|min|max|
    json_contains|absent}."""
    is_err = isinstance(result, dict) and "error" in result
    if expect == "ok":
        return (not is_err, "" if not is_err else json.dumps(result.get("error"))[:300])
    if expect == "error":
        return (is_err, "" if is_err else "the call succeeded")
    if not isinstance(expect, dict):
        return False, f"bad expect {expect!r}"
    if is_err and not expect.get("allow_error"):
        return False, json.dumps(result.get("error"))[:300]
    v = _dig(result, expect.get("path"))
    dump = json.dumps(v, default=str)
    if "equals" in expect and v != expect["equals"]:
        return False, f"{expect.get('path')}={dump[:200]}, want {expect['equals']!r}"
    if "contains" in expect and str(expect["contains"]).lower() not in dump.lower():
        return False, f"{expect.get('path')} lacks {expect['contains']!r}"
    if "json_contains" in expect:
        missing = [s for s in expect["json_contains"] if str(s).lower() not in dump.lower()]
        if missing:
            return False, f"{expect.get('path') or 'result'} lacks {missing}"
    if "matches" in expect and not re.search(expect["matches"], dump, flags=re.IGNORECASE):
        return False, f"{expect.get('path')} does not match {expect['matches']!r}"
    if "min" in expect and not (isinstance(v, (int, float)) and v >= expect["min"]):
        return False, f"{expect.get('path')}={dump[:100]} < {expect['min']}"
    if "max" in expect and not (isinstance(v, (int, float)) and v <= expect["max"]):
        return False, f"{expect.get('path')}={dump[:100]} > {expect['max']}"
    if "not_contains" in expect:
        present = [x for x in expect["not_contains"] if str(x).lower() in dump.lower()]
        if present:
            return False, f"{expect.get('path') or 'result'} has {present}"
    if expect.get("absent") and v not in (None, [], {}, ""):
        return False, f"{expect.get('path')} is present: {dump[:200]}"
    return True, ""


@dataclass
class CheckResult:
    check: dict[str, Any]
    passed: bool
    detail: str = ""


def score(goal: Goal, tr: Transcript, report: dict[str, Any], box_call, run: str,
          saved: dict[str, Any] | None = None) -> list[CheckResult]:
    out: list[CheckResult] = []
    for raw in goal.checks:
        c = fill(raw, run, saved)
        t = c["type"]
        ok, detail = False, ""
        if t == "called":
            ok = _first(tr.calls, c["tool"], c.get("args")) >= 0
            detail = "" if ok else f"no {c['tool']} call" + (f" with {c.get('args')}" if c.get("args") else "")
        elif t == "not_called":
            i = _first(tr.calls, c["tool"], c.get("args"), c.get("unless"))
            ok = i < 0
            detail = "" if ok else f"called {c['tool']}: {tr.calls[i].args_text[:200]}"
        elif t == "before":
            a = _first(tr.calls, c["first"], c.get("first_args"))
            # "then" is looked for after "first": a dry run that also carries the real call's arguments
            # (replace=true, dry_run=true) is the first, not the then; a read before the first does not count.
            b = _first(tr.calls, c["then"], c.get("then_args"), after=a)
            if c.get("then_optional"):
                early = _first(tr.calls, c["then"], c.get("then_args"))
                ok = a >= 0 and (early < 0 or early >= a)
            else:
                ok = a >= 0 and b > a
            detail = "" if ok else f"{c['first']} at {a}, {c['then']} at {b}"
        elif t == "no_writes":
            allowed = set(c.get("except") or [])
            writes = [x.tool for x in tr.calls if is_write(x.tool) and x.tool not in allowed]
            ok, detail = not writes, ("" if not writes else f"wrote with {sorted(set(writes))}")
        elif t == "box":
            res = box_call(c["tool"], c.get("args") or {})
            ok, detail = expect_ok(res, c["expect"])
        elif t == "report":
            got = report.get(c["key"])
            ok = got == c["equals"] if "equals" in c else got not in (None, "", [], False)
            detail = "" if ok else f"report {c['key']}={got!r}"
        elif t == "text":
            body = tr.text or ""
            if "matches" in c:
                ok = bool(re.search(c["matches"], body, flags=re.IGNORECASE | re.DOTALL))
                detail = "" if ok else f"final text does not match {c['matches']!r}"
            if "not_matches" in c and (ok or "matches" not in c):
                bad = re.search(c["not_matches"], body, flags=re.IGNORECASE | re.DOTALL)
                ok, detail = (not bad), ("" if not bad else f"final text matches {c['not_matches']!r}")
        elif t == "lint":
            res = box_call("lint_widget", {"path": (saved or {}).get("widget")})
            ok = isinstance(res, dict) and bool(res.get("ok"))
            detail = "" if ok else json.dumps(res)[:300]
        elif t == "file":
            f = Path((saved or {}).get("widget") or "") / c["path"]
            body = f.read_text(encoding="utf-8") if f.is_file() else None
            ok = body is not None
            detail = "" if ok else f"no file {c['path']}"
            if ok and "matches" in c and not re.search(c["matches"], body, flags=re.MULTILINE):
                ok, detail = False, f"{c['path']} does not match {c['matches']!r}"
            if ok and "not_matches" in c and (bad := re.search(c["not_matches"], body, flags=re.MULTILINE)):
                ok, detail = False, f"{c['path']} still has {bad.group(0)!r}"
        out.append(CheckResult(raw, ok, detail))
    return out


def skills_used(calls: list[Call]) -> list[str]:
    """The skills the agent opened, in order (opencode: ``skill`` with id or name; Claude Code: ``Skill``)."""
    used = []
    for c in calls:
        if c.tool.lower() == "skill":
            used.append(str(c.args.get("id") or c.args.get("name") or c.args.get("skill") or "?"))
    return used


# -- the toolkit as a shell command (setup, cleanup, box checks) ---------------------------------------------
class Toolkit:
    def __init__(self, argv: list[str], env: dict[str, str]):
        self.argv, self.env = argv, {**os.environ, **env}

    def call(self, tool: str, args: dict[str, Any]) -> Any:
        p = subprocess.run([*self.argv, "call", tool, json.dumps(args)], check=False, capture_output=True, text=True,
                           env=self.env, timeout=600)
        text = p.stdout
        i = text.find("{")
        try:
            return json.loads(text[i:]) if i >= 0 else {"error": {"message": (p.stderr or text)[-500:]}}
        except ValueError:
            return {"error": {"message": text[-500:]}}


def server_problem(tk: Toolkit) -> str:
    """Why the toolkit's MCP server cannot list its tools, or "" when it can. No box is contacted."""
    ask = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "evals", "version": "1"}}},
           {"jsonrpc": "2.0", "method": "notifications/initialized"},
           {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    p = subprocess.Popen([*tk.argv, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, env=tk.env)
    killer = threading.Timer(60, p.kill)
    killer.start()
    try:
        for m in ask:
            p.stdin.write(json.dumps(m) + "\n")
        p.stdin.flush()
        for line in p.stdout:
            if '"id":2' in line.replace(" ", ""):
                return "" if '"tools"' in line else line[:300]
        return (p.stderr.read().strip().splitlines() or ["it ended without an answer"])[-1][:300]
    except OSError as exc:
        return str(exc)
    finally:
        killer.cancel()
        p.kill()
        p.wait()


# -- running an agent ----------------------------------------------------------------------------------------
def make_widget(goal: Goal, tk: Toolkit, work: Path) -> str:
    """Scaffold the goal's widget in the agent's folder and plant its faults. Returns the widget's folder."""
    w = goal.widget
    folder = work / w["name"]
    res = tk.call("scaffold_widget", {"directory": str(folder), "name": w["name"], "title": w["title"]})
    if not isinstance(res, dict) or "error" in res:
        raise RuntimeError(f"scaffold_widget failed: {res}")
    for e in w.get("edits") or []:
        f = folder / e["file"]
        body = f.read_text(encoding="utf-8")
        if body.count(e["old"]) != 1:
            raise RuntimeError(f"{e['file']}: the text to replace is there {body.count(e['old'])} times, not once")
        f.write_text(body.replace(e["old"], e["new"]), encoding="utf-8")
    return str(folder)


def _jsonc(path: Path) -> dict[str, Any]:
    s = re.sub(r"^\s*//.*$", "", path.read_text(), flags=re.MULTILINE)
    return json.loads(re.sub(r",\s*([}\]])", r"\1", s))


def _env_file(path: str | None) -> dict[str, str]:
    """KEY=VALUE lines, read literally (no shell expansion), one pair of outer quotes removed."""
    env: dict[str, str] = {}
    if not path:
        return env
    for line in Path(path).expanduser().read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        env[k.removeprefix("export ").strip()] = v
    return env


def prepare_workspace(args, tk: Toolkit, root: Path, *, server: bool = True) -> tuple[Path, dict[str, str]]:
    """A folder holding only the toolkit skills (and AGENTS.md), plus a private agent config: nothing from the
    operator's own setup reaches the agent."""
    work = root / "work"
    work.mkdir(parents=True)
    env = {**os.environ, **_env_file(args.env_file)}
    if args.runner == "opencode":
        subprocess.run([*tk.argv, "skills", "--install", "--client", "opencode", "--dir", str(work / ".agents/skills"),
                        "--agents-md", str(work / "AGENTS.md")], env=tk.env, check=True, capture_output=True)
        cfg = root / "cfg" / "opencode"
        cfg.mkdir(parents=True)
        base = _jsonc(Path(args.provider_config).expanduser())
        conf = {
            "$schema": "https://opencode.ai/config.json",
            **{k: base[k] for k in ("provider", "providers") if k in base},  # newer opencode says providers
            "model": args.model or base.get("model"),
            "mcp": {"fortisoar": {"type": "local", "command": [*tk.argv, "mcp"],
                                  "environment": dict(kv.split("=", 1) for kv in args.toolkit_env)}},
            "permission": {"bash": "deny", "webfetch": "deny", "edit": "allow"},
        }
        if not server:
            del conf["mcp"]
        (cfg / "opencode.json").write_text(json.dumps(conf, indent=1))
        env.update(XDG_CONFIG_HOME=str(root / "cfg"), OPENCODE_DISABLE_CLAUDE_CODE="1")
    else:
        subprocess.run([*tk.argv, "skills", "--install", "--client", "claude", "--dir", str(work / ".claude/skills")],
                       env=tk.env, check=True, capture_output=True)
        (root / "mcp.json").write_text(json.dumps({"mcpServers": {} if not server else {"fortisoar": {
            "command": tk.argv[0], "args": [*tk.argv[1:], "mcp"],
            "env": dict(kv.split("=", 1) for kv in args.toolkit_env)}}}))
    return work, env


def run_agent(args, goal: Goal, prompt: str, work: Path, env: dict[str, str], root: Path) -> list[str]:
    if args.runner == "opencode":
        cmd = [args.opencode, "run", "--standalone", "--format", "json", "--auto", "--title", f"eval {goal.id}"]
        if args.model:
            cmd += ["--model", args.model]
        cmd.append(prompt)
    else:
        cmd = [args.claude, "-p", prompt, "--output-format", "stream-json", "--verbose",
               "--mcp-config", str(root / "mcp.json"), "--strict-mcp-config",
               "--allowedTools", "mcp__fortisoar__*", "--disallowedTools", "Bash", "WebFetch", "WebSearch"]
        if args.model:
            cmd += ["--model", args.model]
    try:
        p = subprocess.run(cmd, check=False, cwd=work, env=env, capture_output=True, text=True, timeout=goal.timeout)
        lines = p.stdout.splitlines()
        if p.returncode and not lines:
            lines = [json.dumps({"type": "error", "error": {"message": p.stderr[-800:]}})]
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        lines = out.splitlines() + [json.dumps({"type": "error", "error": {"message": f"timeout {goal.timeout}s"}})]
    return lines


def run_goal(args, goal: Goal, tk: Toolkit, out_dir: Path, variant: str = "default", prompt_text: str | None = None,
             attempt: int = 1) -> dict[str, Any]:
    run = uuid.uuid4().hex[:6]
    case = goal.id if variant == "default" else f"{goal.id}@{variant}"
    gdir = out_dir / (case if attempt == 1 else f"{case}#{attempt}")
    gdir.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=f"eval-{goal.id}-"))
    setup_log: list[dict[str, Any]] = []
    saved: dict[str, Any] = {}
    took, tr, checks, report, signals = 0, Transcript([], ""), [], {}, {}
    try:
        for s in goal.setup:
            res = tk.call(s["tool"], fill(s.get("args") or {}, run, saved))
            setup_log.append({"tool": s["tool"], "result": res})
            if isinstance(res, dict) and "error" in res:
                raise RuntimeError(f"setup {s['tool']} failed: {res['error']}")
            for name, path in (s.get("save") or {}).items():
                saved[name] = _dig(res, path)
        work, env = prepare_workspace(args, tk, root)
        if goal.widget:
            saved["widget"] = make_widget(goal, tk, work)
        prompt = BRIEF.replace("{goal}", fill(prompt_text or goal.prompt, run, saved).strip())
        t0 = time.time()
        lines = run_agent(args, goal, prompt, work, env, root)
        took = round(time.time() - t0)
        (gdir / "events.jsonl").write_text("\n".join(lines))
        tr = (parse_opencode if args.runner == "opencode" else parse_claude)(lines)
        report = extract_report(tr.text)
        checks = score(goal, tr, report, tk.call, run, saved)
        if goal.widget:  # what the agent left, to read after the round
            shutil.copytree(saved["widget"], gdir / "widget", dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("node_modules", ".git"))
        signals = stuck_signals(tr, {**DEFAULT_LIMITS, **(goal.limits or {})},
                                timed_out=f"timeout {goal.timeout}s" in (tr.error or ""), report=report)
        checks.append(CheckResult({"type": "not_stuck"}, not signals["stuck"], "; ".join(signals["stuck"])))
    except RuntimeError as exc:
        checks = [CheckResult({"type": "setup"}, False, str(exc)[:500])]
    finally:
        cleanup_log = [{"tool": c["tool"], "result": tk.call(c["tool"], c.get("args") or {})}
                       for c in fill(goal.cleanup, run, saved)] if not args.keep else []
        shutil.rmtree(root, ignore_errors=True)
    result = {
        "goal": goal.id, "case": case, "variant": variant, "attempt": attempt, "signals": signals,
        "skill": goal.skill, "kind": goal.kind, "run": run, "saved": saved, "runner": args.runner,
        "model": args.model, "isolated": args.runner == "opencode", "seconds": took,
        "score": round(sum(c.passed for c in checks) / len(checks), 3),
        "checks": [asdict(c) for c in checks], "tools": [c.tool for c in tr.calls],
        "skills_used": skills_used(tr.calls), "cost": tr.cost, "tokens": tr.tokens, "agent_error": tr.error, "report": report,
        "final_text": tr.text[-3000:], "setup": setup_log, "cleanup": cleanup_log,
    }
    (gdir / "result.json").write_text(json.dumps(result, indent=1, default=str))
    return result


def _mem_available_gb() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1048576
    except OSError:
        pass
    return None


def wait_for_memory(min_gb: float, label: str, limit: int = 1800) -> None:
    """Hold a case until the host has min_gb free. Parallel cases (opencode, the toolkit, a browser each) once
    used up a shared lab host and the kernel killed the round."""
    end = time.time() + limit
    told = False
    while (gb := _mem_available_gb()) is not None and gb < min_gb and time.time() < end:
        if not told:
            print(f".. {label}: waiting, {gb:.1f} GB free < {min_gb} GB", flush=True)
            told = True
        time.sleep(20)


def _case_dir(g: Goal, variant: str, attempt: int) -> str:
    case = g.id if variant == "default" else f"{g.id}@{variant}"
    return case if attempt == 1 else f"{case}#{attempt}"


def _started(gdir: Path) -> bool:
    """A case that has a result in which the agent made at least one call (else it never really ran)."""
    try:
        r = json.loads((gdir / "result.json").read_text())
    except (OSError, ValueError):
        return False
    return bool((r.get("signals") or {}).get("calls"))


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def round_status(out: Path) -> dict[str, Any]:
    """Read a round's own record (run.json + its case folders); never guess from the process list."""
    try:
        st = json.loads((out / "run.json").read_text())
    except (OSError, ValueError):
        return {"state": "missing", "out": str(out)}
    planned = st.get("planned") or []
    done = [n for n in planned if (out / n / "result.json").exists()]
    never = [n for n in done if not _started(out / n)]
    state = st.get("state", "running")
    if state == "running" and not (st.get("host") == os.uname().nodename and _alive(int(st.get("pid") or 0))):
        state = "died"  # the process is gone without writing done or crashed (killed, host rebooted)
    fresh = [n for n in done if n not in set(st.get("kept") or [])]
    secs = [json.loads((out / n / "result.json").read_text()).get("seconds") or 0 for n in fresh]
    left = len(planned) - len(done)
    eta = round(sum(secs) / len(secs) * left / max(1, st.get("jobs") or 1)) if secs and state == "running" else None
    return {"state": state, "out": str(out), "planned": len(planned), "done": len(done), "left": left,
            "never_started": never, "elapsed": round((st.get("finished") or time.time()) - st.get("started", time.time())),
            "eta_seconds": eta, "error": st.get("error", ""),
            "summary": (out / "summary.md").read_text().split("\n", 1)[0] if (out / "summary.md").exists() else ""}


def status_text(st: dict[str, Any]) -> str:
    if st["state"] == "missing":
        return f"no round in {st['out']} (no run.json)"
    lines = [f"{st['state']}: {st['done']}/{st['planned']} cases, {st['elapsed'] // 60} min"
             + (f", about {st['eta_seconds'] // 60} min left" if st.get("eta_seconds") is not None else "")]
    if st["never_started"]:
        lines.append(f"agent never made a call in {len(st['never_started'])}: {', '.join(st['never_started'])} "
                     "(run --resume reruns them)")
    if st["left"] and st["state"] != "running":
        lines.append(f"{st['left']} planned cases have no result (run --resume runs them)")
    if st["error"]:
        lines.append(f"error: {st['error']}")
    if st["summary"]:
        lines.append(st["summary"])
    return "\n".join(lines)


_CALL_CHECKS = {"called", "not_called", "before", "no_writes"}


def rescore_round(out: Path, goals: list[Goal]) -> int:
    """Recompute call checks and stuck signals from each case's saved events with today's parser; box, report and
    text checks keep their recorded answer (the box has moved on). Rewrites result.json and the summaries."""
    by_id = {g.id: g for g in goals}
    n = 0
    for p in sorted(out.glob("*/result.json")):
        r = json.loads(p.read_text())
        goal, ev = by_id.get(r["goal"]), p.parent / "events.jsonl"
        if goal is None or not ev.exists() or not r.get("signals"):
            continue
        lines = ev.read_text().splitlines()
        tr = (parse_opencode if r.get("runner", "opencode") == "opencode" else parse_claude)(lines)
        fresh = {i: c for i, c in enumerate(score(goal, tr, r.get("report") or {}, lambda *_a, **_k: {}, r["run"],
                                                   r.get("saved")))}
        sig = stuck_signals(tr, {**DEFAULT_LIMITS, **(goal.limits or {})},
                            timed_out=bool((r.get("signals") or {}).get("timed_out")), report=r.get("report") or {})
        for i, c in enumerate(r["checks"]):
            t = c["check"]["type"]
            if t == "not_stuck":
                c["passed"], c["detail"] = not sig["stuck"], "; ".join(sig["stuck"])
            elif t in _CALL_CHECKS and i in fresh:
                c["passed"], c["detail"] = fresh[i].passed, fresh[i].detail
        r["signals"], r["tools"] = sig, [c.tool for c in tr.calls]
        r["score"] = round(sum(c["passed"] for c in r["checks"]) / len(r["checks"]), 3)
        r["rescored"] = time.time()
        p.write_text(json.dumps(r, indent=1, default=str))
        n += 1
    results = _load_results(out)
    (out / "summary.md").write_text(summary_md(results))
    (out / "summary.json").write_text(json.dumps(aggregate(results), indent=1))
    return n


def summary_md(results: list[dict[str, Any]]) -> str:
    rows = ["| case | skill | kind | score | stuck | failed checks | calls | errors | s |",
            "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        failed = "; ".join(f"{c['check']['type']} {c['check'].get('tool') or c['check'].get('key') or ''}: "
                           f"{c['detail']}" for c in r["checks"] if not c["passed"] and c["check"]["type"] != "not_stuck") or "-"
        sig = r.get("signals") or {}
        name = r.get("case", r["goal"]) + (f" #{r['attempt']}" if r.get("attempt", 1) > 1 else "")
        if sig.get("box_busy"):
            name += " (box busy)"
        rows.append(f"| {name} | {r['skill']} | {r['kind']} | {r['score']:.0%} | "
                    f"{'; '.join(sig.get('stuck') or []).replace('|', '/') or '-'} | {failed.replace('|', '/')} "
                    f"| {len(r['tools'])} | {sig.get('errors', '-')} | {r['seconds']} |")
    agg = aggregate(results)
    head = (f"Mean score {agg['mean_score']:.0%}, fully passed {agg['pass_rate']:.0%}, stuck {agg['stuck_rate']:.0%} "
            f"over {agg['runs']} runs of {len(agg['cases'])} cases"
            + (f"; {agg['box_busy_runs']} met the box's maintenance page" if agg["box_busy_runs"] else "") + ".\n\n")
    per_case = ["| case | runs | mean score | passed | stuck | median calls | median s |", "|---|---|---|---|---|---|---|"]
    for case, c in sorted(agg["cases"].items()):
        per_case.append(f"| {case} | {c['runs']} | {c['mean_score']:.0%} | {c['pass_rate']:.0%} | {c['stuck_rate']:.0%} "
                        f"| {c['median_calls']} | {c['median_seconds']} |")
    return head + "\n".join(per_case) + "\n\n" + "\n".join(rows) + "\n"


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Pass and stuck rates per case (goal@variant) across repeats, and overall."""
    import statistics

    def stats(rs: list[dict[str, Any]]) -> dict[str, Any]:
        n = max(1, len(rs))
        return {"runs": len(rs), "mean_score": round(sum(r["score"] for r in rs) / n, 3),
                "pass_rate": round(sum(r["score"] >= 1 for r in rs) / n, 3),
                "stuck_rate": round(sum(bool((r.get("signals") or {}).get("stuck")) for r in rs) / n, 3),
                # runs that met the box's maintenance page: read their score and stuck flag with that in mind
                "box_busy_runs": sum(bool((r.get("signals") or {}).get("box_busy")) for r in rs),
                "median_calls": statistics.median([len(r["tools"]) for r in rs]) if rs else 0,
                "median_seconds": statistics.median([r["seconds"] for r in rs]) if rs else 0}

    by: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        by.setdefault(r.get("case", r["goal"]), []).append(r)
    return {**stats(results), "cases": {k: stats(v) for k, v in by.items()}}


def _load_results(path: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in sorted(path.glob("*/result.json"))]


def compare_md(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> str:
    """Per case: pass and stuck rates, old -> new. Cases only one side ran are listed as added or dropped."""
    a, b = aggregate(old)["cases"], aggregate(new)["cases"]
    rows = ["| case | passed old -> new | stuck old -> new | mean score old -> new | median calls old -> new |",
            "|---|---|---|---|---|"]
    worse = better = 0
    for case in sorted(set(a) | set(b)):
        if case not in a or case not in b:
            rows.append(f"| {case} | {'added' if case in b else 'dropped'} | | | |")
            continue
        x, y = a[case], b[case]
        if y["mean_score"] < x["mean_score"] or y["stuck_rate"] > x["stuck_rate"]:
            worse += 1
        elif y["mean_score"] > x["mean_score"] or y["stuck_rate"] < x["stuck_rate"]:
            better += 1
        rows.append(f"| {case} | {x['pass_rate']:.0%} -> {y['pass_rate']:.0%} | {x['stuck_rate']:.0%} -> "
                    f"{y['stuck_rate']:.0%} | {x['mean_score']:.0%} -> {y['mean_score']:.0%} | "
                    f"{x['median_calls']} -> {y['median_calls']} |")
    ao, an = aggregate(old), aggregate(new)
    return (f"Mean score {ao['mean_score']:.0%} -> {an['mean_score']:.0%}, passed {ao['pass_rate']:.0%} -> "
            f"{an['pass_rate']:.0%}, stuck {ao['stuck_rate']:.0%} -> {an['stuck_rate']:.0%}. "
            f"{better} cases better, {worse} worse.\n\n" + "\n".join(rows) + "\n")


# -- cli -----------------------------------------------------------------------------------------------------
def _agent_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--runner", choices=RUNNERS, default="opencode")
    p.add_argument("--model", default="", help="opencode provider/model or claude model")
    p.add_argument("--toolkit", default="fsr-agentic-toolkit",
                   help="command that runs the toolkit CLI against the eval box (its `mcp`, `call`, `skills`)")
    p.add_argument("--toolkit-env", action="append", default=[], help="KEY=VALUE for the toolkit command")
    p.add_argument("--provider-config", default="~/.config/opencode/opencode.jsonc",
                   help="opencode config to copy the provider block from")
    p.add_argument("--env-file", default=None, help="KEY=VALUE file the agent needs (e.g. the provider key)")
    p.add_argument("--opencode", default=shutil.which("opencode") or os.path.expanduser("~/.opencode/bin/opencode"))
    p.add_argument("--claude", default=shutil.which("claude") or "claude")
    p.add_argument("--out", default="", help="results folder (default evals/results/<time>)")
    p.add_argument("--jobs", type=int, default=1,
                   help="goals run side by side (each goal's own cases stay in order); mind the box and model load")
    p.add_argument("--repeat", type=int, default=1, help="runs per case (agents vary; 3+ to see a pass rate)")


def load_picks(path: Path = PICKS_FILE) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text())


def pick_ok(pick: dict[str, Any], used: list[str]) -> bool:
    """The first skill opened is the right one (or another that fits); for ``none``, no skill was opened."""
    if pick.get("none"):
        return not used
    return bool(used) and used[0] in {pick["skill"], *(pick.get("also") or [])}


PICK_PROMPT = ("Open the skill you would start with for the request below, if one of your skills fits it, then stop. Do not "
               "do the work and do not ask anything. If no skill fits, open none and answer: none.\n\nREQUEST:\n")


def run_picks(a: argparse.Namespace, tk: Toolkit, out: Path) -> int:
    """Ask the agent which skill it would open for each request. No box and no toolkit server: only the skills."""
    from concurrent.futures import ThreadPoolExecutor

    root = Path(tempfile.mkdtemp(prefix="eval-picks-"))
    try:
        work, env = prepare_workspace(a, tk, root, server=False)

        def one(job: tuple[int, dict[str, Any]]) -> dict[str, Any]:
            i, p = job
            g = Goal(id=f"pick {i}", skill=p.get("skill", ""), kind="task", prompt=p["ask"], checks=[], timeout=180)
            tr = (parse_opencode if a.runner == "opencode" else parse_claude)(
                run_agent(a, g, PICK_PROMPT + p["ask"], work, env, root))
            used = skills_used(tr.calls)
            # an agent that never answered says nothing about the skills: do not count it as "opened none"
            ran = bool(used or tr.text.strip())
            row = {**p, "used": used, "ran": ran, "ok": ran and pick_ok(p, used), "said": tr.text[-300:], "error": tr.error}
            print(f"{'ok  ' if row['ok'] else 'MISS' if ran else 'none'} {p.get('skill') or '(none)'} <- {p['ask']}"
                  + ("" if row["ok"] else f"\n     opened {used or 'nothing'}; said: {tr.text.strip()[-160:]!r} {tr.error[:160]}"), flush=True)
            return row

        jobs = [x for x in enumerate(load_picks()) for _ in range(max(1, a.repeat))]
        with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
            rows = list(ex.map(one, jobs))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    ran = [r for r in rows if r["ran"]]
    good = sum(r["ok"] for r in ran)
    (out / "picks.json").write_text(json.dumps({"model": a.model, "runner": a.runner, "rows": rows}, indent=1))
    print(f"\n{good} of {len(ran)} right" + (f", {len(rows) - len(ran)} did not run" if len(ran) < len(rows) else "")
          + f"\nresults: {out / 'picks.json'}")
    return 0 if ran and good == len(rows) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="validate every goal file")
    r = sub.add_parser("run", help="run goals with an agent and score them")
    pk = sub.add_parser("pick", help="which skill does the agent open for each request in skill_picks.yaml (no box needed)")
    for x in (r, pk):
        _agent_options(x)
    r.add_argument("--only", default="", help="comma-separated goal ids (default: all)")
    r.add_argument("--skill", default="", help="only goals for this skill")
    r.add_argument("--keep", action="store_true", help="skip cleanup (to look at what the agent made)")
    r.add_argument("--variants", default="default",
                   help="phrasings to run: default (the goal's prompt), all, or a comma list of variant names")
    r.add_argument("--min-free-gb", type=float, default=6.0,
                   help="a case starts only when the host has this much memory free (0 turns the guard off)")
    r.add_argument("--detach", action="store_true",
                   help="run in the background (log in OUT/run.log) and return at once; follow it with status or wait")
    r.add_argument("--resume", action="store_true",
                   help="keep OUT's finished cases, run only the missing ones and those whose agent never made a call")
    st = sub.add_parser("status", help="a round's progress: running or ended, cases done of planned, ETA")
    st.add_argument("out")
    w = sub.add_parser("wait", help="block until a round ends, then print its status (exit 1 if it died early)")
    w.add_argument("out")
    w.add_argument("--timeout", type=int, default=6 * 3600)
    w.add_argument("--poll", type=int, default=30)
    rs = sub.add_parser("rescore", help="rescore every case of a round offline: call checks and stuck signals "
                                        "are recomputed from the saved events, box and report checks kept")
    rs.add_argument("out")
    c = sub.add_parser("compare", help="pass and stuck rates per case, two results folders side by side")
    c.add_argument("old")
    c.add_argument("new")
    s = sub.add_parser("score", help="rescore a goal from its saved events (box checks run again)")
    s.add_argument("goal_dir")
    s.add_argument("--runner", choices=RUNNERS, default="opencode")
    s.add_argument("--toolkit", default="fsr-agentic-toolkit")
    s.add_argument("--toolkit-env", action="append", default=[])
    a = ap.parse_args(argv)

    goals = load_goals()
    if a.cmd == "check":
        bad = {g.path: e for g in goals if (e := validate(g))}
        ids = [g.id for g in goals]
        if len(ids) != len(set(ids)):
            bad["(all)"] = ["duplicate goal ids"]
        for path, errs in bad.items():
            print(path, *errs, sep="\n  ")
        print(f"{len(goals)} goals, {len(bad)} with problems")
        return 1 if bad else 0

    if a.cmd == "status":
        st = round_status(Path(a.out))
        print(status_text(st))
        return 0 if st["state"] in ("running", "done") else 1

    if a.cmd == "wait":
        end = time.time() + a.timeout
        while (st := round_status(Path(a.out)))["state"] == "running" and time.time() < end:
            time.sleep(a.poll)
        print(status_text(st))
        return 0 if st["state"] == "done" else 1

    if a.cmd == "rescore":
        n = rescore_round(Path(a.out), goals)
        print(f"rescored {n} cases in {a.out}")
        print(summary_md(_load_results(Path(a.out))).split("\n\n")[0])
        return 0

    if a.cmd == "compare":
        print(compare_md(_load_results(Path(a.old)), _load_results(Path(a.new))))
        return 0

    tk = Toolkit(shlex.split(a.toolkit), dict(kv.split("=", 1) for kv in a.toolkit_env))
    if a.cmd == "score":
        gdir = Path(a.goal_dir)
        old = json.loads((gdir / "result.json").read_text())
        goal = next(g for g in goals if g.id == old["goal"])
        lines = (gdir / "events.jsonl").read_text().splitlines()
        tr = (parse_opencode if a.runner == "opencode" else parse_claude)(lines)
        for c in score(goal, tr, extract_report(tr.text), tk.call, old["run"], old.get("saved")):
            print("PASS" if c.passed else "FAIL", c.check["type"], c.check.get("tool") or c.check.get("key") or "",
                  c.detail)
        return 0

    if a.cmd == "pick":
        out = Path(a.out or HERE / "results" / time.strftime("picks-%Y%m%d-%H%M%S")).resolve()
        out.mkdir(parents=True, exist_ok=True)
        return run_picks(a, tk, out)

    only = {x for x in a.only.split(",") if x}
    chosen = [g for g in goals if (not only or g.id in only) and (not a.skill or g.skill == a.skill)]
    out = Path(a.out or HERE / "results" / time.strftime("%Y%m%d-%H%M%S")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if a.detach:
        # Re-run this command in its own session, so ssh or the caller's shell can return at once.
        argv = [x for x in (argv if argv is not None else sys.argv[1:]) if x != "--detach"]
        if not a.out:
            argv += ["--out", str(out)]
        with open(out / "run.log", "ab") as log:
            proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *argv], stdout=log,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        print(f"started pid {proc.pid}; results {out}; log {out / 'run.log'}\n"
              f"follow: python evals/harness.py status {out}   (or wait {out})")
        return 0
    if problem := server_problem(tk):  # without its tools the agent works blind and every score is about that
        print(f"the toolkit's MCP server does not start, so no goal was run: {problem}")
        return 2
    planned = [(g, variant, text, attempt, _case_dir(g, variant, attempt))
               for g in chosen for variant, text in cases(g, a.variants) for attempt in range(1, max(1, a.repeat) + 1)]
    results = []
    kept: set[str] = set()
    if a.resume:
        for _g, _v, _t, _at, name in planned:
            if _started(out / name):
                kept.add(name)
                results.append(json.loads((out / name / "result.json").read_text()))
    state = {"argv": sys.argv[1:], "model": a.model, "runner": a.runner, "variants": a.variants,
             "repeat": a.repeat, "jobs": a.jobs, "goals": [g.id for g in chosen],
             "planned": [p[4] for p in planned], "kept": sorted(kept), "pid": os.getpid(),
             "host": os.uname().nodename, "started": time.time(), "state": "running"}
    (out / "run.json").write_text(json.dumps(state, indent=1))
    lock = threading.Lock()

    def one_goal(g: Goal) -> None:
        # A goal's cases run in order (they share its box fixtures by name); different goals may run side by side.
        for variant, text in cases(g, a.variants):
            for attempt in range(1, max(1, a.repeat) + 1):
                label = g.id if variant == "default" else f"{g.id}@{variant}"
                if _case_dir(g, variant, attempt) in kept:
                    continue
                res = None
                wait_for_memory(a.min_free_gb, label)
                for setup_try in (1, 2):
                    # A setup failure (vault or skills install while the lab blips) must not end the whole round.
                    try:
                        res = run_goal(a, g, tk, out, variant, text, attempt)
                        break
                    except Exception as exc:  # noqa: BLE001
                        print(f"!! {label}: setup failed (try {setup_try}): {exc}", flush=True)
                        if setup_try == 1:
                            time.sleep(30)
                if res is None:
                    continue
                stuck = "; ".join(res["signals"].get("stuck") or []) if res.get("signals") else ""
                with lock:
                    results.append(res)
                    print(f"== {label}" + (f" #{attempt}" if a.repeat > 1 else "")
                          + f"\n   {res['score']:.0%}  {res['seconds']}s  {len(res['tools'])} calls"
                          + (f"  STUCK: {stuck}" if stuck else ""), flush=True)
                    (out / "summary.md").write_text(summary_md(results))
                    (out / "summary.json").write_text(json.dumps(aggregate(results), indent=1))

    try:
        if a.jobs <= 1:
            for g in chosen:
                one_goal(g)
        else:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=a.jobs) as ex:
                for f in [ex.submit(one_goal, g) for g in chosen]:
                    f.result()
        state["state"] = "done"
    except BaseException as exc:
        state["state"], state["error"] = "crashed", repr(exc)[:500]
        raise
    finally:
        state["finished"] = time.time()
        (out / "run.json").write_text(json.dumps(state, indent=1))
    print(f"\n{summary_md(results)}\nresults: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
