"""Mutation test of the toolkit lint_widget (run by hand: python tests/widget_lint_mutation.py <scaffold> <outdir>): seed one known bug at a time into a
lint-clean scaffold and record which rule (if any) fires. Misses are findings, not failures."""
import re
import shutil
import sys
from pathlib import Path

from fsr_agentic_toolkit.widget_kit import lint_widget_dir

BASE = Path(sys.argv[1])
W = "widget/"
# (name, file, old-regex-or-None(append), replacement, kind)
# kind: "bug" = a defect that breaks the widget on a box; the lint SHOULD block it (error)
#       "smell" = worth a warning
M = [
 ("edit closes with a hand-built object (the wid bug)", W+"edit.controller.js", r"\$uibModalInstance\.close\(\$scope\.config\)", "$uibModalInstance.close({title: $scope.config.title, module: $scope.config.module})", "bug"),
 ("edit controller does not inject config", W+"edit.controller.js", r', "config"\];', '];', "bug"),
 ("edit gets $uibModalInstance via $injector", W+"edit.controller.js", r'"\$uibModalInstance", ', '', "bug"),
 ("AMD define branch in the logic file", W+"widgetAssets/js/openAlerts.js", r'if \(root\) root\.OpenAlertsLogic = api;', 'if (typeof define === "function" && define.amd) define([], function(){return api;}); if (root) root.OpenAlertsLogic = api;', "bug"),
 ("query sent without logic", W+"widgetAssets/js/openAlerts.js", r'      logic: c\.query\.logic,\n', '', "bug"),
 ("view $inject not an array", W+"view.controller.js", r'openAlerts100DevCtrl\.\$inject = \[[^\]]*\];', '', "bug"),
 ("info.json title missing", W+"info.json", r'  "title": "Open Alerts",\n', '', "bug"),
 ("info.json version not semver", W+"info.json", r'"version": "1.0.0"', '"version": "1.0"', "bug"),
 ("unbalanced div in view.html", W+"view.html", r'</button>\n</div>', '</button>\n', "bug"),
 ("ng-controller not registered", W+"view.html", r'class="openAlerts-view"', 'class="openAlerts-view" data-ng-controller="ghost100DevCtrl"', "bug"),
 ("script src to a missing file", W+"view.html", r'</div>\s*$', '<script src="widgetAssets/js/missing.js"></script></div>', "bug"),
 ("controller version stale vs info.json", W+"info.json", r'"version": "1.0.0"', '"version": "1.0.1"', "bug"),
 ("subTitle not sentence case", W+"info.json", r'"subTitle": "A count', '"subTitle": "a count', "bug"),
 ("absolute host in a request", W+"view.controller.js", r'"use strict";', '"use strict"; var _h = "https://soar.example.com/api/3/alerts";', "smell"),
 ("lab IP literal", W+"view.controller.js", r'"use strict";', '"use strict"; var _ip = "' + ".".join(["10", "20", "30", "40"]) + '";', "smell"),  # noqa: FLY002 (no address literal in tracked files)
 ("root height 100vh", W+"view.html", r'class="openAlerts-view"', 'class="openAlerts-view" style="height:100vh"', "smell"),
 ("emoji in analyst text", W+"view.html", r'Loading\.\.\.', 'Loading... \U0001F680', "smell"),
 ("em dash in analyst text", W+"view.html", r'Loading\.\.\.', 'Loading — please wait', "smell"),
 # Semantic bugs the lint is NOT expected to see: recorded to measure the honest ceiling.
 ("SEMANTIC: neq used for a 'not closed' filter", W+"widgetAssets/js/openAlerts.js", r'filters: c\.query\.filters,', 'filters: c.query.filters.concat([{field:"status.itemValue",operator:"neq",value:"Closed"}]),', "semantic"),
 ("SEMANTIC: failure shown as zero", W+"view.controller.js", r'\$scope\.error = [^;]*;', '$scope.count = 0;', "semantic"),
 ("SEMANTIC: module hardcoded", W+"widgetAssets/js/openAlerts.js", r'module: typeof cfg\.module[^\n]*\n', 'module: "alerts",\n', "semantic"),
 ("SEMANTIC: stale answer can overwrite (no pass guard)", W+"view.controller.js", r'if \(p !== pass\) return;', '', "semantic"),
]

rows = []
for name, f, old, new, kind in M:
    d = Path(sys.argv[2]) / re.sub(r"\W+", "_", name)[:40]
    shutil.rmtree(d, ignore_errors=True); shutil.copytree(BASE, d)
    p = d / f; s = p.read_text(); applied = True
    if old is None: s2 = s + new
    else:
        s2, n = re.subn(old, new, s, count=1, flags=re.MULTILINE)
        applied = n > 0
    if not applied:
        rows.append((kind, name, "NOT APPLIED", [])); continue
    p.write_text(s2)
    r = lint_widget_dir(str(d))
    errs = sorted({e["rule"] if isinstance(e, dict) else str(e) for e in r["errors"]})
    warns = sorted({w["rule"] if isinstance(w, dict) else str(w) for w in r["warnings"]})
    verdict = "BLOCKED" if errs else ("warned" if warns else "MISSED")
    rows.append((kind, name, verdict, errs or warns))

for kind in ("bug", "smell", "semantic"):
    sub = [r for r in rows if r[0] == kind]
    print(f"\n== {kind}")
    for _, n, v, rules in sub: print(f"  {v:11} {n}  {rules}")
    print("  ->", {v: sum(1 for r in sub if r[2] == v) for v in ("BLOCKED", "warned", "MISSED", "NOT APPLIED")})
