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


# WCAG 2 contrast for the text a person reads. A dark theme with a light-background section (a panel,
# a card, a fixed colour) shows pale text on white: the widget passes every test and is unreadable. The
# page reads each visible text element's computed colour and the background layers behind it (nearest
# first, the transparent ones dropped); the Python side composites them and judges the ratio.
_TEXT_CONTRAST_JS = r"""(sel) => {
  const root = Array.from(document.querySelectorAll(sel)).find((el) => el.getClientRects().length > 0);
  if (!root) return null;
  const rgba = (s) => {
    const m = /rgba?\(([^)]+)\)/.exec(s || '');
    if (!m) return null;
    const p = m[1].split(/[\s,\/]+/).filter(Boolean).map(Number);
    return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
  };
  const layers = (el) => {
    const out = [];
    for (let e = el; e; e = e.parentElement) {
      const c = rgba(getComputedStyle(e).backgroundColor);
      if (c && c[3] > 0) out.push(c);
      if (c && c[3] >= 1) break;
    }
    return out;
  };
  const shown = (el) => {
    const cs = getComputedStyle(el);
    return el.getClientRects().length > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && !el.disabled;
  };
  const rows = [];
  for (const el of [root, ...root.querySelectorAll('*')]) {
    const isField = el.matches && el.matches('input:not([type=hidden]), select, textarea');
    const own = Array.from(el.childNodes).filter((n) => n.nodeType === 3)
      .map((n) => n.textContent.trim()).filter(Boolean).join(' ');
    if (!own && !isField) continue;
    if (!shown(el)) continue;
    const fg = rgba(getComputedStyle(el).color);
    if (!fg) continue;
    rows.push({ text: (own || el.value || el.tagName).slice(0, 60), tag: el.tagName.toLowerCase(),
                cls: (el.getAttribute('class') || '').slice(0, 80), fg, layers: layers(el) });
  }
  return { rows };
}"""


def _blend(top: list[float], below: tuple[float, float, float]) -> tuple[float, float, float]:
    a = top[3] if len(top) > 3 else 1.0
    return tuple(top[i] * a + below[i] * (1 - a) for i in range(3))  # type: ignore[return-value]


def _luminance(rgb: tuple[float, float, float]) -> float:
    def lin(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
    """The WCAG 2 contrast ratio of two opaque colours, 1 (none) to 21 (black on white)."""
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _rgb_text(c: tuple[float, float, float]) -> str:
    r, g, b = (round(x) for x in c)
    return f"rgb({r}, {g}, {b})"


def judge_contrast(rows: list[dict[str, Any]], *, threshold: float = 3.0, keep: int = 8) -> dict[str, Any]:
    """Judge the rows _TEXT_CONTRAST_JS read: the text's colour over the composited background behind it.

    The canvas behind everything is white (the browser default) when no element paints one. A text
    element below ``threshold`` (3:1, the WCAG floor for large text) is a failing element; the worst
    ``keep`` are reported with their colours so the author can find the section that paints them.
    """
    failing: list[dict[str, Any]] = []
    for r in rows or []:
        bg: tuple[float, float, float] = (255.0, 255.0, 255.0)
        for layer in reversed(r.get("layers") or []):
            bg = _blend(layer, bg)
        fg = _blend(r["fg"], bg)
        ratio = contrast_ratio(fg, bg)
        if ratio < threshold:
            failing.append({"text": str(r.get("text") or "")[:60], "tag": r.get("tag"), "class": str(r.get("cls") or "")[:80],
                            "ratio": round(ratio, 2), "text_color": _rgb_text(fg), "background": _rgb_text(bg)})
    failing.sort(key=lambda f: f["ratio"])
    return {"checked": len(rows or []), "failing": len(failing), "low": failing[:keep]}


def _text_contrast(page, selector: str) -> dict[str, Any]:
    """The contrast judge over one element of the page (the tile, or the settings modal)."""
    got = page.evaluate(_TEXT_CONTRAST_JS, selector)
    if not got:
        return {"checked": 0, "failing": 0, "low": [], "note": f"{selector} is not visible"}
    return judge_contrast(got.get("rows") or [])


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


# The smallest element whose Angular scope carries this tile's config.wid: the tile alone, for a screenshot.
_MARK_TILE = """(wid) => {
  // A tile's own elements carry config.wid in their scope; its .widget-placement wrapper is an isolated
  // scope that does not. So look inside each placement and mark the placement.
  // Walk a few $parent levels too: a widget that wraps its body in its own child scopes (cardView's card list)
  // carries config only on an ancestor scope, and its first 40 divs may all be such children.
  const mine = (el) => { try { let sc = window.angular.element(el).scope();
    // A widget that sets its own scope.config (cardView) keeps the tile's wid only on scope.widget.config.
    for (let i = 0; sc && i < 6; i++, sc = sc.$parent) {
      if ((sc.config && sc.config.wid === wid) || (sc.widget && sc.widget.config && sc.widget.config.wid === wid)) return true; }
    return false; } catch (e) { return false; } };
  const box = Array.from(document.querySelectorAll('.widget-placement'))
    .filter((pl) => Array.from(pl.querySelectorAll('*')).slice(0, 400).some(mine))
    .sort((a, b) => a.getBoundingClientRect().height - b.getBoundingClientRect().height)[0];
  if (!box) return false;
  box.setAttribute('data-render-tile', wid); return true;
}"""

# Each control in the settings form with its label and what it holds now (a select's chosen option,
# not its whole list), plus the filter rows the builder shows.
_FORM_VALUES = """(m) => {
  const out = [];
  m.querySelectorAll('input, select, textarea').forEach((el) => {
    if (el.type === 'hidden' || el.offsetParent === null) return;
    const g = el.closest('.form-group') || el.parentElement;
    const lab = (g && g.querySelector('label') ? g.querySelector('label').innerText : el.name || el.id || '').trim();
    let v = el.tagName === 'SELECT' ? (el.selectedIndex >= 0 ? el.options[el.selectedIndex].text : '')
          : (el.type === 'checkbox' ? String(el.checked) : el.value);
    out.push({label: lab.slice(0, 60), value: String(v || '').slice(0, 80),
              options: el.tagName === 'SELECT' ? el.options.length : undefined});
  });
  return out.slice(0, 25);
}"""


def _open_dashboard_menu(page, entry: str) -> None:
    toggle = "ul.button-navbar a.dropdown-toggle:has(span.icon-dashboard-settings)"
    shown = """(e) => Array.from(document.querySelectorAll('.dropdown-menu a'))
        .some((a) => a.offsetParent !== null && a.innerText.trim() === e)"""
    for _ in range(4):  # the menu opens late on a slow box: click the toggle again until the entry shows
        page.locator(toggle).first.click()
        page.wait_for_timeout(500)
        if page.evaluate(shown, entry):
            break
    if not page.evaluate("""(e) => { const a = Array.from(document.querySelectorAll('.dropdown-menu a'))
        .find((x) => x.offsetParent !== null && x.innerText.trim() === e); if (a) { a.click(); return true; } return false; }""", entry):
        raise RuntimeError(f"no {entry!r} entry in the dashboard menu")


def _shoot_settings(page, wid: str, path: Path) -> dict[str, Any]:
    """Open the tile's settings in dashboard edit mode, capture them, then close and revert: nothing saved."""
    _open_dashboard_menu(page, "Edit Dashboard")
    page.locator("#save-view-template").first.wait_for(state="visible", timeout=30_000)
    btn = page.locator(f"#edit-widget-{wid}")
    btn.first.wait_for(state="attached", timeout=20_000)
    btn.first.evaluate("(b) => b.click()")
    modal = page.locator(".modal-content").first
    modal.wait_for(state="visible", timeout=20_000)
    time.sleep(2.5)  # field lists load from metadata after the modal opens
    legibility = _text_contrast(page, ".modal-content")
    modal.screenshot(path=str(path))
    title = (modal.locator(".modal-title, .modal-header").first.inner_text() if modal.locator(".modal-title, .modal-header").count() else "")
    fields = modal.evaluate(_FORM_VALUES)
    closer = page.locator(".modal-content button").filter(has_text=re.compile(r"^\s*(Close|Cancel)\s*$"))
    if closer.count():
        closer.first.click()
    else:
        page.keyboard.press("Escape")
    modal.wait_for(state="hidden", timeout=15_000)
    revert = page.locator("#revert-view-template")
    if revert.count() and revert.first.is_visible():
        revert.first.click()
    return {"settings_screenshot": str(path), "settings_title": title.strip()[:80], "settings_fields": fields,
            "settings_legibility": legibility}


def render_widget(client, name: str, *, dashboard: str | None = None, width: int = 1440,
                  settle: float = 4.0, out_dir: str | None = None, edit: bool = False) -> dict[str, Any]:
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
    folder = Path(out_dir or tempfile.mkdtemp(prefix="widget-render-"))
    shot = folder / f"{name}-{place['version']}-page.png"
    tile_shot = folder / f"{name}-{place['version']}-view.png"
    extra: dict[str, Any] = {}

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
            if place["wid"] and page.evaluate(_MARK_TILE, place["wid"]):
                extra["tile_legibility"] = _text_contrast(page, f'[data-render-tile="{place["wid"]}"]')
                page.locator(f'[data-render-tile="{place["wid"]}"]').first.screenshot(path=str(tile_shot))
                extra["view_screenshot"] = str(tile_shot)
            else:
                extra["view_screenshot"] = None
                extra["view_note"] = "could not find the tile on the page; read the page screenshot"
            if edit and place["wid"]:
                try:
                    extra.update(_shoot_settings(page, place["wid"], folder / f"{name}-{place['version']}-settings.png"))
                except Exception as exc:  # noqa: BLE001 - report it, keep what was already captured
                    extra["settings_problem"] = f"could not open the widget's settings: {exc}"[:300]
        finally:
            browser.close()

    for e in events:
        if e["kind"] in ("http", "requestfailed"):
            e["stack"] = _call_stack(trace, e["url"], e.get("method") or "GET")
    tagged = classify(events, f"/widgets/installed/{name}-")
    mine = [e for e in tagged if e["from_widget"]]
    body = text.split("Remove Dashboard")[-1].strip()
    # Text a person cannot read is a failure too: the offending elements, from the tile and the settings form.
    illegible = []
    for where, judged in (("tile", extra.get("tile_legibility")),
                          ("settings", extra.get("settings_legibility"))):
        for low in (judged or {}).get("low") or []:
            illegible.append({"where": where, **low})
    legibility_failing = sum((extra.get(k) or {}).get("failing", 0) for k in ("tile_legibility", "settings_legibility"))
    return {
        "rendered": True,
        "dashboard": place["dashboard"], "version": place["version"], "wid": place["wid"],
        "screenshot": str(shot),
        **extra,
        "page_text": body[:900],
        "widget_problems": [{k: (v[:300] if isinstance(v, str) else v) for k, v in e.items()} for e in mine][:6],
        # Other widgets' errors are context, not this widget's defects: a count and a short sample.
        "other_problems": len([e for e in tagged if not e["from_widget"]]),
        "other_sample": [f"{e['kind']} {e.get('status') or ''} {(e.get('url') or e.get('text') or '')[:90]}".strip()
                         for e in tagged if not e["from_widget"]][:4],
        "http_calls_traced": len(trace),
        "versions_loaded": sorted(loaded),
        "legibility_failing": legibility_failing,
        "illegible_text": illegible[:8],
        "ok": not any(e["kind"] in ("pageerror", "requestfailed", "http", "console.error") for e in mine)
              and not legibility_failing,
        "note": "page_text is the whole dashboard. Look at view_screenshot (the tile) and, with edit, "
                "settings_screenshot (its settings form, opened and closed without saving)"
                + ("" if not legibility_failing else
                   f". {legibility_failing} text element(s) are below 3:1 contrast in the tile or settings form "
                   "(illegible_text names them): a light section in the dark theme. Use the form classes and no fixed colours")
                + ("" if not loaded or loaded == [place["version"]] else
                   f". The tile pins {place['version']} but the page loaded the code of {sorted(loaded)}: "
                   "the platform runs the newest installed version's scripts, so test that one"),
    }
