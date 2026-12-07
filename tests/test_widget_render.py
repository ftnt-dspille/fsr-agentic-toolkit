"""verify_widget render=true: attribution of page errors to the widget, and its honest refusals."""
import sys
from types import SimpleNamespace

import pytest

from fsr_agentic_toolkit.widget_render import _call_stack, classify, find_placement, render_widget

W = "/widgets/installed/topValuesTable-"
MINE = "Error\n    at load (https://box/widgets/installed/topValuesTable-1.0.2/view.controller.js:40:9)"
THEIRS = "Error\n    at x (https://box/widgets/installed/systemOverview-1.0.0/view.controller.js:25:1)"
TRACE = [{"url": "/api/query/alerts?$limit=5000", "method": "POST", "stack": MINE},
         {"url": "/api/3/roles", "method": "GET", "stack": THEIRS}]


def test_a_failing_request_is_the_widgets_when_the_http_call_that_made_it_ran_through_its_script():
    events = [{"kind": "http", "status": 400, "method": "POST", "url": "https://box/api/query/alerts?$limit=5000",
               "stack": _call_stack(TRACE, "https://box/api/query/alerts?$limit=5000", "POST")},
              {"kind": "http", "status": 403, "method": "GET", "url": "https://box/api/3/roles",
               "stack": _call_stack(TRACE, "https://box/api/3/roles", "GET")},
              {"kind": "http", "status": 500, "method": "GET", "url": "https://box/api/3/alerts",
               "stack": _call_stack(TRACE, "https://box/api/3/alerts", "GET")}]
    assert [e["from_widget"] for e in classify(events, W)] == [True, False, False]


def test_the_method_must_match_too():
    assert _call_stack(TRACE, "https://box/api/query/alerts?$limit=5000", "GET") == []


def test_console_lines_follow_their_source_and_the_browsers_failed_load_line_follows_the_request():
    events = [{"kind": "http", "status": 400, "method": "POST", "url": "u", "stack": [MINE]},
              {"kind": "console.error", "text": "Failed to load resource: the server responded with a status of 400 (Bad Request)"},
              {"kind": "console.error", "text": "TypeError at x", "source": "https://box/widgets/installed/systemOverview-1.0.0/v.js"},
              {"kind": "console.warning", "text": 'The topValuesTable file for the "en" language', "source": f"https://box{W}1.0.2/x.js"},
              {"kind": "requestfailed", "url": "https://box/api/3/x", "text": "net::ERR_ABORTED"}]
    out = classify(events, W)
    assert [e["from_widget"] for e in out] == [True, True, False, True]  # the aborted navigation request is dropped


class _Box:
    def __init__(self, dashboards, auth=None):
        self.dashboards, self.auth, self.base_url = dashboards, auth or SimpleNamespace(username="u", password="p"), "https://box"

    def get(self, path, params=None):
        return {"hydra:member": self.dashboards}


def _dash(name, uuid, tile_type, wid="w1", nested=False):
    tile = {"type": tile_type, "config": {"wid": wid}}
    if nested:
        tile = {"type": "tabs", "config": {"wid": "t", "rows": [{"columns": [{"widgets": [tile]}]}]}}
    return {"displayName": name, "uuid": uuid, "config": {"rows": [{"columns": [{"widgets": [tile]}]}]}}


def test_find_placement_matches_the_exact_widget_name_and_reads_nested_tiles():
    box = _Box([_dash("A", "u1", "topValuesTableV2-1.0.0"), _dash("B", "u2", "topValuesTable-1.0.3", wid="w9", nested=True)])
    assert find_placement(box, "topValuesTable") == {"dashboard": "B", "uuid": "u2", "wid": "w9", "version": "1.0.3"}
    assert find_placement(box, "topValuesTable", dashboard="A") is None


def test_render_refuses_honestly_without_the_extra_an_api_key_or_a_placement(monkeypatch):
    pytest.importorskip("playwright.sync_api")
    assert "place it first" in render_widget(_Box([]), "topValuesTable")["problem"]
    key_only = _Box([_dash("B", "u2", "topValuesTable-1.0.0")], auth=SimpleNamespace(api_key="k"))
    assert "username and password" in render_widget(key_only, "topValuesTable")["problem"]


def test_render_without_the_extra_says_how_to_install_it(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    out = render_widget(_Box([_dash("B", "u2", "topValuesTable-1.0.0")]), "topValuesTable")
    assert out["rendered"] is False and "render" in out["problem"] and "playwright install chromium" in out["problem"]


def test_verify_widget_with_render_fails_when_the_page_shows_a_widget_error(monkeypatch):
    import fsr_agentic_toolkit.widget_render as wr
    from fsr_agentic_toolkit.widget_tools import _h_verify_widget

    monkeypatch.setattr(wr, "render_widget", lambda c, n, **kw: {"rendered": True, "ok": False, "widget_problems": [{"kind": "http"}]})
    rec = SimpleNamespace(name="w", version="1.0.0", title="W", installed=True, draft=False, metadata={})
    out = _h_verify_widget(SimpleNamespace(widgets=SimpleNamespace(list=lambda name=None: [rec])), name="w", render=True)
    assert out["ok"] is False and "render.widget_problems" in out["problems"][-1]
    assert _h_verify_widget(SimpleNamespace(widgets=SimpleNamespace(list=lambda name=None: [rec])), name="w")["ok"] is True


# ----------------------------------------------------------------------------- legibility (WCAG contrast)

def test_contrast_ratio_is_the_wcag_ratio_of_two_colours():
    from fsr_agentic_toolkit.widget_render import contrast_ratio
    assert round(contrast_ratio((0, 0, 0), (255, 255, 255)), 2) == 21.0
    assert contrast_ratio((119, 119, 119), (119, 119, 119)) == pytest.approx(1.0)


def test_the_judge_composites_the_layers_behind_text_and_flags_pale_text_on_a_light_panel():
    from fsr_agentic_toolkit.widget_render import judge_contrast
    pale = (200, 200, 200, 1)
    light_panel = (250, 250, 250, 1)
    dark_modal = (10, 14, 30, 1)
    rows = [
        {"text": "Module", "fg": pale, "layers": [light_panel, dark_modal]},      # the panel paints over the modal
        {"text": "Title", "fg": (240, 240, 240, 1), "layers": [dark_modal]},      # pale text on the dark modal
        {"text": "Faint", "fg": (0, 0, 0, 0.1), "layers": [dark_modal]},          # 10% black on dark, blends to dark
    ]
    out = judge_contrast(rows)
    assert out["checked"] == 3 and out["failing"] == 2
    assert {f["text"] for f in out["low"]} == {"Module", "Faint"}
    module = next(f for f in out["low"] if f["text"] == "Module")
    assert module["ratio"] < 3.0 and module["background"] == "rgb(250, 250, 250)"  # the panel, not the modal behind it


def test_no_offenders_when_text_contrasts_with_its_background():
    from fsr_agentic_toolkit.widget_render import judge_contrast
    rows = [{"text": "9", "fg": (255, 255, 255, 1), "layers": [(10, 14, 30, 1)]}, {"text": "n", "fg": (0, 0, 0, 1), "layers": []}]
    assert judge_contrast(rows) == {"checked": 2, "failing": 0, "low": []}


def test_the_browser_judge_reads_a_light_panel_in_a_dark_modal_and_passes_clean_markup():
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    from fsr_agentic_toolkit.widget_render import _TEXT_CONTRAST_JS, judge_contrast

    bad = ('<div class="modal-content" style="background:#0a0e1e;color:#e6e9f2">'
           '<div class="panel" style="background:#fafafa"><label style="color:#d0d4e0">Module</label></div></div>')
    good = ('<div class="modal-content" style="background:#0a0e1e;color:#e6e9f2">'
            '<div style="border:1px solid rgba(128,128,128,.35)"><label>Module</label></div></div>')
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            results = {}
            for name, html in (("bad", bad), ("good", good)):
                page.set_content(f"<body style='background:#0a0e1e'>{html}</body>")
                results[name] = judge_contrast(page.evaluate(_TEXT_CONTRAST_JS, ".modal-content")["rows"])
            browser.close()
    except Exception as exc:  # noqa: BLE001 - no chromium on this machine: the pure judge tests above still stand
        pytest.skip(f"chromium is not available: {exc}")
    assert results["bad"]["failing"] >= 1 and any(f["text"] == "Module" for f in results["bad"]["low"])
    assert results["good"]["failing"] == 0 and results["good"]["checked"] >= 1


def test_verify_widget_reports_illegible_text_as_a_failure(monkeypatch):
    import fsr_agentic_toolkit.widget_render as wr
    from fsr_agentic_toolkit.widget_tools import _h_verify_widget

    shown = {"rendered": True, "ok": False, "legibility_failing": 2, "illegible_text": [{"where": "settings", "text": "Module"}]}
    monkeypatch.setattr(wr, "render_widget", lambda c, n, **kw: shown)
    rec = SimpleNamespace(name="w", version="1.0.0", title="W", installed=True, draft=False, metadata={})
    out = _h_verify_widget(SimpleNamespace(widgets=SimpleNamespace(list=lambda name=None: [rec])), name="w", render=True)
    assert out["ok"] is False and "below 3:1 contrast" in out["problems"][-1]
    assert not any("failing request" in p for p in out["problems"])
