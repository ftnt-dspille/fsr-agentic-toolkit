"""Open a placed widget in the real platform UI, headless, and report what a person would see.

Needs the optional ``render`` extra (``pip install 'fsr-agentic-toolkit[render]'`` then
``playwright install chromium``) and a username/password connection: the browser logs in like a user.

What comes back: the tile's visible text, a screenshot path, and every console error or warning and
failed request on the page, each marked ``from_widget`` when it traces to this widget. The browser's
own initiator stack cannot show that: AngularJS queues an ``$http`` call and sends it from a later
digest, so the widget's frame is gone. So an init script decorates ``$http`` before the app boots and
records each call's synchronous stack; a response is the widget's when the call that made it ran
through a script under ``/widgets/installed/<name>-``.
"""

from __future__ import annotations

import contextlib
import re
import tempfile
import time
from pathlib import Path
from typing import Any

_LOGIN_TIMEOUT = 60_000

# Runs before any page script. When the platform creates its `cybersponse` module, add a `$http`
# decorator that records {url, method, stack} for every call, including the shorthand methods (they
# close over the inner $http, so each one is wrapped too).
_HTTP_TRACE = r"""(() => {
  const trace = window.__widgetHttpTrace = [];
  const rec = (url, method) => { try { trace.push({url: String(url || ''), method: String(method || 'GET').toUpperCase(),
                                                   stack: new Error().stack || ''}); } catch (e) {} };
  const decorate = ($provide) => $provide.decorator('$http', ['$delegate', ($d) => {
    const w = function (cfg) { rec(cfg && cfg.url, cfg && cfg.method); return $d.apply(this, arguments); };
    Object.keys($d).forEach((k) => { w[k] = $d[k]; });
    ['get', 'delete', 'head', 'jsonp', 'post', 'put', 'patch'].forEach((k) => {
      if (typeof $d[k] === 'function') w[k] = function (url) { rec(url, k); return $d[k].apply(this, arguments); };
    });
    return w;
  }]);
  const hookModule = (ng) => {
    let mod;
    Object.defineProperty(ng, 'module', { configurable: true, get() { return mod; }, set(fn) {
      mod = function (name, requires) {
        const m = fn.apply(this, arguments);
        if (name === 'cybersponse' && requires && !m.__widgetTrace) { m.__widgetTrace = true; m.config(['$provide', decorate]); }
        return m;
      };
    } });
  };
  let ng;
  Object.defineProperty(window, 'angular', { configurable: true, get() { return ng; },
    set(v) { ng = v; if (v && typeof v === 'object') hookModule(v); } });
})();"""


def find_placement(client, name: str, dashboard: str | None = None) -> dict[str, Any] | None:
    """The first dashboard tile whose type is ``<name>-<version>``: {dashboard, uuid, wid, version}."""
    body = client.get("/api/3/dashboard", params={"$limit": 500})
    members = body.get("hydra:member", []) if isinstance(body, dict) else []
    prefix = f"{name}-"

    def walk(rows):
        for row in rows or []:
            for col in row.get("columns") or []:
                for w in col.get("widgets") or []:
                    yield w
                    yield from walk((w.get("config") or {}).get("rows"))

    for d in members:
        if dashboard and dashboard not in (d.get("displayName"), d.get("uuid")):
            continue
        for w in walk((d.get("config") or {}).get("rows")):
            t = str(w.get("type") or "")
            if t.startswith(prefix) and re.fullmatch(r"\d+\.\d+\.\d+", t[len(prefix):]):
                return {"dashboard": d.get("displayName"), "uuid": d.get("uuid"),
                        "wid": (w.get("config") or {}).get("wid"), "version": t[len(prefix):]}
    return None


def _call_stack(trace: list[dict[str, Any]], url: str, method: str) -> list[str]:
    """The recorded $http call stack for a request: same method, and the call's URL is the request's tail."""
    path = re.sub(r"^https?://[^/]+", "", url)
    for t in trace:
        if t.get("method") == method and t.get("url") and path.endswith(re.sub(r"^https?://[^/]+", "", t["url"])):
            return [t.get("stack") or ""]
    return []


def classify(events: list[dict[str, Any]], widget_path: str) -> list[dict[str, Any]]:
    """Mark each event ``from_widget``: its URL, source or recorded call stack is under the widget's folder."""
    out = []
    for e in events:
        where = [e.get("url") or "", e.get("source") or "", *(e.get("stack") or [])]
        mine = any(widget_path in u for u in where) or widget_path in (e.get("text") or "")
        out.append({k: v for k, v in {**e, "from_widget": mine}.items() if k != "stack"})
    # The browser also logs each failed response as "Failed to load resource: ... status of N": that line
    # belongs to whoever made the request, so it follows the matching http event.
    mine_status = {e.get("status") for e in out if e["kind"] == "http" and e["from_widget"]}
    for e in out:
        m = re.search(r"Failed to load resource: .*status of (\d+)", e.get("text") or "")
        if m and int(m.group(1)) in mine_status:
            e["from_widget"] = True
    # A request the page cancels while navigating (net::ERR_ABORTED) is not a defect.
    return [e for e in out if not (e["kind"] == "requestfailed" and "ERR_ABORTED" in (e.get("text") or ""))]


def _login(page, origin: str, user: str, password: str) -> None:
    page.goto(f"{origin}/login", wait_until="domcontentloaded", timeout=_LOGIN_TIMEOUT)
    page.wait_for_selector("#login_password", timeout=_LOGIN_TIMEOUT)
    # A plain fill can land before AngularJS binds the form: set the value and fire input/change.
    for sel, val in (("#username", user), ("#login_password", password)):
        page.eval_on_selector(sel, """(el, v) => { el.value = v;
            el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); }""", val)
    page.wait_for_function("() => { const b = document.querySelector('#login_button'); return b && !b.disabled; }",
                           timeout=15_000)
    page.click("#login_button")
    # The EULA button is in the DOM, hidden, on every login; click it only when it is shown.
    eula_shown = "(() => { const e = document.querySelector('#accept-eula'); return !!e && e.offsetParent !== null; })()"
    page.wait_for_function(f"() => !/\\/login(\\b|$)/.test(location.pathname) || {eula_shown}", timeout=_LOGIN_TIMEOUT)
    if page.evaluate(f"() => {eula_shown}"):
        page.locator("#accept-eula").first.click()
        page.wait_for_function("() => !/\\/login(\\b|$)/.test(location.pathname)", timeout=_LOGIN_TIMEOUT)


def _open_dashboard(page, origin: str, name: str) -> None:
    page.goto(f"{origin}/", wait_until="domcontentloaded", timeout=_LOGIN_TIMEOUT)
    toggle = ".multiple-page-options a.dropdown-toggle"
    page.locator(toggle).first.wait_for(state="visible", timeout=_LOGIN_TIMEOUT)
    current = (page.locator(toggle).first.inner_text() or "").split("\n")[0].strip()
    if current == name:
        return
    page.locator(toggle).first.click()
    page.locator(".multiple-page-options .dropdown-menu").first.wait_for(state="visible", timeout=10_000)
    picked = page.evaluate("""(n) => { const m = document.querySelector('.multiple-page-options .dropdown-menu');
        const a = m && Array.from(m.querySelectorAll('a')).find(x => (x.innerText.split('\\n')[0] || '').trim() === n);
        if (a) { a.click(); return true; } return false; }""", name)
    if not picked:
        raise ValueError(f"no dashboard named {name!r} in the picker")


def render_widget(client, name: str, *, dashboard: str | None = None, width: int = 1440,
                  settle: float = 4.0, out_dir: str | None = None) -> dict[str, Any]:
    """Open the dashboard that holds ``name``, wait for it to settle, and report what the page shows."""
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeout
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"rendered": False, "problem": "rendering needs the optional extra: pip install "
                "'fsr-agentic-toolkit[render]' && playwright install chromium"}
    user, password = getattr(client.auth, "username", None), getattr(client.auth, "password", None)
    if not (user and password):
        return {"rendered": False, "problem": "rendering logs in like a person, so the connection needs a "
                "username and password (an API key cannot open the UI)"}
    place = find_placement(client, name, dashboard)
    if place is None:
        return {"rendered": False, "problem": f"{name} is not on any dashboard"
                + (f" named {dashboard!r}" if dashboard else "") + "; place it first with place_widget"}
    origin = str(client.base_url).rstrip("/")
    events: list[dict[str, Any]] = []
    shot = Path(out_dir or tempfile.mkdtemp(prefix="widget-render-")) / f"{name}-{place['version']}.png"

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            ctx = browser.new_context(ignore_https_errors=True, viewport={"width": width, "height": 900})
            ctx.add_init_script(_HTTP_TRACE)
            page = ctx.new_page()
            _login(page, origin, user, password)

            def on_console(m):
                if m.type in ("error", "warning"):
                    events.append({"kind": f"console.{m.type}", "text": m.text[:400],
                                   "source": (m.location or {}).get("url", "")})

            def on_response(r):
                if r.status >= 400:
                    req = r.request
                    events.append({"kind": "http", "status": r.status, "method": req.method, "url": r.url[:300],
                                   "body": (req.post_data or "")[:400]})

            page.on("console", on_console)
            page.on("pageerror", lambda e: events.append({"kind": "pageerror", "text": str(e)[:400]}))
            page.on("requestfailed", lambda r: events.append({"kind": "requestfailed", "url": r.url[:300],
                                                              "method": r.method, "text": r.failure or ""}))
            page.on("response", on_response)
            _open_dashboard(page, origin, place["dashboard"])
            with contextlib.suppress(PlaywrightTimeout):  # a live poll never idles; the settle wait still applies
                page.wait_for_load_state("networkidle", timeout=20_000)
            time.sleep(settle)
            text = page.evaluate("() => document.body.innerText") or ""
            trace = page.evaluate("() => window.__widgetHttpTrace || []") or []
            loaded = page.evaluate(
                "(p) => Array.from(new Set(performance.getEntriesByType('resource').map(e => e.name)"
                ".filter(n => n.includes(p)).map(n => n.split(p)[1].split('/')[0])))", f"/widgets/installed/{name}-")
            page.screenshot(path=str(shot), full_page=True)
        finally:
            browser.close()

    for e in events:
        if e["kind"] in ("http", "requestfailed"):
            e["stack"] = _call_stack(trace, e["url"], e.get("method") or "GET")
    tagged = classify(events, f"/widgets/installed/{name}-")
    mine = [e for e in tagged if e["from_widget"]]
    body = text.split("Remove Dashboard")[-1].strip()
    return {
        "rendered": True,
        "dashboard": place["dashboard"], "version": place["version"], "wid": place["wid"],
        "screenshot": str(shot),
        "page_text": body[:3000],
        "widget_problems": mine,
        "other_problems": [e for e in tagged if not e["from_widget"]][:20],
        "http_calls_traced": len(trace),
        "versions_loaded": sorted(loaded),
        "ok": not any(e["kind"] in ("pageerror", "requestfailed", "http", "console.error") for e in mine),
        "note": "page_text is the whole dashboard; read the screenshot to judge the tile itself"
                + ("" if not loaded or loaded == [place["version"]] else
                   f". The tile pins {place['version']} but the page loaded the code of {sorted(loaded)}: "
                   "the platform runs the newest installed version's scripts, so test that one"),
    }
