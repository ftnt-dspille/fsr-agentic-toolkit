"""Offline widget quality: a linter and a scaffold, pure Python, no Node and no appliance.

An agent that ships a widget through the toolkit has none of the widget devkit's tooling, so
the checks that stop a broken widget live here. ``lint_widget_dir`` is what ``lint_widget``
runs, and ``deploy_widget`` refuses to upload anything that has an error. ``scaffold_widget_dir``
writes a widget that already follows the platform's patterns and passes the linter.

The rules are each a real failure that reached a box: lint-clean, unit-green, and wrong there.
"""
from __future__ import annotations

import json
import re
import tarfile
import tempfile
from pathlib import Path
from typing import Any

from .widget_rules import BY_ID

PAGE_LABELS = ("View Panel", "Dashboard", "Reports", "Listing", "Add Form")
REQUIRED_FILES = ("info.json", "view.html", "view.controller.js", "edit.html", "edit.controller.js")
NAME_RE = re.compile(r"^[a-z][A-Za-z0-9]*$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")

_CONTROLLER_RE = re.compile(r"\.controller\(\s*['\"]([^'\"]+)['\"]")
_INJECT_ARRAY_RE = re.compile(r"\.\$inject\s*=\s*\[([^\]]*)\]")
_DASHES = re.compile("[–—]")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
# Any call to define() in an asset dies in the platform's RequireJS shell ("mismatched anonymous
# define"), whatever guard wraps it: a UMD wrapper's AMD branch included.
_DEFINE_CALL = re.compile(r"(?<![\w$.])define\s*\(")
# `config` as the injected local: not after a dot, so `$scope.config` does not count.
_INJECTED = r"(?<![.\w$])config\b"
_CARRIES_CONFIG = [
    re.compile(r"\$scope\.config\s*=\s*" + _INJECTED),
    re.compile(r"\bvm\.config\s*=\s*" + _INJECTED),
    re.compile(r"(?:angular\.(?:copy|extend|merge)|Object\.assign)\s*\([^;]*?" + _INJECTED),
    re.compile(r"\.\.\.\s*config\b"),
    re.compile(r"\$uibModalInstance\s*\.\s*close\(\s*" + _INJECTED + r"\s*\)"),
]


def derive_controller_name(name: str, version: str) -> str:
    return f"{name}{version.replace('.', '')}DevCtrl"


def derive_edit_controller_name(name: str, version: str) -> str:
    return f"edit{name[:1].upper()}{name[1:]}{version.replace('.', '')}DevCtrl"


class _Report:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []

    def add(self, sev: str, rule: str, file: str, message: str, line: int = 0) -> None:
        item = {"rule": rule, "file": file, "message": message}
        if rule in BY_ID:
            item["kb"] = BY_ID[rule]["kb"]  # where the footgun comes from; see widget_rules.py
        if line:
            item["line"] = line
        (self.errors if sev == "error" else self.warnings).append(item)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _first_line(src: str, pattern: re.Pattern[str]) -> int:
    for i, line in enumerate(src.splitlines(), 1):
        if pattern.search(line):
            return i
    return 1


def _close_argument(src: str, start: int) -> str:
    """Text inside the parentheses of the call whose ``(`` is at ``start - 1``."""
    depth, i = 1, start
    while i < len(src) and depth:
        depth += {"(": 1, ")": -1}.get(src[i], 0)
        i += 1
    return src[start:i - 1]


def _carried(src: str) -> tuple[bool, set[str]]:
    """Whether $scope.config / vm.config start from the injected config, and the local names that do."""
    scope = any(rx.search(src) for rx in _CARRIES_CONFIG[:3])
    names: set[str] = set()
    for _ in range(2):  # a name copied from a carried name is carried too
        tokens = [_INJECTED] + ([r"\$scope\.config", r"\bvm\.config"] if scope else []) + sorted(map(re.escape, names))
        rx = re.compile(r"\b(\w+)\s*=\s*(?:angular\.(?:copy|extend|merge)|Object\.assign)\s*\([^;]*?(?:"
                        + "|".join(tokens) + r")(?![\w$]|\s*[.\[])")
        names |= {m.group(1) for m in rx.finditer(src)}
    return scope, names


def edit_close_drops_config_line(src: str) -> int:
    """Line of a modal close whose result is not built from the injected ``config``, else 0.

    The platform opens the edit modal with a copy of the widget's saved config and REPLACES the
    saved config with what the modal closes with. That copy carries the platform's own keys
    (``wid`` ties the save to the right widget on the dashboard). A result built from scratch
    drops them: the dashboard save matches no widget and the settings never persist, while the
    harness, unit tests and every other lint stay green.

    What is checked is the argument of close(): it must reference the injected config, a
    $scope.config that started from it, or a local copied from one of those, as a whole value
    (``$scope.config.title`` read inside a fresh object literal does not count).
    """
    close = re.compile(r"\$uibModalInstance\s*\.\s*close\s*\(")
    m = close.search(src)
    if not m or re.search(r"lint-allow:\s*edit-config-keys", src):
        return 0
    line = src.count("\n", 0, m.start()) + 1
    arg = _close_argument(src, m.end())
    scope, names = _carried(src)
    whole = ([_INJECTED] + ([r"(?<![\w$.])\$scope\.config", r"(?<![\w$.])vm\.config"] if scope else [])
             + [rf"(?<![\w$.]){re.escape(n)}" for n in sorted(names)])
    ok = re.compile(r"(?:" + "|".join(whole) + r")(?![\w$]|\s*[.\[])")
    spread_tokens = [r"config", r"\$scope\.config" if scope else None, r"vm\.config" if scope else None,
                     *[re.escape(n) for n in sorted(names)]]
    spread = re.compile(r"\.\.\.\s*(?:" + "|".join(t for t in spread_tokens if t) + r")(?![\w$]|\s*[.\[])")
    if ok.search(arg) or spread.search(arg):
        return 0
    # A bare parameter of a wrapper (`function closeModal(result) { ...close(result) }`): follow it to
    # the wrapper's call sites and accept it when they pass the config.
    bare = arg.strip()
    if re.fullmatch(r"[A-Za-z_$][\w$]*", bare):
        for fn in re.finditer(r"function\s+(\w+)\s*\(([^)]*)\)", src[:m.start()]):
            params = [p.strip() for p in fn.group(2).split(",")]
            if bare in params:
                at = params.index(bare)
                calls = re.finditer(r"(?<![\w$.])" + re.escape(fn.group(1)) + r"\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)", src)
                for c in calls:
                    if c.start() == fn.start() + len("function "):
                        continue  # the declaration itself
                    given = [a.strip() for a in c.group(1).split(",")]
                    if at < len(given) and (ok.search(given[at]) or spread.search(given[at])):
                        return 0
    return line


def _controller_params(src: str) -> list[str] | None:
    """Parameters of the function named by ``X.$inject = [...]``'s owner (the same ``X``)."""
    m = re.search(r"(\w+)\.\$inject\s*=", src)
    if not m:
        return None
    fn = re.search(r"function\s+" + re.escape(m.group(1)) + r"\s*\(([^)]*)\)", src)
    if not fn:
        return None
    return [p.strip() for p in fn.group(1).split(",") if p.strip()]


def _injected_names(src: str) -> list[str] | None:
    m = _INJECT_ARRAY_RE.search(src)
    if not m:
        return None
    return re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))


def _lint_info(root: Path, rep: _Report) -> dict[str, Any] | None:
    raw = _read(root / "info.json")
    if raw is None:
        return None
    try:
        info = json.loads(raw)
    except ValueError as exc:
        rep.add("error", "info-json", "info.json", f"info.json is not valid JSON: {exc}")
        return None
    name, version = info.get("name"), info.get("version")
    if not isinstance(name, str) or not NAME_RE.match(name):
        rep.add("error", "info-name", "info.json", "name must be camelCase letters and digits, starting lowercase.")
    if not isinstance(version, str) or not VERSION_RE.match(version):
        rep.add("error", "info-version", "info.json", "version must be x.y.z, for example 1.0.0.")
    if not info.get("title"):
        rep.add("error", "info-title", "info.json", "title is missing.")
    if "subtitle" in info and "subTitle" not in info:
        rep.add("error", "subtitle-capitalization", "info.json", "\"subtitle\" must be \"subTitle\" (capital T).")
    pd = info.get("published_date")
    if isinstance(pd, str) and re.search(r"[-:T]", pd):
        rep.add("warning", "published-date-iso", "info.json", "published_date looks like ISO8601; use a Unix-seconds integer.")
    meta = info.get("metadata") if isinstance(info.get("metadata"), dict) else {}
    contexts = meta.get("contexts") if isinstance(meta.get("contexts"), list) else []
    is_drawer = "drawer" in contexts
    if is_drawer and meta.get("standalone") is not True:
        rep.add("error", "drawer-needs-standalone", "info.json", "metadata.contexts includes \"drawer\" but metadata.standalone is not true.")
    view = meta.get("view") if isinstance(meta.get("view"), dict) else None
    if view and view.get("views"):
        rep.add("error", "view-views-typo", "info.json", "metadata.view.views is not a real field; did you mean metadata.view.enableFor?")
    if view and isinstance(view.get("enableFor"), list):
        for entry in view["enableFor"]:
            if not isinstance(entry, str):
                rep.add("error", "enablefor-entry-not-string", "info.json",
                        f"metadata.view.enableFor has a non-string entry ({json.dumps(entry)}); each must be a UI-Router state name.")
            elif entry in PAGE_LABELS or re.search(r"\s", entry):
                rep.add("error", "enablefor-page-label", "info.json",
                        f"enableFor entry \"{entry}\" is a page label, not a UI-Router state, so it never matches and the "
                        "widget appears nowhere. Use a state name such as \"main.dashboard\".")
            elif "." not in entry:
                rep.add("warning", "enablefor-bare-state", "info.json",
                        f"enableFor entry \"{entry}\" has no dot; state names are namespaced, so it matches no state.")
    compat = meta.get("compatibility")
    if not isinstance(compat, list) or not compat:
        rep.add("error", "info-compatibility-missing", "info.json",
                "metadata.compatibility lists no FortiSOAR version, so Content Hub will not let anyone install the "
                "widget. List the versions it runs on, for example [\"7.6.0\"].")
    pages = meta.get("pages")
    if not is_drawer and (not isinstance(pages, list) or not pages):
        rep.add("error", "info-pages", "info.json",
                "metadata.pages must list where the widget can be placed, for example [\"Dashboard\"].")
    return info if isinstance(name, str) and isinstance(version, str) else None


def _lint_controllers(root: Path, info: dict[str, Any] | None, rep: _Report) -> None:
    expected = {}
    if info:
        expected = {
            "view.controller.js": derive_controller_name(info["name"], info["version"]),
            "edit.controller.js": derive_edit_controller_name(info["name"], info["version"]),
        }
    for fname in ("view.controller.js", "edit.controller.js"):
        src = _read(root / fname)
        if src is None:
            continue
        names = _CONTROLLER_RE.findall(src)
        if names and fname in expected and expected[fname] not in names:
            rep.add("error", "controller-form" if fname.startswith("view") else "edit-controller-form", fname,
                    f"registers {', '.join(names)}, expected {expected[fname]}. The name is the widget name, "
                    "the version digits and DevCtrl; a bump rewrites the digits, never edit them by hand.",
                    _first_line(src, _CONTROLLER_RE))
        if names and not _INJECT_ARRAY_RE.search(src):
            rep.add("error", "inject-array", fname,
                    "the controller has no $inject array; the platform minifies widget code and "
                    "implicit injection breaks.", _first_line(src, _CONTROLLER_RE))
        injected = _injected_names(src)
        params = _controller_params(src)
        if injected is not None and params is not None and _inject_mismatch(injected, params):
            rep.add("error", "inject-param-mismatch", fname,
                    f"$inject lists {injected} but the controller function takes {params}. Angular binds by "
                    "position, so a missing name or a platform service ($scope, $http, ...) in the wrong "
                    "place hands the wrong service to a parameter and the controller fails at run time.",
                    _first_line(src, _INJECT_ARRAY_RE))


def _inject_mismatch(injected: list[str], params: list[str]) -> bool:
    """Counts must match; a `$`-named platform service must sit at the same position as its parameter.

    Other names may be aliased (``'myService'`` injected, ``svc`` taken), which Angular allows.
    """
    if len(injected) != len(params):
        return True
    return any(a.startswith("$") and b.startswith("$") and a != b for a, b in zip(injected, params))


def _lint_edit(root: Path, rep: _Report) -> None:
    src = _read(root / "edit.controller.js")
    html = _read(root / "edit.html")
    if src is not None:
        for i, line in enumerate(src.splitlines(), 1):
            if re.search(r"\$injector\.get\(\s*['\"](?:config|\$uibModalInstance)['\"]", line):
                rep.add("error", "edit-modal-locals-via-injector", "edit.controller.js",
                        "config and $uibModalInstance are $uibModal locals, not injector services; "
                        "$injector.get throws in the real modal and Save silently does nothing. "
                        "List them in $inject.", i)
        close_line = edit_close_drops_config_line(src)
        if close_line:
            rep.add("error", "edit-close-drops-platform-config", "edit.controller.js",
                    "the modal closes with a result that is not built from the injected config. The "
                    "platform replaces the saved config with that result, so its own keys (wid, "
                    "visibility) are lost and the save matches no widget: settings never persist. "
                    "Start from the injected config: `$scope.config = angular.extend({defaults}, config)` "
                    "and close with $scope.config. Add `// lint-allow: edit-config-keys` only if the "
                    "result is deliberately not the config.", close_line)
        if not re.search(r"\$scope\.save\s*=|save\s*=\s*function", src):
            rep.add("warning", "edit-save-missing", "edit.controller.js", "no save() handler is defined.")
        if not re.search(r"\$scope\.cancel\s*=|cancel\s*=\s*function", src):
            rep.add("warning", "edit-cancel-missing", "edit.controller.js", "no cancel() handler is defined.")
        if html and re.search(r"cs-conditional", html) and "conditional:fieldListChanged" not in src:
            rep.add("warning", "filter-builder-no-field-event", "edit.controller.js",
                    "edit.html uses the filter builder but the controller never broadcasts "
                    "'conditional:fieldListChanged' after loading fields, so its field dropdown stays empty.")
    if html is not None:
        binds = re.search(r"ng-model\s*=\s*[\"'][^\"']*\bconfig\.", html)
        deps = _injected_names(src or "")
        if binds and src is not None and deps is not None and "config" not in deps:
            rep.add("error", "edit-config-inject", "edit.html",
                    "edit.html binds config.* but edit.controller.js does not inject `config`; the editor "
                    "shows defaults on every reopen and the saved choices are discarded.")
        missing = [c for c in ("modal-header", "modal-body", "modal-footer") if c not in html]
        if missing:
            rep.add("error", "edit-modal-shell", "edit.html",
                    f"edit.html is missing {', '.join(missing)}: the platform opens it as a modal, and "
                    "without the regions it has no chrome and no way to Save or Cancel.")
        if not re.search(r"type\s*=\s*[\"']submit[\"']|ng-submit", html):
            rep.add("error", "edit-no-save", "edit.html", "edit.html has no submit button or ng-submit, so it cannot save.")


def _lint_assets(root: Path, rep: _Report) -> None:
    assets = root / "widgetAssets"
    if not assets.is_dir():
        return
    for path in sorted(assets.rglob("*.js")):
        src = _read(path)
        code = _strip_js_comments(src) if src else ""
        # A library whose AMD branch is already neutralized (`false?define(...)`) never calls it.
        code = re.sub(r"(?:\bfalse|\b0|!1)\s*(?:\?|&&)\s*define\s*\(", "(", code)
        if code and _DEFINE_CALL.search(code):
            rep.add("error", "umd-anonymous-define", str(path.relative_to(root)),
                    "this asset calls define(), which collides with the platform's RequireJS shell and "
                    "aborts widget bootstrap (a UMD wrapper's AMD branch is the usual source). Use a "
                    "plain global plus module.exports, with no AMD branch.",
                    _first_line(src, _DEFINE_CALL))


# FortiSOAR's default theme is dark. A section that paints its own light background (Bootstrap's panel, well,
# card, a white or light utility) can show pale text on white in that theme; this is a warning, not proof: the
# render's settings_legibility measures the real page. A fixed colour (below) breaks the other theme the same way
# and is an error. Keep the form classes (modal-body, form-group, form-control) and inherited colours.
_LIGHT_SURFACE_CLASSES = {"panel", "panel-default", "panel-body", "panel-heading", "well", "card", "thumbnail",
                          "jumbotron", "bg-white", "bg-light", "list-group-item", "popover", "tooltip"}
_FIXED_COLOUR = re.compile(r"^(?:#[0-9a-fA-F]{3,8}|(?:rgba?|hsla?)\(\s*[\d.]|"
                           r"(?:white|black|gr[ae]y|red|green|blue|yellow|orange|navy|silver|maroon|purple|teal)\b)", re.IGNORECASE)
_COLOUR_DECL = re.compile(r"(?<![-\w])(background(?:-color)?|color)\s*:\s*([^;}\"']+)", re.IGNORECASE)


def _lint_theme_surfaces(root: Path, rep: _Report) -> None:
    targets = [root / "view.html", root / "edit.html"]
    assets = root / "widgetAssets"
    if assets.is_dir():
        targets += sorted(assets.rglob("*.css"))
    for path in targets:
        src = _read(path)
        if src is None:
            continue
        rel = str(path.relative_to(root))
        src = re.sub(r"<!--[\s\S]*?-->", "", src)
        for i, line in enumerate(src.splitlines(), 1):
            for m in re.finditer(r"""class\s*=\s*["']([^"']+)["']""", line):
                light = sorted(_LIGHT_SURFACE_CLASSES.intersection(m.group(1).split()))
                if light:
                    rep.add("warning", "light-surface-class", rel,
                            f"class {light[0]} may paint a light background, and the dark theme's pale text is "
                            "unreadable on one. Check the render's settings_legibility; if the text is pale on white, "
                            "use a plain div with the form classes and a translucent border such as "
                            "1px solid rgba(128, 128, 128, 0.35).", i)
            for m in _COLOUR_DECL.finditer(line):
                value = m.group(2).strip().removesuffix("!important").strip()
                if value and _FIXED_COLOUR.match(value):
                    rep.add("error", "fixed-colour", rel,
                            f"{m.group(1)}: {value} is a fixed colour: it does not follow the theme. Drop it and "
                            "inherit the theme's colour (or use var(--...) of the theme).", i)
                    break


def _lint_text(root: Path, rep: _Report) -> None:
    for fname in ("view.html", "edit.html", "view.controller.js", "edit.controller.js", "info.json"):
        src = _read(root / fname)
        if src is None:
            continue
        for i, line in enumerate(src.splitlines(), 1):
            if _DASHES.search(line) or _EMOJI.search(line):
                rep.add("warning", "analyst-text-chars", fname,
                        "an en dash, em dash or emoji; use a hyphen and plain text.", i)
                break


_BALANCED_TAGS = ("div", "form", "ng-form", "table", "thead", "tbody", "tfoot", "select",
                  "ui-select", "ui-select-match", "ui-select-choices")
_GENERIC_CLASSES = {"card", "chip", "step", "role", "message", "messages", "content", "title", "subtitle",
                    "actions", "body", "header", "footer", "panel", "btn", "button", "modal", "tag", "badge",
                    "icon", "item", "row", "col", "container", "wrapper"}
_DOC_IPV4 = re.compile(r"^(?:127\.|0\.0\.0\.0|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.)")
_IPV4 = re.compile(r"(?<![\w.])(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?![\w.])")
_SECRET = re.compile(r"""(?i)\b(password|passwd|secret|api[_-]?key|token)\b\s*[:=]\s*["'][^"'\s]{6,}["']""")


def _strip_js_comments(src: str) -> str:
    # Keep the newlines of a block comment: every finding reports a line number of the original file.
    src = re.sub(r"/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), src)
    return re.sub(r"(^|[^:])//[^\n]*", r"\1", src)


def _js_files(root: Path) -> list[Path]:
    """The widget's own JS, controllers and logic, not vendored bundles."""
    out = [root / f for f in ("view.controller.js", "edit.controller.js") if (root / f).is_file()]
    assets = root / "widgetAssets"
    if assets.is_dir():
        out += [p for p in sorted(assets.rglob("*.js"))
                if not re.search(r"(\.min\.js$|bundle|vendor|/lib/)", str(p))]
    return out


def _lint_html(root: Path, info: dict[str, Any] | None, rep: _Report) -> None:
    registered: set[str] = set()
    for p in _js_files(root):
        registered.update(_CONTROLLER_RE.findall(_read(p) or ""))
    for fname in ("view.html", "edit.html"):
        html = _read(root / fname)
        if html is None:
            continue
        stripped = re.sub(r"<!--[\s\S]*?-->", "", html)
        for tag in _BALANCED_TAGS:
            opens = len(re.findall(rf"<{tag}(?=[\s>/])", stripped, re.IGNORECASE)) - len(re.findall(rf"<{tag}\b[^>]*/>", stripped, re.IGNORECASE))
            closes = len(re.findall(rf"</{tag}\s*>", stripped, re.IGNORECASE))
            if opens != closes:
                rep.add("error", "html-tag-imbalance", fname,
                        f"unbalanced <{tag}> tags: {opens} opening vs {closes} closing. A stray or missing close "
                        "makes the browser reparent the markup that follows.")
        for i, line in enumerate(html.splitlines(), 1):
            for m in re.finditer(r'ng-model\s*=\s*"([^"]+)"', line):
                expr = m.group(1).strip()
                if expr and not re.search(r"[.\[(]", expr) and not re.match(r"""^['"\d]""", expr):
                    rep.add("warning", "ng-model-dot-rule", fname,
                            f'ng-model="{expr}" binds a primitive: ng-if, ng-repeat and ng-include create child '
                            f'scopes and the write shadows the parent. Bind a property, for example "form.{expr}".', i)
            for m in re.finditer(r"\s(cs-(?:field|conditional|grid|chart|messages|view-field|action-bar))=", line):
                if not line[:m.start()].endswith("data-"):
                    rep.add("warning", "cs-directive-needs-data-prefix", fname,
                            f"use data-{m.group(1)}= instead of bare {m.group(1)}=.", i)
        for m in re.finditer(r"""ng-controller\s*=\s*["']([^"']+)["']""", stripped):
            name = m.group(1).split(" as ")[0].strip()
            if name not in registered:
                rep.add("error", "ng-controller-unregistered", fname,
                        f"ng-controller=\"{name}\" but no .controller(\"{name}\") is registered in this widget.")
        for m in re.finditer(r"""<(?:script|link)\b[^>]*?\b(?:src|href)\s*=\s*["']([^"']+)["']""", stripped, re.IGNORECASE):
            ref = m.group(1).strip()
            if not ref or ref.startswith(("/", "//")) or re.match(r"[a-z]+:", ref, re.IGNORECASE) or "{{" in ref:
                continue
            ref = re.sub(r"[?#].*$", "", ref.removeprefix("./"))
            # The platform's installed form is [widgets/installed/]<name>-<version>/<path inside the widget>.
            installed = re.match(r"^(?:widgets/installed/)?([\w.]+)-(\d+\.\d+\.\d+)/(.+)$", ref)
            if installed:
                ref = installed.group(3)
                if info and installed.group(1) == info["name"] and installed.group(2) != info["version"]:
                    rep.add("warning", "stale-version-ref", fname,
                            f"references {installed.group(1)}-{installed.group(2)}/ but info.json is {info['version']}; "
                            "use a version-free relative path so a bump cannot leave it stale.")
            if not (root / ref).exists() and not (root / "widgetAssets" / ref).exists():
                rep.add("error", "broken-asset-path", fname, f"references {ref}, which is not in the widget.")


def _enclosing_object(code: str, pos: int) -> str | None:
    """The text of the ``{...}`` literal that contains ``pos``, or None when it cannot be found."""
    depth = 0
    i = pos
    while i > 0:
        i -= 1
        if code[i] == "}":
            depth += 1
        elif code[i] == "{":
            if depth == 0:
                break
            depth -= 1
    else:
        return None
    start, depth, j = i, 0, i
    while j < len(code):
        depth += {"{": 1, "}": -1}.get(code[j], 0)
        j += 1
        if depth == 0:
            return code[start:j]
    return None


def _lint_groupby_limit(root: Path, rep: _Report) -> None:
    """A group-by returns only 30 groups unless the request URL carries $limit, and says nothing about it."""
    codes = {p: _strip_js_comments(_read(p) or "") for p in _js_files(root)}
    grouping = [p for p, c in codes.items() if re.search(r"""["']groupby["']""", c, re.IGNORECASE)]
    if grouping and not any(re.search(r"\$limit\s*=|[?&]limit=|[\"']\$limit[\"']", c) for c in codes.values()):
        rep.add("warning", "groupby-no-limit", str(grouping[0].relative_to(root)),
                "this widget groups with a group-by aggregate but no request carries $limit. The platform then "
                "returns only the first 30 groups, with no error, so counts for a field with more values are "
                "silently wrong. Put $limit=5000 in the query URL (/api/query/<module>?$limit=5000).",
                _first_line(_read(grouping[0]) or "", re.compile(r"groupby", re.IGNORECASE)))


def _lint_locales(root: Path, rep: _Report) -> None:
    if not (root / "widgetAssets" / "locales" / "en.json").is_file():
        rep.add("warning", "locales-missing", "widgetAssets/locales/en.json",
                "the platform requests widgetAssets/locales/en.json for every widget. Without it the request is "
                "answered with the app shell (HTML) and the console logs 'file for the \"en\" language contains "
                "invalid JSON' on every load. Add {\"<widgetName>\": {\"TITLE\": \"...\"}}.")


def _lint_picklist_shape(root: Path, rep: _Report) -> None:
    """A picklist test written for REST metadata (type "picklists") never matches an Entity field (type "picklist")."""
    for p in _js_files(root):
        code = _strip_js_comments(_read(p) or "")
        if re.search(r"""===?\s*["']picklists["']""", code) and not re.search(r"""(?:^|[.\s(!])type\s*===?\s*["']picklist["']""", code):
            rep.add("warning", "picklist-type-shape", str(p.relative_to(root)),
                    "tests for a picklist with type \"picklists\" or formType \"picklist\" only. That is the REST "
                    "metadata shape; the edit modal's Entity fields say type \"picklist\" (singular) with no "
                    "formType, so on an Entity field this never matches and a picklist is treated as plain text. If this "
                    "code reads REST metadata it is right; if it reads Entity fields, accept both, and do not store "
                    "a derived flag.", _first_line(_read(p) or "", re.compile(r"picklists")))
            return


def _lint_view_panel(root: Path, info: dict[str, Any] | None, rep: _Report) -> None:
    pages = ((info or {}).get("metadata") or {}).get("pages") or []
    if "View Panel" not in pages:
        return
    if not any("$state.params" in (_read(p) or "") for p in _js_files(root) if p.name != "edit.controller.js"):
        rep.add("warning", "view-panel-no-state-params", "view.controller.js",
                "this widget goes on a record's View Panel but never reads $state.params, so it cannot know "
                "which record is open (module is $state.params.module, record is $state.params.id).")


def _lint_js(root: Path, info: dict[str, Any] | None, rep: _Report) -> None:
    # A widget that queries the API may build the body in a logic file and post it from a controller,
    # so "does this widget query" is decided across all of its JS, and every file's bodies are checked.
    widget_queries = any(
        re.search(r"/api/query|API\.QUERY", _strip_js_comments(_read(q) or "")) for q in _js_files(root))
    for p in _js_files(root):
        rel = str(p.relative_to(root))
        raw = _read(p)
        if raw is None:
            continue
        code = _strip_js_comments(raw)
        # A key, not a property read: `x.filters : []` is the else side of a ternary.
        for m in re.finditer(r"(?<![.\w$])filters\s*:", code) if widget_queries else ():
            obj = _enclosing_object(code, m.start())
            if obj is not None and not re.search(r"\blogic\b|\.\.\.", obj):
                shown = re.sub(r"\s+", " ", obj)[:120]
                rep.add("error", "query-filter-no-logic", rel,
                        f"this object has `filters:` but no `logic:` beside it: {shown}. This widget calls "
                        "/api/query, and without `logic: \"AND\"` (or \"OR\") the platform SILENTLY DROPS the "
                        "filters and returns the unfiltered result, so a count is wrong with no error. Add `logic` "
                        "next to `filters` in this object.",
                        code[:m.start()].count("\n") + 1)  # comments are stripped line for line
                break
        if re.search(r"(?:\$window|window|\$location)\s*\.\s*(?:location\s*\.\s*(?:href|pathname|hash)|(?:absUrl|path|url)\s*\()", code):
            rep.add("warning", "record-from-url", rel,
                    "reads the page address, probably to learn which record is open. The open record is "
                    "$state.params.module and $state.params.id; a parsed address breaks when the route changes.",
                    _first_line(raw, re.compile(r"location")))
        for dm in re.finditer(r"""["']?field["']?\s*:\s*["'](?:createDate|modifyDate|[A-Za-z]+Date|@timestamp)["']""", code):
            obj = _enclosing_object(code, dm.start()) or ""
            if re.search(r"Date\.now\(\)|getTime\(\)|/\s*1000", obj) and "toISOString" not in obj:
                rep.add("warning", "date-filter-epoch", rel,
                        "a date filter is built from an epoch number. The platform wants an ISO UTC string "
                        "(new Date(ms).toISOString()): an epoch integer silently returns a count of 0 and a "
                        "float is an HTTP 500.", _first_line(raw, re.compile(r"createDate|modifyDate|Date[\"']")))
                break
        if re.search(r"""operator["']?\s*:\s*["']neq["']""", code):
            rep.add("warning", "neq-drops-empty", rel,
                    "operator neq silently drops records whose value is empty (a field with 19 empty of 44 "
                    "gave 15, not 34). For \"not X\" use nin, even for a single value.",
                    _first_line(raw, re.compile(r"""["']neq["']""")))
        m = re.search(r"ACTION_TRIGGER\s*\+\s*([^;,)\n]*?(?:uuid|getEndPathName)[^;,)\n]*)", re.sub(r"//[^\n]*", "", raw), re.IGNORECASE)
        if m:
            rep.add("error", "trigger-endpoint-misuse", rel,
                    f"builds a trigger URL as ACTION_TRIGGER + {m.group(1).strip()}: the action endpoint keys off the "
                    "registered ROUTE, not the playbook uuid, so it 404s. Use ACTION_TRIGGER + route.")
        if re.search(r"websocketService\.subscribe\(", code) and not re.search(r"\$on\(\s*['\"]\$destroy['\"]", code):
            rep.add("warning", "websocket-no-destroy-cleanup", rel,
                    "websocketService.subscribe without a $scope.$on('$destroy') cleanup leaks across re-mounts.")
        if re.search(r"executeConnectorAction\([^)]*configId\s*[:=,]\s*null", code):
            rep.add("warning", "connector-null-configid", rel,
                    "executeConnectorAction with configId null runs against an arbitrary fallback configuration.")
        urls = sorted(set(re.findall(r"https?://[^\s\"'`)]+", code)))
        if urls and p.name.endswith("controller.js"):
            rep.add("warning", "absolute-host-url", rel,
                    f"absolute URL(s) in widget code: {', '.join(urls[:3])}. Call the platform through proxy-relative "
                    "paths such as /api/3/...; an absolute host breaks on any other box.")
        if info and p.name.endswith("controller.js"):
            digits = info["version"].replace(".", "")
            for m in re.finditer(rf"\b{re.escape(info['name'])}-(\d+\.\d+\.\d+)\b", code):
                if m.group(1) != info["version"]:
                    rep.add("error", "stale-version-ref", rel,
                            f"references {m.group(0)} but info.json is {info['version']}; a stale versioned path "
                            "loads the wrong files or none.")
                    break
            del digits


def _lint_css_and_hygiene(root: Path, rep: _Report) -> None:
    targets = [root / "view.html", root / "edit.html"]
    assets = root / "widgetAssets"
    if assets.is_dir():
        targets += sorted(assets.rglob("*.css"))
    for path in targets:
        src = _read(path)
        if src is None:
            continue
        rel = str(path.relative_to(root))
        in_style = path.suffix == ".css"
        for i, line in enumerate(src.splitlines(), 1):
            if path.suffix == ".html":
                if re.search(r"<style", line, re.IGNORECASE):
                    in_style = True
                if re.search(r"</style", line, re.IGNORECASE):
                    in_style = False
                    continue
                if not in_style:
                    continue
            if "{" not in line:
                continue
            sel = line[: line.index("{")]
            for one in sel.split(","):
                one = one.strip()
                leftmost = re.split(r"\s+|>|~|\+", one)[0] if one else ""
                m = re.match(r"^\.([A-Za-z0-9_-]+)(?::[^.\s]*)?$", leftmost)
                if m and m.group(1) in _GENERIC_CLASSES:
                    rep.add("warning", "unscoped-generic-css", rel,
                            f'selector "{one}" is a generic class with no widget prefix: it restyles every widget and '
                            "the platform itself. Scope it under your widget root class.", i)
            if re.search(r"height\s*:\s*100vh", line):
                rep.add("warning", "widget-root-height-100vh", rel,
                        "`height: 100vh` overflows when the host has chrome above the widget.", i)
    for path in [*_js_files(root), root / "view.html", root / "edit.html", root / "info.json"]:
        src = _read(path)
        if src is None:
            continue
        rel = str(path.relative_to(root))
        if path.suffix == ".js":
            src = _strip_js_comments(src)  # a sample address in a comment is not shipped behaviour
        for i, line in enumerate(src.splitlines(), 1):
            if "data:" in line or "<path" in line:
                continue  # inline SVG/data URIs are full of numbers that look like addresses
            ip = next((m.group(1) for m in _IPV4.finditer(line)
                       if all(int(o) < 256 for o in m.group(1).split(".")) and not _DOC_IPV4.match(m.group(1))), None)
            if ip or _SECRET.search(line):
                rep.add("warning", "lab-detail-in-widget", rel,
                        "an IP address or a credential-looking literal. A widget ships to other boxes and often to a "
                        "public repo; use the platform's relative paths and never embed hosts or secrets.", i)
                break


def _widget_root(path: Path) -> Path | None:
    for cand in (path, path / "widget"):
        if (cand / "info.json").is_file():
            return cand
    for sub in sorted(path.glob("*/info.json"))[:1]:
        return sub.parent
    return None


def _next_version(version: str, part: str) -> str:
    major, minor, patch = (int(x) for x in version.split("."))
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def bump_widget_dir(path: str | Path, part: str = "patch") -> dict[str, Any]:
    """Raise a widget folder's version and rename both controllers to match, in every file.

    Rewrites ``info.json`` and each ``<name><digits>DevCtrl`` / ``edit<Name><digits>DevCtrl`` reference
    (controller files and templates), so the version and the names never drift. Refuses a ``.tgz``
    and a widget whose controller names do not already match its version: ``part="repair"`` fixes that one,
    keeping the version and renaming the controllers to it.
    """
    if part not in ("patch", "minor", "major", "repair"):
        raise ValueError("part must be patch, minor, major or repair")
    p = Path(path).expanduser()
    root = _widget_root(p) if p.is_dir() else None
    if root is None:
        raise ValueError(f"{p} is not a widget folder; bump needs the folder, not a .tgz")
    info_path = root / "info.json"
    info = json.loads(info_path.read_text(encoding="utf-8"))
    name, old = info["name"], info["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", old):
        raise ValueError(f"version {old!r} is not major.minor.patch")
    new = old if part == "repair" else _next_version(old, part)
    # what to look for: the names of this version, or for a repair the names of any version
    digits = r"\d+" if part == "repair" else old.replace(".", "")
    find = [f"{re.escape(stem)}{digits}DevCtrl" for stem in (name, f"edit{name[:1].upper()}{name[1:]}")]
    pairs = list(zip(find, (derive_controller_name(name, new), derive_edit_controller_name(name, new)), strict=True))
    for ctrl in ("view.controller.js", "edit.controller.js"):
        f = root / ctrl
        if f.is_file() and not any(re.search(rf"\b{o}\b", f.read_text(encoding="utf-8")) for o, _ in pairs):
            raise ValueError(f"{ctrl} controller names are out of step with version {old}: "
                             "call bump_widget with part=repair to rename them to it")
    changed = []
    for f in sorted(root.rglob("*")):
        if f.suffix not in (".js", ".html") or not f.is_file() or "node_modules" in f.parts:
            continue
        text = f.read_text(encoding="utf-8")
        out = text
        for o, n in pairs:
            out = re.sub(rf"\b{o}\b", n, out)
        if out != text:
            f.write_text(out, encoding="utf-8")
            changed.append(str(f.relative_to(root)))
    info_path.write_text(
        re.sub(r'("version"\s*:\s*")[^"]+(")', rf"\g<1>{new}\g<2>", info_path.read_text(encoding="utf-8"), count=1),
        encoding="utf-8",
    )
    return {"name": name, "from": old, "to": new, "files": ["info.json", *changed]}


_OWN_VIEW_FILES = ("view.html", "edit.html", "view.controller.js", "edit.controller.js")


def _lint_footguns(root: Path, rep: _Report) -> None:
    """Mechanical footguns from the knowledge base that the rules above do not cover. Each id is listed in
    ``widget_rules.py`` with its knowledge-base section and the reason it breaks on a box."""
    own = [root / f for f in _OWN_VIEW_FILES if (root / f).is_file()]
    own += [p for p in _js_files(root) if p not in own]
    for p in own:
        raw = _read(p) or ""
        if "Copyright start" not in raw[:600]:
            rep.add("warning", "copyright-header-missing", str(p.relative_to(root)),
                    "no MIT copyright block at the top. Content Hub's submission linter rejects files without one; "
                    "add the same block the scaffold uses to every .js, .html and .css file.")
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.stat().st_mode & 0o004:
            rep.add("error", "file-not-world-readable", str(p.relative_to(root)),
                    "not readable by other users, so Content Hub rejects the package. Run `chmod -R a+r` on the "
                    "widget folder before packing.")
    html = _read(root / "view.html")
    if html:
        first_tag = re.search(r"<[A-Za-z][^>]*>", re.sub(r"<!--[\s\S]*?-->", "", html))
        if first_tag and re.search(r"\s(?:data-)?ng-controller\s*=", " " + first_tag.group(0)):
            rep.add("error", "view-root-ng-controller", "view.html",
                    "ng-controller on the root element of view.html. SOAR's publish rewrites the controller "
                    "registration but not this attribute, so a second, dead scope appears: {{ }} renders literally "
                    "and ng-if anchors stay as comments. Remove it; the platform wires the controller by name.")
    for p in _js_files(root):
        code = _strip_js_comments(_read(p) or "")
        if re.search(r"\$interval\s*\(|setInterval\s*\(", code) and "$destroy" not in code:
            rep.add("warning", "interval-no-cancel", str(p.relative_to(root)),
                    "starts an interval but never cancels it in a $scope.$on('$destroy') handler. Each re-mount of "
                    "the widget (dashboard refresh, tab switch) adds another running timer. Cancel it: "
                    "$interval.cancel(handle) or clearInterval(handle).")
    ec = root / "edit.controller.js"
    if ec.is_file():
        code = _strip_js_comments(_read(ec) or "")
        if re.search(r"(?:\$scope|vm)\.save\s*=\s*(?:function|\()|\bfunction\s+save\s*\(", code) \
                and not re.search(r"\$invalid|\$valid|\$setTouched", code):
            rep.add("warning", "save-no-validity-guard", "edit.controller.js",
                    "save() never checks the form's validity. Call $setTouched() and return early when $invalid, or "
                    "users save empty configs.")


_SCOPE_FN_DEF = re.compile(r"\$scope\.(\w+)\s*=\s*(?:function\b|\([^)]*\)\s*=>|[\w$]+\s*=>)")
_COMPOSER_RULE = re.compile(r"\.(?:composer|chat-input-row|input-row)\s*\{[^}]*\}")
_SCOPE_CONFIG_READ = re.compile(r"(?<![\w$.])\$scope\.config\.[A-Za-z_$]")
_SCOPE_CONFIG_GUARD = re.compile(r"(?<![\w$.])\$scope\.config\s*=(?!=)")


def _function_scopes(code: str) -> list[int]:
    """For each character, the id of the innermost function body around it (0 at top level). Braces only, so a
    brace inside a string or a regex literal can skew it; that is accepted for this check."""
    ids = [0] * len(code)
    stack = [0]
    next_id = 0
    for i, ch in enumerate(code):
        if ch == "{":
            tail = code[max(0, i - 160):i]
            if re.search(r"(?:\bfunction\b[^;{}]*|=>\s*)$", tail):
                next_id += 1
                stack.append(next_id)
            else:
                stack.append(stack[-1])
        elif ch == "}" and len(stack) > 1:
            stack.pop()
        ids[i] = stack[-1]
    return ids


def _lint_ported(root: Path, rep: _Report) -> None:
    """Rules ported from the devkit's lint-angular.js, so the toolkit linter catches them on any machine."""
    for p in _js_files(root):
        rel = str(p.relative_to(root))
        code = _strip_js_comments(_read(p) or "")
        reads = [m.start() for m in _SCOPE_CONFIG_READ.finditer(code)]
        guards = [m.start() for m in _SCOPE_CONFIG_GUARD.finditer(code)]
        if reads and not guards:
            rep.add("warning", "config-defaults-missing", rel,
                    "reads $scope.config.X but never guards $scope.config = $scope.config || {}. The widget crashes "
                    "on a cold mount (a drawer, or the first open) when the config is still empty.",
                    code[:reads[0]].count("\n") + 1)
        elif reads and guards:
            ids = _function_scopes(code)
            g = guards[0]
            guard_line = code[:g].count("\n") + 1
            reported = set()
            for r in reads:
                line = code[:r].count("\n") + 1
                # Only a synchronous read in the same function body as the guard runs before it. A read in a later
                # callback runs after the guard.
                if r < g and ids[r] == ids[g] and line not in reported:
                    reported.add(line)
                    rep.add("warning", "config-access-before-defaults", rel,
                            f"reads $scope.config before the defaults guard on line {guard_line}. Move the guard "
                            "above the first read.", line)
    html = _read(root / "view.html")
    if html:
        m = _COMPOSER_RULE.search(html)
        if m and not re.search(r"position\s*:\s*sticky", m.group(0)):
            rep.add("warning", "composer-not-sticky", "view.html",
                    "the composer or input row has no position: sticky; bottom: 0, so the input falls below the "
                    "viewport when the host adds chrome.", html[:m.start()].count("\n") + 1)
    texts = {p: (_read(p) or "") for p in _js_files(root)}
    for name in ("view.html", "edit.html"):
        if (root / name).is_file():
            texts[root / name] = _read(root / name) or ""
    for p in _js_files(root):
        rel = str(p.relative_to(root))
        for i, line in enumerate(texts[p].split("\n")):
            m = _SCOPE_FN_DEF.search(line)
            if not m:
                continue
            word = re.compile(rf"\b{re.escape(m.group(1))}\b")
            used = any(word.search(other)
                       for f, t in texts.items()
                       for j, other in enumerate(t.split("\n"))
                       if not (f == p and j == i))
            if not used:
                rep.add("warning", "dead-scope-fn", rel,
                        f"$scope.{m.group(1)} is defined but no template or script in this widget references it. "
                        "Delete it or wire it up.", i + 1)
    ec = root / "edit.controller.js"
    if ec.is_file() and "$uibModalInstance" not in (_read(ec) or ""):
        rep.add("warning", "edit-modal-instance-missing", "edit.controller.js",
                "edit.controller.js does not reference $uibModalInstance. Opened as a $uibModal by the platform, "
                "save and cancel will not close the modal.")


def lint_widget_dir(path: str | Path) -> dict[str, Any]:
    """Lint a widget folder (or the repo that holds ``widget/``) or a packaged ``.tgz``.

    Returns ``{ok, errors[], warnings[], root}``. ``ok`` is false when there is any error.
    """
    p = Path(path).expanduser()
    if p.is_file() and (p.suffix in (".tgz", ".gz") or p.name.endswith(".tar.gz")):
        with tempfile.TemporaryDirectory(prefix="widget-lint-") as tmp:
            with tarfile.open(p) as tar:
                tar.extractall(tmp, filter="data")
            result = lint_widget_dir(tmp)
            result["root"] = str(p)
            return result
    rep = _Report()
    if not p.exists():
        rep.add("error", "path-missing", str(p), "the path does not exist.")
        return {"ok": False, "errors": rep.errors, "warnings": rep.warnings, "root": str(p)}
    root = _widget_root(p)
    if root is None:
        rep.add("error", "no-widget", str(p), "no info.json found here or in widget/.")
        return {"ok": False, "errors": rep.errors, "warnings": rep.warnings, "root": str(p)}
    for f in REQUIRED_FILES:
        if not (root / f).is_file():
            rep.add("error", "file-missing", f, f"required file {f} is missing.")
    info = _lint_info(root, rep)
    _lint_controllers(root, info, rep)
    _lint_edit(root, rep)
    _lint_assets(root, rep)
    _lint_html(root, info, rep)
    _lint_js(root, info, rep)
    _lint_view_panel(root, info, rep)
    _lint_locales(root, rep)
    _lint_groupby_limit(root, rep)
    _lint_picklist_shape(root, rep)
    _lint_css_and_hygiene(root, rep)
    _lint_theme_surfaces(root, rep)
    _lint_text(root, rep)
    _lint_footguns(root, rep)
    _lint_ported(root, rep)
    return {"ok": not rep.errors, "errors": rep.errors, "warnings": rep.warnings, "root": str(root)}


# --------------------------------------------------------------------------- scaffold

_INFO = """{
  "name": "__NAME__",
  "title": "__TITLE__",
  "subTitle": "A count of the records that match a filter.",
  "version": "1.0.0",
  "published_date": 1748908800,
  "releaseNotes": "Initial version.",
  "development": true,
  "metadata": {
    "description": "Counts the records of one module that match the filter you build in the settings.",
    "publisher": "Your Team",
    "certified": "No",
    "compatibility": ["7.6.0"],
    "snapshots": [],
    "category": ["Utilities"],
    "pages": ["Dashboard", "Reports"],
    "standalone": false,
    "windowClass": "Full Width",
    "size": "lg"
  }
}
"""

_LOGIC = """/* Copyright start
   MIT License
   Copyright (c) 2026 Your Team
   Copyright end */
"use strict";
// Pure logic for __TITLE__: no Angular, no DOM, no network. The controllers pass data in and
// render what comes back; jest runs these functions directly.
//
// A plain global (window.__CAP__Logic) plus CommonJS for jest. There is deliberately NO AMD
// branch: the platform shell is RequireJS and a UMD wrapper that calls define breaks there.
(function (root, factory) {
  var api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.__CAP__Logic = api;
})(typeof window !== "undefined" ? window : undefined, function () {
  // Deep copy of a filter group without Angular's bookkeeping keys ($$hashKey).
  function cloneClean(v) {
    if (Array.isArray(v)) return v.map(cloneClean);
    if (v && typeof v === "object") {
      var out = {};
      Object.keys(v).forEach(function (k) { if (k.indexOf("$$") !== 0) out[k] = cloneClean(v[k]); });
      return out;
    }
    return v;
  }

  // The filter builder saves a condition the moment it is added, even with no value picked. Sent as is,
  // `eq ""` matches nothing and the tile reads as "no records" with no hint why. A condition with no
  // value is ignored (an "is null" test needs none), and a group left empty is dropped.
  function isIncomplete(f) {
    if (String(f.operator || "").toLowerCase() === "isnull") return false;
    var v = f.value;
    return v === undefined || v === null || v === "" || (Array.isArray(v) && v.length === 0);
  }
  function dropIncomplete(filters) {
    var out = [];
    filters.forEach(function (f) {
      if (f && Array.isArray(f.filters)) {
        var inner = dropIncomplete(f.filters);
        if (inner.length) { var g = {}; Object.keys(f).forEach(function (k) { g[k] = f[k]; }); g.filters = inner; out.push(g); }
      } else if (f && !isIncomplete(f)) out.push(f);
    });
    return out;
  }

  // The filter group the platform's filter builder saves: {logic, filters}.
  function normalizeQuery(q) {
    var out = q && typeof q === "object" ? cloneClean(q) : {};
    out.logic = out.logic === "OR" ? "OR" : "AND";
    out.filters = dropIncomplete(Array.isArray(out.filters) ? out.filters : []);
    return out;
  }

  function normalizeConfig(config) {
    var cfg = config || {};
    return {
      title: (typeof cfg.title === "string" && cfg.title.trim()) || "Records",
      module: typeof cfg.module === "string" && cfg.module.trim() ? cfg.module.trim() : null,
      query: normalizeQuery(cfg.query),
    };
  }

  // POST /api/query/<module> body: a count, never rows.
  function buildCountQuery(config) {
    var c = normalizeConfig(config);
    return {
      logic: c.query.logic,
      filters: c.query.filters,
      aggregates: [{ operator: "countdistinct", field: "*", alias: "total" }],
    };
  }

  // The count from a query response, or null when the answer is not a count.
  function parseCount(resp) {
    var data = resp && resp.data !== undefined && resp.status !== undefined ? resp.data : resp;
    var members = data && data["hydra:member"];
    if (!Array.isArray(members) || members.length !== 1) return null;
    var total = members[0] && members[0].total;
    if (typeof total === "string" && /^\\d+$/.test(total)) total = Number(total);
    return typeof total === "number" && isFinite(total) && total >= 0 && Math.floor(total) === total ? total : null;
  }

  // Short analyst-facing text for a failed request: no status codes, no paths.
  function describeError(err) {
    var status = err && typeof err.status === "number" ? err.status : null;
    if (status === 401 || status === 403 || status === 404) return "No access to this module, or it is not available.";
    if (status === null || status <= 0) return "Could not reach the platform.";
    return "The platform could not count these records.";
  }

  return { normalizeQuery: normalizeQuery, normalizeConfig: normalizeConfig, buildCountQuery: buildCountQuery,
           parseCount: parseCount, describeError: describeError };
});
"""

_VIEW_CTRL = """/* Copyright start
   MIT License
   Copyright (c) 2026 Your Team
   Copyright end */
"use strict";
// VIEW controller (thin). The controller name is <name><version digits>DevCtrl; `widget bump`
// rewrites the digits, never edit them by hand. Rules live in widgetAssets/js/__NAME__.js.
(function () {
  angular.module("cybersponse").controller("__NAME____DIGITS__DevCtrl", __NAME____DIGITS__DevCtrl);

  __NAME____DIGITS__DevCtrl.$inject = ["$scope", "$http", "$timeout", "$window", "API", "config"];

  function __NAME____DIGITS__DevCtrl($scope, $http, $timeout, $window, API, config) {
    var pass = 0; // the newest refresh wins; an older answer landing late is dropped
    $scope.title = (config && config.title) || "Records";
    $scope.loading = true;
    $scope.needsConfig = false;
    $scope.count = null;
    $scope.error = "";
    $scope.refresh = refresh;

    // widgetAssets JS is injected in parallel and runs in arrival order on a real box, so the
    // logic global may not exist yet when this controller starts: wait for it, never assume it.
    function whenLogic(done, tries) {
      var logic = $window.__CAP__Logic;
      if (logic) return done(logic);
      if ((tries || 0) > 50) { $scope.loading = false; $scope.error = "The widget did not finish loading."; return; }
      $timeout(function () { whenLogic(done, (tries || 0) + 1); }, 100);
    }

    function refresh() {
      whenLogic(function (logic) {
        var cfg = logic.normalizeConfig(config);
        $scope.title = cfg.title;
        $scope.needsConfig = !cfg.module;
        if ($scope.needsConfig) { $scope.loading = false; return; }
        var mine = ++pass;
        $scope.loading = true;
        $scope.error = "";
        $http.post(API.QUERY + cfg.module, logic.buildCountQuery(cfg)).then(
          function (resp) {
            if (mine !== pass) return;
            var n = logic.parseCount(resp);
            $scope.count = n;
            if (n === null) $scope.error = "The platform returned an unexpected answer.";
            $scope.loading = false;
          },
          function (err) {
            if (mine !== pass) return;
            $scope.count = null;
            $scope.error = logic.describeError(err || {});
            $scope.loading = false;
          }
        );
      });
    }

    refresh();
  }
})();
"""

_VIEW_HTML = """<!-- Copyright start
   MIT License
   Copyright (c) 2026 Your Team
   Copyright end -->
<div class="__NAME__-view" data-testid="__NAME__-view">
  <h5 class="widget-title" data-testid="__NAME__-title">{{ title }}</h5>
  <div data-ng-if="needsConfig" data-testid="__NAME__-needs-config">Choose a module in the widget settings.</div>
  <div data-ng-if="!needsConfig && loading" data-testid="__NAME__-loading">Loading...</div>
  <div data-ng-if="!needsConfig && !loading && error" data-testid="__NAME__-error">{{ error }}</div>
  <div data-ng-if="!needsConfig && !loading && !error">
    <div style="font-size: 48px; line-height: 1.1;" data-testid="__NAME__-count">{{ count }}</div>
  </div>
  <button type="button" class="btn btn-sm btn-default" data-ng-click="refresh()" data-ng-disabled="loading"
          data-testid="__NAME__-refresh" aria-label="Refresh">
    <i class="icon icon-refresh"></i>
  </button>
</div>
"""

_EDIT_CTRL = """/* Copyright start
   MIT License
   Copyright (c) 2026 Your Team
   Copyright end */
"use strict";
// EDIT controller (thin), opened by the platform as a $uibModal. `config` and
// $uibModalInstance are modal LOCALS, so they are in $inject (never $injector.get).
//
// The platform opens the modal with a COPY of the saved config and REPLACES the saved config
// with what the modal closes with. That copy holds the platform's own keys (wid ties the save
// to this widget on the dashboard), so $scope.config starts from it and is what we close with.
(function () {
  angular.module("cybersponse").controller("edit__CAP____DIGITS__DevCtrl", edit__CAP____DIGITS__DevCtrl);

  edit__CAP____DIGITS__DevCtrl.$inject = ["$scope", "$state", "$timeout", "$uibModalInstance", "appModulesService", "Entity", "config"];

  function edit__CAP____DIGITS__DevCtrl($scope, $state, $timeout, $uibModalInstance, appModulesService, Entity, config) {
    $scope.page = $state && $state.params ? $state.params.page : undefined;
    $scope.config = angular.extend({ title: "", module: null, query: { logic: "AND", filters: [] } }, config);
    $scope.modules = [];
    $scope.fields = {}; // field name -> field, for the filter builder
    $scope.fieldsArray = [];
    $scope.fieldsError = "";

    $scope.loadFields = function () {
      var module = $scope.config.module;
      if (!module) return;
      $scope.fieldsError = "";
      var entity = new Entity(module);
      // Always end the chain: an unhandled rejection shows up as a console error.
      return entity.loadFields().then(
        function () {
          $scope.fields = entity.fields;
          $scope.fieldsArray = entity.getFormFieldsArray();
          // The builder fills its field list only on this event.
          $timeout(function () { $scope.$broadcast("conditional:fieldListChanged"); }, 0);
        },
        function () { $scope.fields = {}; $scope.fieldsArray = []; $scope.fieldsError = "The fields of this module could not be loaded."; }
      );
    };
    $scope.onModuleChange = function () {
      $scope.config.query = { logic: "AND", filters: [] }; // filters belong to the module they were built for
      $scope.loadFields();
    };

    $scope.canSave = function () { return !!$scope.config.module; };
    $scope.save = function () {
      var form = $scope["edit__CAP__Form"];
      if (form && form.$invalid) { form.$setTouched(); return; }
      if (!$scope.canSave()) return;
      $uibModalInstance.close($scope.config);
    };
    $scope.cancel = function () { $uibModalInstance.dismiss("cancel"); };

    appModulesService.load(true).then(function (mods) {
      $scope.modules = (mods || []).filter(function (m) { return m && m.type && !m.system; });
      $scope.loadFields();
    });
  }
})();
"""

_EDIT_HTML = """<!-- Copyright start
   MIT License
   Copyright (c) 2026 Your Team
   Copyright end -->
<form data-ng-submit="save()" name="edit__CAP__Form" class="noMargin" novalidate data-testid="__NAME__-cfg-form">
  <div class="modal-header">
    <h3 class="modal-title col-md-9">__TITLE__ - Settings</h3>
    <button type="button" class="close" data-ng-click="cancel()" data-dismiss="modal" aria-label="Close"
            data-testid="__NAME__-cfg-close">
      <div aria-hidden="true" class="version-button">+</div>
    </button>
  </div>
  <div class="modal-body">
    <div class="form-group">
      <label class="control-label" for="__NAME__-title">Title</label>
      <input id="__NAME__-title" type="text" class="form-control" data-ng-model="config.title"
             data-testid="__NAME__-cfg-title">
    </div>
    <div class="form-group">
      <label class="control-label" for="__NAME__-module">Data source <span class="text-danger">*</span></label>
      <select id="__NAME__-module" class="form-control" data-ng-model="config.module" data-ng-change="onModuleChange()"
              data-ng-options="m.type as m.name for m in modules | orderBy: 'name'" required
              data-testid="__NAME__-cfg-module">
        <option value="">Select an Option</option>
      </select>
    </div>
    <div data-ng-if="config.module">
      <h6>Filter Criteria</h6>
      <div class="text-danger" data-ng-if="fieldsError">{{ fieldsError }}</div>
      <div data-cs-conditional
           data-ng-if="fieldsArray.length > 0"
           data-fields="fields"
           data-mode="'queryFilters'"
           data-ng-model="config.query"
           data-enable-nested-filter="true"
           data-parent-form="edit__CAP__Form"
           data-enable-expression="(page==='dashboard' || page==='reporting')"
           data-reset-field="config.module"
           data-show-uuid="true"
           data-form-name="'edit__CAP__Form'"></div>
    </div>
  </div>
  <div class="modal-footer">
    <button type="submit" class="btn btn-sm btn-primary" id="widget-edit-save" data-testid="__NAME__-cfg-save">
      <i class="icon icon-check margin-right-sm"></i>Save
    </button>
    <button type="button" class="btn btn-sm btn-default" id="widget-edit-cancel" data-ng-click="cancel()"
            data-testid="__NAME__-cfg-cancel">
      <i class="icon icon-close margin-right-sm"></i>Close
    </button>
  </div>
</form>
"""

# The platform asks every widget for widgetAssets/locales/en.json. Without the file it is served the app
# shell (HTML), and logs 'file for the "en" language contains invalid JSON' on every load.
_LOCALE = """{
  "__NAME__": {
    "TITLE": "__TITLE__"
  }
}
"""

_LOGIC_TEST = """"use strict";
// Runs with plain jest: `npx jest` in this folder. No Angular, no appliance.
const L = require("../widget/widgetAssets/js/__NAME__.js");

describe("buildCountQuery", () => {
  test("is a count aggregate over the saved filter group, never a row read", () => {
    const filter = { field: "status", operator: "neq", value: "/api/3/picklists/closed" };
    const q = L.buildCountQuery({ module: "alerts", query: { logic: "OR", filters: [filter] } });
    expect(q).toEqual({ logic: "OR", filters: [filter],
      aggregates: [{ operator: "countdistinct", field: "*", alias: "total" }] });
  });

  test("no filter counts every record", () => {
    expect(L.buildCountQuery({ module: "alerts" }).filters).toEqual([]);
  });

  test("drops Angular bookkeeping keys from the filters", () => {
    const q = L.buildCountQuery({ module: "alerts", query: { filters: [{ field: "a", operator: "eq", value: 1, $$hashKey: "x" }] } });
    expect(q.filters).toEqual([{ field: "a", operator: "eq", value: 1 }]);
  });
});

describe("incomplete filter conditions", () => {
  test("a condition with no value is ignored, an is-null test is kept, an emptied group is dropped", () => {
    const q = L.buildCountQuery({ module: "alerts", query: { filters: [
      { field: "type", operator: "eq", value: "" },
      { field: "sev", operator: "eq", value: "/api/3/picklists/x" },
      { field: "src", operator: "isnull", value: "" },
      { logic: "OR", filters: [{ field: "a", operator: "in", value: [] }] },
    ] } });
    expect(q.filters.map((f) => f.field)).toEqual(["sev", "src"]);
  });
});

describe("parseCount", () => {
  test("reads the total, and returns null (never 0) for anything that is not a count", () => {
    expect(L.parseCount({ "hydra:member": [{ total: 7 }] })).toBe(7);
    expect(L.parseCount({ "hydra:member": [{ total: "7" }] })).toBe(7);
    expect(L.parseCount({ "hydra:member": [] })).toBeNull();
    expect(L.parseCount({ "hydra:member": [{ total: -1 }] })).toBeNull();
    expect(L.parseCount(undefined)).toBeNull();
  });
});

describe("describeError", () => {
  test("is short analyst text with no status codes", () => {
    expect(L.describeError({ status: 403 })).toMatch(/No access/);
    expect(L.describeError({ status: 500 })).not.toMatch(/500/);
    expect(L.describeError({})).toMatch(/Could not reach/);
  });
});
"""

_PACKAGE_JSON = """{
  "name": "__NAME__-widget",
  "private": true,
  "scripts": { "test": "jest" },
  "devDependencies": { "jest": "^29.7.0" }
}
"""


def scaffold_widget_dir(directory: str | Path, name: str, title: str) -> dict[str, Any]:
    """Write a working single-module count widget into an empty directory.

    The widget follows the platform's patterns (version-digit controller names, the injected
    config carried through the edit modal, the platform filter builder, a pure logic file with a
    jest test) and passes ``lint_widget_dir``. Refuses a non-empty directory.
    """
    if not NAME_RE.match(name or ""):
        raise ValueError("name must be camelCase letters and digits, starting lowercase, for example 'openAlertCount'")
    # Absolute, because a relative path resolves against the MCP server's folder, not the agent's.
    dest = Path(directory).expanduser().resolve()
    if dest.exists() and any(dest.iterdir()):
        raise ValueError(f"{dest} is not empty; scaffold into an empty or new directory")
    title = (title or name).strip()
    cap = name[:1].upper() + name[1:]
    subs = {"__NAME__": name, "__CAP__": cap, "__TITLE__": title, "__DIGITS__": "100"}

    def fill(text: str) -> str:
        for key, val in subs.items():
            text = text.replace(key, val)
        return text

    files = {
        "widget/info.json": _INFO,
        "widget/view.html": _VIEW_HTML,
        "widget/view.controller.js": _VIEW_CTRL,
        "widget/edit.html": _EDIT_HTML,
        "widget/edit.controller.js": _EDIT_CTRL,
        f"widget/widgetAssets/js/{name}.js": _LOGIC,
        f"tests/{name}.logic.test.js": _LOGIC_TEST,
        "widget/widgetAssets/locales/en.json": _LOCALE,
        "package.json": _PACKAGE_JSON,
    }
    written = []
    for rel, body in files.items():
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(fill(body), encoding="utf-8")
        written.append(rel)
    lint = lint_widget_dir(dest)
    return {"directory": str(dest), "name": name, "version": "1.0.0", "files": written, "lint": lint}
