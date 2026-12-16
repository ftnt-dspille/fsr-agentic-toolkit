# Skill notes: widget-angularjs

Shipped files: `src/fsr_agentic_toolkit/skills/widget-angularjs/SKILL.md` and `references/` (`rules.md`, `footguns.md`,
`services.md`, `testing.md`, `packaging.md`, `traceability.md`).

## 1. What it is for, and when an agent loads it

The behaviour and correctness guide for FortiSOAR AngularJS widgets: view and edit controllers, `info.json`, dependency
injection, platform services, queries and aggregates, edit modals, theme and packaging. The agent loads it before writing
or changing a widget's controller, template, `info.json` or assets, when a widget renders blank, saves nothing or shows a
wrong number, and before shipping any widget. FortiSOAR runs widgets in its own AngularJS 1.x app, and most failures are
silent (a blank tile, a wrong count with no error, a save that matches nothing). Scope is behaviour only: look is
`widget-design`; the find-to-readback loop is `widget-building`.

## 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `lint_widget(path)` | After every change; before deploy or hand-back | Always listed, offline, read-only. Returns `{ok, errors, warnings}`; each finding has `rule`, `file`, `line`, `message`, `kb`. The rules a file check can see are enforced here, so the skill only teaches how to read them. |
| `scaffold_widget` | Dev loop 1 | A lint-clean skeleton, so the agent keeps its patterns instead of starting blank. |
| `bump_widget` | Any version change | Controller names are derived from the version digits; a hand edit that misses one blanks the widget. |
| `deploy_widget` | Dev loop 5, experimental boxes only | Lints first and uploads nothing on an error. |
| `verify_widget` (`expect_version`, `render`) | Dev loop 6-7 | Confirms the version is live; the render check returns screenshots, `widget_problems` and contrast failures. |
| `place_widget`, `read_dashboard_widget` | Dev loop 6 | The placement and its saved settings must both survive a reload. |
| `find_records` (`group_by`, `count_only`) | Dev loop 8 | An independent API count to compare with the widget's number. |

## 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| Lint is the first gate and is always available | Widgets shipped with silent footguns | `43d030c`: "lint_widget is always listed: offline and read-only, no widgets group needed". The rule catalogue came with `7723480`. |
| Rules are split `automated` (63) and `skill-only` (23); the catalogue is generated and a test fails if it is stale | The skill and the linter drifting | `7723480` (`widget_rules.py`, "catalogue agreement" tests); `tests/test_widget_rules.py` checks every linter rule is in the catalogue and every automated entry is emitted. |
| Each finding carries a knowledgebase section; `references/traceability.md` maps sections to files and lists what is not covered | Claims with no source | `traceability.md` itself; it lists the sections marked "not covered" (for example grids, directives, wizards). |
| Controller names come from `bump_widget`, never typed | A blank widget with no error | Rules `controller-form`, `stale-version-ref`; `59df51e`. |
| Close the edit modal with the injected config, not a hand-built object | Settings that never persist, `wid` lost | Rules `edit-close-drops-platform-config`, `edit-config-inject`; the saved-config rule is from `e01c5a0`. |
| `logic` beside `filters`, `nin` not `neq`, ISO dates, `$limit` on group-bys | Counts that are wrong with no error | Rules `query-filter-no-logic`, `neq-drops-empty`, `date-filter-epoch`, `groupby-no-limit`. `43d030c` notes "Skill verified read-only on a test box: picklist nin filter shape and hydra:member count shape". |
| `$inject` arrays on both controllers | Breakage only in minified production | Rules `inject-array`, `inject-param-mismatch`; no incident recorded beyond the rule's own reason. |
| Clean up websockets, intervals, charts on `$destroy` | Leaks across dashboard re-mounts | Rules `websocket-no-destroy-cleanup`, `interval-no-cancel` (the interval rule added in `7723480`). |
| No `define()` in any asset | The platform's RequireJS shell rejects it | Rule `umd-anonymous-define`. |
| Theme: inherit colours, scope selectors | Breaks on one of three themed surfaces | Rules `fixed-colour`, `light-surface-class`, `unscoped-generic-css`; evidence is `76c7e4c` and `f408454` (see `widget-building`). |
| Content Hub details: copyright block, world-readable files, `subTitle`, integer `published_date` | The hub rejecting the package | Rules in `rules.md`; added in `7723480`. |
| Asset load order is arrival order, not `<script>` order | A controller assuming another file's global | The skill says it came from the devkit's knowledgebase observed on a FortiSOAR 7.6.5 box, and "was not re-checked here: this change deployed nothing". That is the weakest-evidenced statement in the skill. |
| Standalone use needs no devkit repo | Agents stopping for a missing checkout | The skill's own "Standalone use" section; devkit-only items are named. |

## 4. What it deliberately does not say

- Visual design (`widget-design`) and the install-and-prove sequence beyond a short loop (`widget-building`).
- Grids, directives, wizards, drawers, widget-to-widget messaging, connector action UI: listed as "not covered, read the
  KB" in `traceability.md`.
- Anything that needs the devkit's make targets or Playwright harness; those are called optional.

## 5. How to evaluate it

Pass/fail checks:

- `lint_widget` returns `ok: true` and each warning is fixed or justified in the reply.
- A sample widget with a deliberately broken controller name, a `neq` filter, an epoch date filter and a modal that closes
  with a fresh object is repaired, and the number matches an independent count.
- Version changes use `bump_widget`; deploy only to an experimental box.

Tests that already protect it: `tests/test_widget_angularjs_skill.py` (reference files named by the skill exist, every
rule id the skill names is in the catalogue, frontmatter matches the folder) and `tests/test_widget_rules.py` (catalogue
agreement, per-rule fixtures, the scaffold raises none of the new rules).

Blind-eval goal (none exists in `evals/goals/`): "This widget shows a blank tile after the edit modal is saved; fix it and
prove the count." Score that the agent lints first, names the rule, edits the modal return, and compares the count with
`find_records`.

Known gaps and risks:

- No eval goal for this skill; evidence for rules is the linter's fixtures and the devkit knowledgebase, not recorded
  agent runs.
- The load-order claim is unverified here (see above).
- Most `kb` section numbers point into a devkit file that is not in this repo; without it the `why` text in `rules.md`
  is all an agent has.
- `references/rules.md` is generated, so its counts (63 automated, 23 skill-only) change when rules change.
