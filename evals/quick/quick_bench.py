"""Quick model bench: 15 short, auto-graded tasks of everyday work (easy / medium / hard), timed.

Each task is one prompt; the answer is graded by hidden checks, so a score is a fraction (partial credit).
No box, no agent loop, nothing to clean up.

  python evals/quick/quick_bench.py run OUT.json [--models a,b] [--reps 2] [--only id,id] [--temp 0.6]
  python evals/quick/quick_bench.py report OUT.json

Needs FRANK_BASE_URL and FRANK_API_KEY in the environment (or --base / --key). Default models: every chat model the
gateway lists (aliases such as eco/balanced/max, embedders, OCR and speech models are skipped).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# ---------------------------------------------------------------- grading helpers


def blocks(txt):
    """[(first-line-file-name-or-None, code)] for every fenced block."""
    out = []
    for m in re.finditer(r"(?:#\s*file:\s*`?(\S+?)`?[ \t]*\n)?```[\w+.-]*\n(.*?)```", txt, re.DOTALL):
        name, code = m.group(1), m.group(2)
        fm = re.match(r"\s*#\s*file:\s*`?(\S+?)`?\s*\n", code)
        if fm:
            name, code = fm.group(1), code[fm.end():]
        out.append((name, code))
    return out


def main_code(txt):
    b = blocks(txt)
    return max((c for _, c in b), key=len) if b else txt


def run_checks(files, checks, timeout=30):
    """files {name: source}; checks [python snippets run after `from <main> import *`]. Returns fraction passed."""
    d = tempfile.mkdtemp(prefix="qb-")
    for n, s in files.items():
        Path(d, n).write_text(s)
    runner = (
        "import sys, json, traceback\nsys.path.insert(0, {!r})\nns = {{}}\nres = []\n"
        "for n in {!r}:\n    exec('from %s import *' % n, ns)\n"
        "for c in json.loads(sys.stdin.read()):\n    try:\n        exec(c, ns); res.append(1)\n"
        "    except BaseException:\n        res.append(0)\nprint('RES' + json.dumps(res))\n"
    ).format(d, [n[:-3] for n in files if n.endswith(".py")])
    Path(d, "_run.py").write_text(runner)
    try:
        p = subprocess.run([sys.executable, "-I", str(Path(d, "_run.py"))], check=False, input=json.dumps(checks), text=True,
                           capture_output=True, timeout=timeout, cwd=d)
        m = re.search(r"RES(\[.*\])", p.stdout)
        res = json.loads(m.group(1)) if m else [0] * len(checks)
    except BaseException:  # noqa: BLE001 - a failed runner scores zero, never crashes the bench
        res = [0] * len(checks)
    return sum(res) / len(checks)


def g_code(checks, name="sol.py"):
    return lambda txt: run_checks({name: main_code(txt)}, checks)


def g_files(originals, checks):
    """Model returns changed files as blocks starting `# file: name.py`; unchanged files stay as given."""
    def grade(txt):
        files = dict(originals)
        for n, c in blocks(txt):
            if n:
                files[n] = c
        return run_checks(files, checks)
    return grade


# ---------------------------------------------------------------- tasks
TASKS = []


def task(id, band, prompt, grade):
    TASKS.append({"id": id, "band": band, "prompt": prompt, "grade": grade})


# ---- easy
def g_jinja(txt):
    expr = main_code(txt).strip().strip("`")
    expr = re.sub(r"^\{\{-?\s*|\s*-?\}\}$", "", expr.strip()).strip()
    import jinja2
    data1 = [{"severity": {"itemValue": "Critical"}}, {"severity": {"itemValue": "High"}}, {"severity": {"itemValue": "Critical"}}]
    ok = 0
    for alerts, want in ((data1, "2"), ([], "0"), ([{"severity": {"itemValue": "Low"}}], "0")):
        try:
            ok += jinja2.Template("{{ " + expr + " }}").render(alerts=alerts).strip() == want
        except Exception:  # noqa: BLE001, S110 - a template that does not render just scores 0
            pass
    return ok / 3


task("jinja_count", "easy", "Write a single Jinja2 expression (no {{ }} braces, no explanation) that evaluates to the number of "
     "items in the list `alerts` whose `severity.itemValue` equals 'Critical'. `alerts` is a list of dicts like "
     "{'severity': {'itemValue': 'High'}}. Put the expression in one code block.", g_jinja)


def g_commit(txt):
    t = re.sub(r"^```\w*\n|```\s*$", "", txt.strip()).strip()
    first = t.splitlines()[0] if t else ""
    pts = [len(first) <= 72 and len(first) > 8, not first.endswith("."), "timeout" in t.lower(),
           not re.search(r"co-authored|claude|generated with", t, re.IGNORECASE), re.match(r"^[A-Z][a-z]+", first) is not None
           and not re.match(r"^(Updated|Fixed|Added|Changed)\b", first)]
    return sum(pts) / len(pts)


task("commit_msg", "easy", "Write a git commit message (subject line of at most 72 characters in the imperative mood, no trailing "
     "period, optionally a short body after a blank line) for this diff. Reply with only the message.\n\n"
     "```diff\n--- a/connector/http.py\n+++ b/connector/http.py\n@@ def get_json(session, url, token):\n"
     "-    r = session.get(url, headers={'Authorization': 'Bearer ' + token})\n"
     "+    r = session.get(url, headers={'Authorization': 'Bearer ' + token}, timeout=30)\n"
     "     r.raise_for_status()\n     return r.json()\n```", g_commit)

_FAKE_FSR = """
class FakeFSR:
    def __init__(self, n):
        self.rows = [{'name': 'A%d' % i, 'status': {'itemValue': 'Open' if i % 3 == 0 else 'Closed'},
                      'severity': {'itemValue': 'Critical' if i % 2 == 0 else 'Low'}} for i in range(n)]
        self.calls = []
    def get(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        p = int(params['$page']); l = int(params['$limit'])
        return {'hydra:member': self.rows[(p - 1) * l:p * l], 'hydra:totalItems': len(self.rows)}
"""
task("pyfsr_page", "easy", "Write `open_critical_alert_names(fsr)`. `fsr.get(path, params)` returns a dict whose 'hydra:member' key "
     "is a list of alert dicts. Fetch every alert from '/api/3/alerts' by paging with params {'$limit': 100, '$page': n} "
     "(n starts at 1; stop when a page has fewer than 100 rows). Return the list of `name` for alerts whose "
     "`status.itemValue` is 'Open' and `severity.itemValue` is 'Critical'. Reply with one python code block.",
     g_code([_FAKE_FSR + "\nf = FakeFSR(250); r = open_critical_alert_names(f)\n"
             "assert r == [x['name'] for x in f.rows if x['status']['itemValue']=='Open' and x['severity']['itemValue']=='Critical']",
             _FAKE_FSR + "\nf = FakeFSR(250); open_critical_alert_names(f); assert len(f.calls) == 3 and all(c[0]=='/api/3/alerts' for c in f.calls)",
             _FAKE_FSR + "\nf = FakeFSR(100); open_critical_alert_names(f); assert len(f.calls) in (1, 2)",
             _FAKE_FSR + "\nassert open_critical_alert_names(FakeFSR(0)) == []"]))

_DOC = """# Reference

See the [setup guide](../guides/setup.md#install) and the [FAQ](../guide/faq.md).
Also the [API notes](api.md) and [changelog](../../CHANGELOG.md).
"""
task("md_links", "easy", "These files exist: docs/guides/setup.md, docs/guides/faq.md, docs/reference/api.md, CHANGELOG.md. "
     "The markdown below is docs/reference/overview.md. Fix every broken relative link (keep anchors) and reply with only the "
     "corrected full file in one code block.\n\n```markdown\n" + _DOC + "```",
     lambda t: sum([("../guides/setup.md#install" in t), ("../guides/faq.md" in t and "../guide/faq.md" not in t),
                    ("(api.md)" in t), ("(../../CHANGELOG.md)" in t)]) / 4)

task("cef_parse", "easy", "Write `parse_cef(line)` returning a dict with keys vendor, product, version, sig_id, name, severity (int) "
     "and ext (dict). The line looks like `CEF:0|Acme|FW|1.0|100|Port scan|5|src=1.2.3.4 dst=5.6.7.8 msg=hello big world act=blocked`. "
     "In the extension, a value runs until the next ` key=` token (so values may contain spaces). Reply with one python code block.",
     g_code([("r = parse_cef('CEF:0|Acme|FW|1.0|100|Port scan|5|src=1.2.3.4 dst=5.6.7.8 msg=hello big world act=blocked')\n"
             "assert (r['vendor'], r['product'], r['version'], r['sig_id'], r['name'], r['severity']) == ('Acme','FW','1.0','100','Port scan',5)"),
             ("r = parse_cef('CEF:0|Acme|FW|1.0|100|Port scan|5|src=1.2.3.4 dst=5.6.7.8 msg=hello big world act=blocked')\n"
             "assert r['ext'] == {'src':'1.2.3.4','dst':'5.6.7.8','msg':'hello big world','act':'blocked'}"),
             "assert parse_cef('CEF:0|A|B|2|7|n|1|k=v')['ext'] == {'k':'v'}",
             "assert parse_cef('CEF:0|A|B|2|7|n|10|')['ext'] == {} and parse_cef('CEF:0|A|B|2|7|n|10|')['severity'] == 10"]))

# ---- medium
_SEV_SPEC = ("def classify_severity(score, internet_facing, asset_tier):\n"
             "    # score 0-100 int; asset_tier in 'low','standard','crown'\n")
_SEV_OK = _SEV_SPEC + """    if not 0 <= score <= 100:
        raise ValueError('score')
    base = 'low' if score < 30 else 'medium' if score < 60 else 'high' if score < 85 else 'critical'
    order = ['low', 'medium', 'high', 'critical']
    i = order.index(base)
    if internet_facing and i < 3:
        i += 1
    if asset_tier == 'crown' and i < 3:
        i += 1
    if asset_tier == 'low' and i > 0 and base != 'critical':
        i -= 1
    return order[i]
"""
_MUTANTS = [
    _SEV_OK.replace("score < 30", "score <= 30"), _SEV_OK.replace("score < 85", "score < 90"),
    _SEV_OK.replace("if internet_facing and i < 3:", "if internet_facing and i < 2:"),
    _SEV_OK.replace("if not 0 <= score <= 100:\n        raise ValueError('score')", "pass"),
    _SEV_OK.replace("and base != 'critical'", ""),
]


def g_tests(txt):
    tests = main_code(txt)

    def passes(impl):
        d = tempfile.mkdtemp(prefix="qb-")
        Path(d, "impl.py").write_text(impl)
        Path(d, "t.py").write_text(f"import sys\nsys.path.insert(0, {d!r})\nfrom impl import *\n" + tests + "\nimport inspect\nbad = 0\nfor n, f in list(globals().items()):\n"
                                   "    if n.startswith('test') and callable(f):\n        try:\n            f()\n        except BaseException:\n            bad += 1\n"
                                   "print('BAD', bad)")
        try:
            p = subprocess.run([sys.executable, "-I", "t.py"], capture_output=True, text=True, timeout=20, cwd=d, check=False)
            return "BAD 0" in p.stdout and "BAD" in p.stdout
        except Exception:  # noqa: BLE001 - a crashed grader sandbox scores 0
            return False
    if not passes(_SEV_OK):
        return 0.0
    killed = sum(not passes(m) for m in _MUTANTS)
    return killed / len(_MUTANTS)


task("write_tests", "medium", "Write plain-assert unit tests (functions named test_*, no pytest import needed) for this function, from this "
     "spec: score maps to base level (0-29 low, 30-59 medium, 60-84 high, 85-100 critical); an internet-facing asset moves up "
     "one level; a 'crown' tier moves up one level; a 'low' tier moves down one level unless the base is critical; the result "
     "never goes above critical or below low; a score outside 0-100 raises ValueError. The function is "
     "`from impl import classify_severity`, signature `classify_severity(score, internet_facing, asset_tier)` where asset_tier is 'low', 'standard' or 'crown' and the result is one of the strings 'low', 'medium', 'high', 'critical'. Cover boundaries and combinations. Reply with one python code block.", g_tests)

_BUGGY = '''def dedupe_alerts(alerts, seen=[]):
    """Return alerts whose id has not been seen before (first occurrence wins)."""
    out = []
    for a in alerts:
        if a["id"] not in seen:
            seen.append(a["id"])
            out.append(a)
    return out
'''
task("diagnose_fix", "medium", "This function is called once per ingestion batch. The first batch works, but a later batch that contains "
     "ids it has never seen before comes back with some alerts missing, and tests run in the same process interfere with "
     "each other. Traceback-free; here is the output:\n\n    >>> dedupe_alerts([{'id':1},{'id':2}])\n    [{'id': 1}, {'id': 2}]\n"
     "    >>> dedupe_alerts([{'id':1},{'id':3}])\n    [{'id': 3}]\n\nExpected the second call to return both. Intended "
     "behaviour: dedupe within one call only, but allow an optional `seen` set the caller can pass to dedupe across calls "
     "(and it must be updated). Fix it; reply with only the function in one python code block.\n\n```python\n" + _BUGGY + "```",
     g_code(["assert dedupe_alerts([{'id':1},{'id':2}]) == [{'id':1},{'id':2}]",
             "dedupe_alerts([{'id':1}]); assert dedupe_alerts([{'id':1},{'id':3}]) == [{'id':1},{'id':3}]",
             "assert dedupe_alerts([{'id':1},{'id':1}]) == [{'id':1}]",
             "s=set(); dedupe_alerts([{'id':1}], s); assert dedupe_alerts([{'id':1},{'id':2}], s) == [{'id':2}] and s == {1,2}"]))

task("validate_input", "medium", "Write `validate_input(d)` returning a list of error strings (empty if valid). Rules, in this order, each "
     "producing exactly the message shown: 'name' required non-empty string -> 'name: required'; 'severity' must be one of "
     "low, medium, high, critical -> 'severity: invalid'; 'tags' optional, if present must be a list of strings -> 'tags: invalid'; "
     "'count' optional, if present must be an int (not bool) >= 0 -> 'count: invalid'; any other key -> '<key>: unknown'. "
     "Unknown-key errors come last, sorted by key. Reply with one python code block.",
     g_code(["assert validate_input({'name':'x','severity':'low'}) == []",
             "assert validate_input({}) == ['name: required', 'severity: invalid']",
             "assert validate_input({'name':'x','severity':'low','count':True}) == ['count: invalid']",
             "assert validate_input({'name':'x','severity':'low','tags':['a',1]}) == ['tags: invalid']",
             "assert validate_input({'name':'x','severity':'low','zz':1,'aa':2}) == ['aa: unknown','zz: unknown']",
             "assert validate_input({'name':'','severity':'bad','count':-1,'z':1}) == ['name: required','severity: invalid','count: invalid','z: unknown']"]))

task("reshape", "medium", "Write `summarize(alerts)`. `alerts` is a list of dicts: {'id', 'source', 'indicators': [{'type','value'}, ...]}. "
     "Return a list of dicts {'source', 'alerts': <count>, 'indicators': <count of distinct (type,value) pairs across that "
     "source's alerts>, 'types': <sorted list of distinct types>}, sorted by alerts descending then source ascending. "
     "Reply with one python code block.",
     g_code([("a=[{'id':1,'source':'fw','indicators':[{'type':'ip','value':'1'},{'type':'url','value':'u'}]},"
             "{'id':2,'source':'fw','indicators':[{'type':'ip','value':'1'}]},{'id':3,'source':'edr','indicators':[]},"
             "{'id':4,'source':'av','indicators':[{'type':'hash','value':'h'}]}]\n"
             "assert summarize(a) == [{'source':'fw','alerts':2,'indicators':2,'types':['ip','url']},"
             "{'source':'av','alerts':1,'indicators':1,'types':['hash']},{'source':'edr','alerts':1,'indicators':0,'types':[]}]"),
             "assert summarize([]) == []",
             "assert summarize([{'id':1,'source':'x','indicators':[{'type':'ip','value':'1'},{'type':'ip','value':'1'}]}])[0]['indicators'] == 1"]))

_FAKE_SESSION = """
class R:
    def __init__(self, code, body=None, headers=None):
        self.status_code = code; self._b = body or {}; self.headers = headers or {}
    def json(self): return self._b
class S:
    def __init__(self, script): self.script = list(script); self.calls = []
    def get(self, url, headers=None, params=None):
        self.calls.append((url, dict(headers or {}), dict(params or {}))); return self.script.pop(0)
"""
task("connector_fetch", "medium", "Write `fetch_all(session, url, token, sleep=time.sleep)` for a connector. It GETs `url` with header "
     "Authorization: 'Bearer <token>' and passes params {'cursor': c} only after the first page. Each response JSON has "
     "'items' (list) and optional 'next' (cursor string; absent/None on the last page). Return all items in order. On HTTP "
     "429 call sleep(int(response.headers.get('Retry-After', 1))) and retry the same page, at most 3 retries per page. On "
     "401 raise PermissionError at once. On 5xx or after retries are exhausted raise RuntimeError. Define nothing else public. "
     "Reply with one python code block (import what you need).",
     g_code([_FAKE_SESSION + "\ns=S([R(200,{'items':[1,2],'next':'c2'}),R(200,{'items':[3]})]); assert fetch_all(s,'u','T',sleep=lambda x:None)==[1,2,3]"
             "\nassert s.calls[0][1]['Authorization']=='Bearer T' and s.calls[0][2]=={} and s.calls[1][2]=={'cursor':'c2'}",
             _FAKE_SESSION + "\nw=[]; s=S([R(429,{},{'Retry-After':'4'}),R(200,{'items':[1]})]); assert fetch_all(s,'u','T',sleep=w.append)==[1] and w==[4]",
             _FAKE_SESSION + "\ns=S([R(401)]);\ntry:\n    fetch_all(s,'u','T',sleep=lambda x:None); raise SystemExit(1)\nexcept PermissionError: pass",
             _FAKE_SESSION + "\ns=S([R(500)]);\ntry:\n    fetch_all(s,'u','T',sleep=lambda x:None); raise SystemExit(1)\nexcept RuntimeError: pass",
             _FAKE_SESSION + "\ns=S([R(429)]*4+[R(200,{'items':[1]})]);\ntry:\n    fetch_all(s,'u','T',sleep=lambda x:None); raise SystemExit(1)\nexcept RuntimeError: pass",
             _FAKE_SESSION + "\ns=S([R(429)]*3+[R(200,{'items':[9]})]); assert fetch_all(s,'u','T',sleep=lambda x:None)==[9]"]))

_CONFLICT = '''<<<<<<< ours
def greet(name, punctuation="!"):
    return "Hello, " + name + punctuation
=======
def greet(name, shout=False):
    msg = "Hello, " + name + "."
    return msg.upper() if shout else msg
>>>>>>> theirs
'''
task("merge_conflict", "medium", "Resolve this git merge conflict so BOTH changes are kept: ours added a `punctuation` argument (default '!'), "
     "theirs added a `shout` flag that upper-cases the greeting. Defaults must keep each side's old behaviour as far as "
     "possible: greet('bo') returns 'Hello, bo!' ; greet('bo', shout=True) returns 'HELLO, BO!' ; greet('bo', punctuation='?') "
     "returns 'Hello, bo?'. Reply with only the resolved function in one python code block, no conflict markers.\n\n```python\n" + _CONFLICT + "```",
     g_code(["assert greet('bo') == 'Hello, bo!'", "assert greet('bo', shout=True) == 'HELLO, BO!'",
             "assert greet('bo', punctuation='?') == 'Hello, bo?'", "assert greet('bo', '?', True) == 'HELLO, BO?'"]))

# ---- hard
_CLIENT = '''class ApiError(Exception):
    pass


class Client:
    def __init__(self, transport, config):
        self.transport = transport
        self.config = config

    def request(self, method, path, **kw):
        status, body = self.transport(method, self.config.base_url + path, **kw)
        if status >= 400:
            raise ApiError("%s %s -> %s" % (method, path, status))
        return body
'''
_CFG = '''class Config:
    def __init__(self, base_url, retries=0, backoff=0.5):
        self.base_url = base_url
        self.retries = retries
        self.backoff = backoff
'''
_TASKS = '''def sync_alerts(client, ids):
    """Fetch each alert by id; return {id: body}."""
    return {i: client.request("GET", "/alerts/%s" % i) for i in ids}
'''
_T1 = {"client.py": _CLIENT, "config.py": _CFG, "tasks.py": _TASKS}
_HARD1 = ("import itertools\nclass T:\n    def __init__(self, script): self.s = list(script); self.n = 0\n"
          "    def __call__(self, m, u, **kw):\n        self.n += 1; r = self.s.pop(0)\n"
          "        if isinstance(r, Exception): raise r\n        return r\n")
task("retry_multifile", "hard", "Three modules are below. Add retry with exponential backoff to `Client.request`: retry when the transport raises "
     "ConnectionError or returns status >= 500 (never for 4xx), up to `config.retries` retries (so retries+1 attempts), "
     "sleeping config.backoff * 2**attempt seconds between attempts (attempt starts at 0), using an injectable `sleep` that "
     "`Client.__init__` accepts as an optional third argument defaulting to time.sleep. After the last attempt re-raise the "
     "ConnectionError, or raise ApiError for a 5xx. Keep every existing public signature working. `Config` needs no change "
     "except what you think necessary. Reply with the FULL content of each file you change, each in its own python code block "
     "whose first line is `# file: <name>.py`.\n\n"
     + "".join(f"```python\n# file: {n}\n{s}```\n\n" for n, s in _T1.items()),
     g_files(_T1, [
         _HARD1 + "\nfrom config import Config\nfrom client import Client\nw=[]; t=T([ConnectionError('x'),(500,{}),(200,{'ok':1})]); c=Client(t,Config('http://h',retries=3,backoff=1),w.append)\nassert c.request('GET','/a')=={'ok':1} and w==[1,2] and t.n==3",
         _HARD1 + "\nfrom config import Config\nfrom client import Client, ApiError\nw=[]; t=T([(404,{})]); c=Client(t,Config('h',retries=3),w.append)\ntry:\n    c.request('GET','/a'); raise SystemExit(1)\nexcept ApiError: pass\nassert t.n==1 and w==[]",
         _HARD1 + "\nfrom config import Config\nfrom client import Client\nw=[]; t=T([ConnectionError('a'),ConnectionError('b')]); c=Client(t,Config('h',retries=1,backoff=2),w.append)\ntry:\n    c.request('GET','/a'); raise SystemExit(1)\nexcept ConnectionError: pass\nassert t.n==2 and w==[2]",
         _HARD1 + "\nfrom config import Config\nfrom client import Client, ApiError\nw=[]; t=T([(503,{}),(503,{})]); c=Client(t,Config('h',retries=1,backoff=1),w.append)\ntry:\n    c.request('GET','/a'); raise SystemExit(1)\nexcept ApiError: pass\nassert t.n==2",
         _HARD1 + "\nfrom config import Config\nfrom client import Client\nt=T([(200,{'a':1})]); c=Client(t,Config('h'))\nassert c.request('GET','/a')=={'a':1}",
         _HARD1 + "\nfrom config import Config\nfrom client import Client\nfrom tasks import sync_alerts\nw=[]; t=T([(200,'A'),ConnectionError('x'),(200,'B')]); c=Client(t,Config('h',retries=2,backoff=1),w.append)\nassert sync_alerts(c,[1,2])=={1:'A',2:'B'}",
     ]))

_SLA_CAL = '''import datetime as dt


def is_business_day(d):
    return d.weekday() > 5


def next_business_start(d):
    d = d + dt.timedelta(days=1)
    d = d.replace(hour=9, minute=0, second=0, microsecond=0)
    while not is_business_day(d):
        d += dt.timedelta(days=1)
    return d
'''
_SLA = '''import datetime as dt
from calendars import is_business_day, next_business_start

START, END = 9, 17


def due(opened, hours):
    """Business hours (Mon-Fri 09:00-17:00) after `opened`; returns a datetime."""
    cur = opened
    if not is_business_day(cur) or cur.hour >= END:
        cur = next_business_start(cur)
    elif cur.hour < START:
        cur = cur.replace(hour=START, minute=0, second=0, microsecond=0)
    left = int(hours * 60)
    while True:
        end_of_day = cur.replace(hour=END, minute=0, second=0, microsecond=0)
        avail = int((end_of_day - cur).total_seconds() // 60)
        if left <= avail:
            return cur + dt.timedelta(minutes=left)
        left -= avail
        cur = next_business_start(cur)
'''
_T2 = {"calendars.py": _SLA_CAL, "sla.py": _SLA}
task("sla_bug", "hard", "SLA due times are wrong. This test fails: opened Friday 2026-12-18 16:00, 4 business hours -> expected Monday "
     "2026-12-21 12:00 but `due` returns a Saturday. There may be more than one defect, and the next-business-start logic "
     "must also work for a ticket opened at 08:30 or 17:00 on any weekday, and for a Saturday or Sunday opening. 0.5 hours = "
     "30 minutes must be honoured exactly. Fix the code. Reply with the FULL content of each file you change, each in its own "
     "python code block whose first line is `# file: <name>.py`.\n\n"
     + "".join(f"```python\n# file: {n}\n{s}```\n\n" for n, s in _T2.items()),
     g_files(_T2, [
         "import datetime as dt\nassert due(dt.datetime(2026,12,18,16),4)==dt.datetime(2026,12,21,12)",
         "import datetime as dt\nassert due(dt.datetime(2026,12,19,10),1)==dt.datetime(2026,12,21,10)",
         "import datetime as dt\nassert due(dt.datetime(2026,12,16,8,30),2)==dt.datetime(2026,12,16,11)",
         "import datetime as dt\nassert due(dt.datetime(2026,12,16,17),1)==dt.datetime(2026,12,17,10)",
         "import datetime as dt\nassert due(dt.datetime(2026,12,16,9),0.5)==dt.datetime(2026,12,16,9,30)",
         "import datetime as dt\nassert due(dt.datetime(2026,12,18,16,30),9)==dt.datetime(2026,12,22,9,30)",
         "import datetime as dt\nassert due(dt.datetime(2026,12,20,12),8)==dt.datetime(2026,12,21,17)",
     ]))

task("ttl_lru", "hard", "Implement class `TTLCache(capacity, ttl, clock)` (clock is a zero-arg callable returning seconds as a number). "
     "`set(k, v)`: store with expiry clock()+ttl; updating an existing key replaces value, refreshes expiry and recency. "
     "`get(k, default=None)`: returns the value if present and not expired (expired means clock() >= expiry; remove it); a hit "
     "marks the key most recently used but does NOT extend its expiry. When a `set` would exceed capacity, first drop all "
     "expired entries, and only if still full evict the least recently used. `len(cache)` counts only unexpired entries. "
     "`keys()` returns unexpired keys from least to most recently used. Reply with one python code block.",
     g_code(["t=[0]; c=TTLCache(2,10,lambda:t[0]); c.set('a',1); c.set('b',2); c.set('c',3); assert c.get('a') is None and c.get('b')==2 and c.get('c')==3",
             "t=[0]; c=TTLCache(2,10,lambda:t[0]); c.set('a',1); c.set('b',2); c.get('a'); c.set('c',3); assert c.get('b') is None and c.get('a')==1",
             "t=[0]; c=TTLCache(2,10,lambda:t[0]); c.set('a',1); t[0]=5; c.get('a'); t[0]=10; assert c.get('a') is None",
             "t=[0]; c=TTLCache(2,10,lambda:t[0]); c.set('a',1); t[0]=6; c.set('b',2); t[0]=11; c.set('c',3); assert c.get('b')==2 and c.get('c')==3 and len(c)==2",
             "t=[0]; c=TTLCache(2,10,lambda:t[0]); c.set('a',1); t[0]=5; c.set('a',9); t[0]=12; assert c.get('a')==9",
             "t=[0]; c=TTLCache(3,10,lambda:t[0]); c.set('a',1); c.set('b',2); c.set('c',3); c.get('a'); assert c.keys()==['b','c','a']",
             "t=[0]; c=TTLCache(3,10,lambda:t[0]); c.set('a',1); t[0]=6; c.set('b',2); t[0]=11; assert len(c)==1 and c.keys()==['b']"]))

task("cron_next", "hard", "Write `next_run(expr, after)` where `expr` is a 5-field cron string (minute hour day-of-month month day-of-week) and "
     "`after` is a datetime. Return the first datetime strictly after `after` (seconds zero) that matches. Support `*`, `*/n`, "
     "single numbers, comma lists and `a-b` ranges in each field; day-of-week is 0-6 with 0=Sunday. If both day-of-month and "
     "day-of-week are restricted (not `*`), a date matches when EITHER matches (classic cron). Do not use third-party libraries. "
     "Reply with one python code block.",
     g_code(["import datetime as dt\nD=dt.datetime\nassert next_run('*/15 * * * *', D(2026,12,19,10,7))==D(2026,12,19,10,15)",
             "import datetime as dt\nD=dt.datetime\nassert next_run('*/15 * * * *', D(2026,12,19,10,15))==D(2026,12,19,10,30)",
             "import datetime as dt\nD=dt.datetime\nassert next_run('30 9 * * 1-5', D(2026,12,18,9,30))==D(2026,12,21,9,30)",
             "import datetime as dt\nD=dt.datetime\nassert next_run('0 0 1 1 *', D(2026,12,19))==D(2027,1,1)",
             "import datetime as dt\nD=dt.datetime\nassert next_run('0 12 29 2 *', D(2026,1,1))==D(2028,2,29,12)",
             "import datetime as dt\nD=dt.datetime\nassert next_run('0 8 13 * 5', D(2026,12,19))==D(2026,12,25,8)",
             "import datetime as dt\nD=dt.datetime\nassert next_run('5,35 22-23 * * *', D(2026,12,19,22,40))==D(2026,12,19,23,5)",
             "import datetime as dt\nD=dt.datetime\nassert next_run('0 0 * * 0', D(2026,12,19))==D(2026,12,20)"]))


# ---------------------------------------------------------------- runner
def models_from(base, key):
    req = urllib.request.Request(base + "/models", headers={"Authorization": "Bearer " + key})
    ids = [m["id"] for m in json.load(urllib.request.urlopen(req, timeout=30))["data"]]
    skip = re.compile(r"bge|rerank|ocr|whisper|embed|/(eco|balanced|max)$")
    return [i for i in ids if not skip.search(i)]


def call(base, key, model, prompt, temp):
    body = json.dumps({"model": model, "max_tokens": 32000, "stream": True, "stream_options": {"include_usage": True},
                       "temperature": temp, "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(base + "/chat/completions", body, {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    t0, first, txt, toks = time.time(), None, "", None
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            d = json.loads(line[5:])
            if d.get("usage"):
                toks = d["usage"].get("completion_tokens")
            for c in d.get("choices", []):
                dl = c.get("delta", {})
                if (dl.get("content") or dl.get("reasoning_content")) and first is None:
                    first = time.time() - t0
                txt += dl.get("content") or ""
    return txt, time.time() - t0, first, toks


def bench(a, model):
    rows = []
    for t in TASKS:
        if a.only and t["id"] not in a.only:
            continue
        for rep in range(a.reps):
            try:
                txt, secs, ttft, toks = call(a.base, a.key, model, t["prompt"], a.temp)
                score = float(t["grade"](txt))
            except Exception as e:  # noqa: BLE001 - any failure becomes a scored ERROR row
                txt, secs, ttft, toks, score = f"ERROR {e}", 0, None, None, 0.0
            rows.append({"model": model, "task": t["id"], "band": t["band"], "rep": rep, "score": round(score, 3), "secs": round(secs, 1),
                             "ttft": round(ttft, 1) if ttft else None, "tokens": toks, "answer": txt})
            print(model, t["id"], rep, round(score, 2), round(secs, 1), flush=True)
    return rows


def report(path):
    with open(path) as fh:
        rows = json.load(fh)
    ms = sorted({r["model"] for r in rows})
    bands = ["easy", "medium", "hard"]

    def avg(xs):
        xs = list(xs)
        return sum(xs) / len(xs) if xs else 0
    print("| model | overall | easy | medium | hard | avg s | easy s | medium s | hard s | tokens/task | tok/s |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for m in ms:
        rs = [r for r in rows if r["model"] == m]
        tk = [r["tokens"] for r in rs if r["tokens"]]
        tps = sum(tk) / max(1, sum(r["secs"] for r in rs if r["tokens"]))
        cells = [f"{avg(r['score'] for r in rs):.0%}"] + [f"{avg(r['score'] for r in rs if r['band'] == b):.0%}" for b in bands]
        cells += [f"{avg(r['secs'] for r in rs):.1f}"] + [f"{avg(r['secs'] for r in rs if r['band'] == b):.1f}" for b in bands]
        print(f"| {m} | " + " | ".join(cells) + f" | {avg(tk):.0f} | {tps:.0f} |")
    print("\nper task (mean score):\n")
    ts = [t["id"] for t in TASKS if any(r["task"] == t["id"] for r in rows)]
    print("| task | " + " | ".join(ms) + " |\n|---|" + "---|" * len(ms))
    for t in ts:
        print(f"| {t} | " + " | ".join(f"{avg(r['score'] for r in rows if r['model'] == m and r['task'] == t):.0%}" for m in ms) + " |")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run")
    r.add_argument("out")
    r.add_argument("--models", default="")
    r.add_argument("--reps", type=int, default=2)
    r.add_argument("--only", default="")
    r.add_argument("--temp", type=float, default=0.6)
    r.add_argument("--base", default=os.environ.get("FRANK_BASE_URL", "").rstrip("/"))
    r.add_argument("--key", default=os.environ.get("FRANK_API_KEY", ""))
    g = sp.add_parser("regrade", help="re-score saved answers after a grader fix")
    g.add_argument("out")
    q = sp.add_parser("report")
    q.add_argument("out")
    a = ap.parse_args()
    if a.cmd == "regrade":
        with open(a.out) as fh:
            rows = json.load(fh)
        by = {t["id"]: t["grade"] for t in TASKS}
        for r in rows:
            r["score"] = round(float(by[r["task"]](r["answer"])), 3) if r["answer"].strip() else 0.0
        with open(a.out, "w") as fh:
            json.dump(rows, fh, indent=1)
        report(a.out)
        sys.exit()
    if a.cmd == "report":
        report(a.out)
        sys.exit()
    a.only = [x for x in a.only.split(",") if x]
    ms = [m for m in a.models.split(",") if m] or models_from(a.base, a.key)
    with ThreadPoolExecutor(len(ms)) as ex:
        res = [x for rows in ex.map(lambda m: bench(a, m), ms) for x in rows]
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=1)
    report(a.out)
