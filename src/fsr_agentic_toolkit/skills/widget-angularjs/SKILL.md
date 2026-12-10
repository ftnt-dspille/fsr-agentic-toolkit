---
name: widget-angularjs
description: >-
  Write, lint, package and install FortiSOAR AngularJS widgets correctly: view and edit controllers,
  info.json, dependency injection, platform services, queries and aggregates, edit modals, theme and
  packaging. Use before writing or changing a widget's controller, template, info.json or assets, when a
  widget renders blank, saves nothing or shows a wrong number on a box, and before shipping any widget.
---

# FortiSOAR widget AngularJS

FortiSOAR runs widgets inside its own AngularJS 1.x app, with a RequireJS shell and a platform
`$injector`. Most failures are silent: a blank tile, a count that is wrong with no error, a save that
matches nothing. This skill is the behaviour and correctness guide. The rules that a file check can
see are enforced by the linter, and this guide tells you how to read what it says.

**Scope.** Behaviour and correctness only. How a widget should look (layout, buttons, theme-safe
styling) is `widget-design`. The toolkit's dashboard workflow (find, scaffold, deploy, place,
read back) is `widget-building`. Use those alongside this one.

## Tools first: lint before you ship

**Run the lint after every change, and always before you deploy or hand a widget back.** `lint_widget` is
always listed and needs no setup: it is offline and read-only.

- MCP: `lint_widget` with `path` = the widget folder (or a packaged `.tgz`).
- CLI, offline (no box needed): `fsr-agentic-toolkit call lint_widget '{"path": "<widget folder>"}'`
  (install with `pip install fsr-agentic-toolkit`).

The result is `{ok, errors[], warnings[]}`. Each finding has `rule`, `file`, `line`, `message` and
`kb` (the knowledgebase section the footgun comes from). How to act on it:

1. `ok: false` means at least one error. Fix every error. `deploy_widget` refuses to upload while
   any error stands.
2. Read every warning. Fix it, or be able to say why it is safe for this widget.
3. Look up the `rule` in `references/rules.md` for the cause and the fix. The message already says
   what to do; the rule entry says why it breaks on a box.
4. A finding you believe is a false positive: say so and show the line. Do not add an opt-out
   comment without reading the rule's test first.

Not every footgun is mechanical. `references/rules.md` marks each rule as `automated` (the lint
checks it) or `skill-only` (you check it by reading the code against `references/footguns.md`).

## Anatomy in one screen

```
<widgetName>/
  widget/
    info.json                       name, version, title, subTitle, compatibility, metadata (pages, contexts, view.enableFor)
    view.html + view.controller.js  what the user sees
    edit.html + edit.controller.js  the config modal (a $uibModal)
    widgetAssets/js/<name>.js       pure logic: no Angular, no DOM, no network (testable with jest)
    widgetAssets/locales/en.json    required by the platform, even if it is {}
  tests/                            jest for the logic file
```

Controller names are derived, never typed: `<name><digits>DevCtrl` and `edit<Name><digits>DevCtrl`,
where `<digits>` is the version with the dots removed (`1.0.0` gives `100`). A mismatch does not
error. The widget is blank. Change the version only with `bump_widget`, which rewrites the names in
step.

## Decision guide: what are you doing?

| You are... | Read |
|---|---|
| Writing or changing any controller | `references/services.md` (injection, the positional-locals trap) and the DI rules below |
| Querying data or counting | `references/services.md` (Query, Entity, Modules) and footguns C |
| Building the edit modal | footguns B |
| Rendering charts, lists or repeats | footguns F |
| Making a widget that reacts to the open record | footguns I, View Panel |
| Calling a connector or a playbook | footguns J |
| Writing tests | `references/testing.md` |
| Packaging or installing | `references/packaging.md` |
| Something renders blank or wrong | `references/footguns.md`, section A first |

## Load order and the modal shell

- SOAR injects `widgetAssets/**/*.js` in the order the files arrive, not the order of the `<script>` tags
  in `view.html` (which the platform ignores). A controller must not assume another file's global exists at
  construction time. Either keep the shared code in the same controller file, or wait for the global
  explicitly before use (footguns A, "asset loads in arrival order").
  This comes from the devkit's knowledgebase (observed on a FortiSOAR 7.6.5 box). It was not re-checked here:
  this change deployed nothing.
- The edit modal needs `modal-header`, `modal-body` and `modal-footer` regions (rule `edit-modal-shell`).
  Keep the form classes inside them.

## The rules that bite most

Each has a symptom, a cause and a fix. The full list, with the knowledgebase section for each, is in
`references/footguns.md`. The rule ids are the ones the lint reports.

1. **Blank widget, no error** (`controller-form`, `edit-controller-form`, `stale-version-ref`,
   `ng-controller-unregistered`, `view-root-ng-controller`). The controller name does not match the
   version digits, or the view puts `ng-controller` on its root. Fix: names from `bump_widget`; no
   `ng-controller` on the root element of `view.html`.
2. **Edit modal saves nothing, or the settings never persist** (`edit-close-drops-platform-config`,
   `edit-config-inject`, `edit-modal-locals-via-injector`, `save-no-validity-guard`). The modal closes
   with a hand-built object, so the platform's own keys (`wid`) are lost. Fix: extend the injected
   `config` (`angular.extend({}, config, {...})` or mutate `$scope.config`), inject `config` and
   `$uibModalInstance` by name, and return early on `$invalid`.
3. **The count is wrong, with no error** (`query-filter-no-logic`, `neq-drops-empty`,
   `date-filter-epoch`, `groupby-no-limit`). Filters without `logic` are dropped. `neq` drops records
   with an empty value. An epoch number as a date returns 0. A group-by stops at 30 groups. Fix:
   `logic: "AND"` beside `filters`, `nin` for "not X", ISO UTC strings for dates, `$limit` on
   group-bys. Then prove the number against an independent API count.
4. **Minified production only** (`inject-array`, `inject-param-mismatch`). Parameter names are stripped
   and the widget breaks only in production. Fix: a `$inject` array in the same order as the
   parameters, on both controllers.
5. **Leaks across re-mounts** (`websocket-no-destroy-cleanup`, `interval-no-cancel`). Each dashboard
   refresh adds another subscription or timer. Fix: `$scope.$on('$destroy', ...)` that unsubscribes,
   cancels intervals and destroys chart instances.
6. **Absolute host or CSS paths** (`absolute-host-url`, `broken-asset-path`). They break on any other
   box or under a sub-path. Fix: proxy-relative `/api/3/...`, and asset paths relative to the widget.
7. **Asset breaks the page** (`umd-anonymous-define`). Any `define()` call in an asset is rejected by
   the platform's RequireJS shell, even inside a UMD guard. Fix: a plain global plus CommonJS for jest.
8. **Theme breaks on one of three surfaces** (`fixed-colour`, `light-surface-class`,
   `unscoped-generic-css`). The theme has light, steel and dark. Fix: inherit colours, scope every
   selector under the widget root class.
9. **Not accepted by Content Hub** (`copyright-header-missing`, `file-not-world-readable`,
   `subtitle-capitalization`, `published-date-iso`). Fix: the MIT block on every file, `chmod -R a+r`
   before packing, `subTitle` with a capital T, `published_date` as an integer.
10. **Connector or playbook call goes to the wrong place** (`connector-null-configid`,
    `trigger-endpoint-misuse`). A null `configId` picks an arbitrary configuration. The trigger URL is
    keyed by the route, not the playbook uuid. Fix: resolve the configuration first; use the route.

## Dev loop

1. **Scaffold, do not start blank.** `scaffold_widget` takes `directory` (an empty folder), `name` (camelCase)
   and `title`. It writes a skeleton that is lint-clean. Keep its patterns.
2. **Logic first.** Put the calculation in `widgetAssets/js/<name>.js`, pass `now` in as an argument,
   and test it with jest (`references/testing.md`).
3. **Lint after every edit.** `lint_widget`. Errors block; read the warnings.
4. **Bump with the tool, never by hand.** `bump_widget` (`patch` by default) renames the controllers and
   the template references together.
5. **Deploy to an experimental box only.** `deploy_widget` lints first and uploads nothing on error.
   A stable or customer box is not a test target.
6. **Read it back.** `verify_widget` with `expect_version`, then place the tile on a test dashboard and
   `read_dashboard_widget`: the placement and its settings must both be there after a reload.
7. **See it.** `verify_widget` with `render: true` returns the tile text, a screenshot, and any
   failing requests or console errors from the widget. Read the screenshot; a `widget_problems` entry
   or a low-contrast text finding fails the check.
8. **Prove the numbers.** Count the same thing independently through the API and compare each module
   and the total. Change a setting and check the number moves.

## Pre-ship checklist

- [ ] `lint_widget` returns `ok: true`, and each warning is fixed or justified in the reply.
- [ ] Controller names match the version digits (`bump_widget` was used for any version change).
- [ ] Each controller has a `$inject` in parameter order; no `$scope.$on` missing for timers or sockets.
- [ ] The edit modal extends the injected `config`, saves through a validity check, and closes with the result.
- [ ] Every query has `logic` beside `filters`, uses `nin` for "not X", ISO dates, and a `$limit` on group-bys.
- [ ] The widget's total equals an independent API count, per module and summed.
- [ ] No absolute host URLs, no fixed colours, no unscoped selectors, no `define()` in any asset.
- [ ] Copyright block on every file; `chmod -R a+r` before packing; `info.json` has `subTitle` and an integer `published_date`.
- [ ] Jest passes for the logic file; a test for a fix fails without the fix.
- [ ] `verify_widget` and `read_dashboard_widget` on an experimental box, and a rendered check that
      shows no console errors or failed requests from the widget.
- [ ] You can name what was not proved: a harness or mock run renders the local source, not the
      installed widget on a live dashboard.

## Standalone use (no devkit repo)

Everything above works with `pip install fsr-agentic-toolkit` and a FortiSOAR API key, with no
checkout of the widget devkit. The lint, scaffold, bump, deploy and verify tools are in the toolkit.
Things that need the devkit repo: its make targets (`make test-unit`, `make ship-verify`), its
Playwright harness, and its `lint-angular` and `lint-testids` scripts. Where this guide says "devkit",
read it as optional. The `kb` section numbers in findings point into the devkit's
`KNOWLEDGEBASE.md`; without that file the `why` text in `references/rules.md` carries the same reason.

## Reference files

- `references/rules.md`: every rule (automated and skill-only) with its knowledgebase section, severity and reason.
- `references/footguns.md`: symptom, cause and fix for each footgun, grouped by what the user sees.
- `references/services.md`: the platform services, how to inject them, and the query and record APIs.
- `references/testing.md`: jest for the logic, the controller test harness, what proves a widget works.
- `references/packaging.md`: info.json, the package, the install path and the publish check.
- `references/traceability.md`: which knowledgebase sections each file covers, and what is not covered.
