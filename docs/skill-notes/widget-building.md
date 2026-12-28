# Skill notes: widget-building

One skill since the three widget skills (`widget-building`, `widget-angularjs`, `widget-design`) were combined: all three matched
any widget request, and an agent picking one missed the others. The detail moved to `references/`, read when a step needs it.

Shipped files: `src/fsr_agentic_toolkit/skills/widget-building/SKILL.md` and `reference.md` (numbered sections the
checklist points at).

## 1. What it is for, and when an agent loads it

Build, test and validate a custom FortiSOAR widget: `info.json`, the view and edit controllers, a dashboard or View Panel
tile. The agent loads it when someone needs a visualization the built-in dashboard builder cannot give (for example a
count across several modules), when creating or changing a widget, or when checking that a widget works on a box before
calling it done. It is the toolkit loop (find, scaffold, lint, deploy, verify, place, read back, render, prove the
numbers). Behaviour rules live in `references/footguns.md` and `references/services.md`; the look in `references/design.md`; a whole dashboard in
`dashboard-building`.

## 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `find_widgets` | 1 | Is a widget needed at all? Built-in widgets each bind to one module; a number across modules needs a custom one. |
| `survey_box` | 2 | The real field names and picklist values to design the query from. For a module with many fields, name the fields in `goal`; a large module shows only the goal's fields plus required ones. |
| `find_records` (`group_by`, `top`) | 2, 8 | Checks a query on the box before coding, and is the independent count to compare with the widget (it handles the 30-group default and the 5000 cap). |
| `describe_module` | 2 | Explore a module's fields while designing. |
| `scaffold_widget` | 3 | A lint-clean skeleton with the platform patterns, not a blank folder. |
| `lint_widget` | 5, after every change | Offline, read-only; catches bugs that pass tests and fail on a box. |
| `bump_widget` | Any version change | Version and controller names must move together; a hand edit that misses one blanks the widget. |
| `deploy_widget` | 6 | Lints first, packs, uploads, publishes, waits until live; uploads nothing on a lint error. Experimental boxes only. |
| `verify_widget(expect_version)` | 6 | Reads the installed widget back and confirms that version is live. |
| `place_widget`, `read_dashboard_widget` | 6 | Put it on a test dashboard; after the tile is opened, settings saved and the page reloaded, `has_wid` and `has_settings` must both be true. |
| `verify_widget(render=true, edit=true)` | 7 | Headless-browser render: page text, tile and settings screenshots, `widget_problems`, and text-contrast failures. Needs the `render` extra and Chromium. |
| `update_dashboard` (`remove_widget`), `update_view_layout` | Version swap, record-page widget | Remove an old placement; place a record-page widget on a custom template. |
| `create_dashboard` via `dashboard-building` | Whole dashboards | The skill hands off rather than repeating that workflow. |

## 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| Edit with file tools, never shell loops, sed or heredocs | A locked-down session refuses the script; reviewers cannot follow it | Skill text; the same rule is in `connector-building` (`7089535`). |
| Never edit the version or controller names by hand; use `bump_widget` | A blank widget with no error | `59df51e`: "bump_widget tool and deploy_widget auto-bump: version and controller names move together, never hand-edited". |
| The edit modal returns the config it was given (`$scope.config`) | Saves match nothing and settings never persist | `reference.md` section 4: "passes every unit test and the harness; only `lint_widget` and a real dashboard catch it". Led to the saved-config lint rule (`e01c5a0`). |
| Filters need `logic` beside `filters` | The platform silently ignores the filters | `563ea20` ("query-filter-no-logic names the right line"); catalogue rule `query-filter-no-logic`. |
| "Not X" is `nin`, never `neq` | `neq` drops records with an empty value (the reference cites 15 returned where 34 were right) | `reference.md` section 2, with a worked count. Lint rule `neq-drops-empty`. |
| Date filters are ISO UTC strings, never epoch | An epoch number returns 0 with no error; a float is an HTTP 500 | `4ab7459`: "date-filter-epoch lint". |
| Group-by needs `$limit` in the URL; the platform returns 30 groups silently | Counts that are wrong with no error (43 values summed to 31 of 44 records) | `7f7d516`: the group-by asks for every group (the platform returns 30 by default), and lint warns on a group-by with no `$limit`. |
| Two metadata shapes for picklists (`picklists` vs `picklist`) | A group-by on the plain field name (HTTP 400) | `a3cf00b`: "picklist metadata shape warning"; reference section 2 cites a real widget that treated every picklist as text. |
| Drop value-less filter conditions before querying | The builder saves a condition with no value; the tile shows 0 as if there were no records | `a3cf00b` and reference 4a ("passed lint, jest and an independent API count, and failed on a real dashboard"). |
| A View Panel widget reads `$state.params`, never the address | A record-page widget on the wrong record | `50c88bd`: lint warns when a View Panel widget never reads `$state.params`. |
| Render check with contrast measurement | Pale labels on a near-white section in the dark settings modal passed lint, tests and the API count | `76c7e4c`; `f408454` made `light-surface-class` a warning and `fixed-colour` the error, because a panel class alone was shown not to be proof on a real box. |
| `render=true` reports `widget_problems`, tile-only screenshot, settings form | A widget that loads but logs console errors or fails requests | `95c4104`, `3f2b4a5`. |
| Never install on a stable-role box | Putting test code on a customer demo | Stated in the skill; no incident is recorded. |
| Prove the numbers independently through the API | A widget that draws but shows the wrong total | Skill "Prove it"; the lint plus count checks were each introduced after cold-agent runs (`75236e7`). |
| Show a failed module as failed, never 0; no total if all fail | 403 reads as 0 | Skill failure-handling; reference notes a 403 "Access Denied" is returned instead of a 404. |

Decisions with no recorded evidence: no AI attribution lines and no lab details in shipped files (convention, not a
failure); the "a push never waits for other agents on the box" line was added by `8d3a007` with no body.

## 4. What it deliberately does not say

- AngularJS correctness details beyond the patterns above (`references/footguns.md`).
- Visual style (`references/design.md`).
- Content Hub packaging and publishing steps beyond deploy (`references/packaging.md`).
- Anything about widget catalogues or release; releases are a separate, user-requested step.

## 5. How to evaluate it

Pass/fail checks:

- `find_widgets` before building; `scaffold_widget` used, not a blank folder; `lint_widget` after each change and a clean
  `ok: true` before `deploy_widget`.
- Version changes only through `bump_widget`; deploy only to an experimental box.
- `verify_widget` with `expect_version`, then `read_dashboard_widget` with both flags true; a render with no
  `widget_problems`; the widget's total equal to an independent `find_records` count.
- The final answer says what was not proved.

Existing goal: `evals/goals/widget/prove_render.yaml` (`widget_prove_render`): proves an installed tile shows data using
`verify_widget(render=true)` without changing the dashboard. There is no goal that builds a new widget end to end.

Known gaps and risks:

- `reference.md` section 2 still says "`describe_module` shows 16 fields at a time (it reports `field_count`); page it
  with `offset`". That is out of date: it now pages by the output cap (about 59 alert fields a page, slim rows) and
  `match=` / `required_only=true` are the better narrowing.
- The reference says to use `update_dashboard` / `update_view_layout` only "if `tools` lists" them, with a pyfsr
  fallback. Since `acbcdcb` the dashboard and widget tools are listed by default, so that conditional is stale.
- `survey_box` now returns `data` only by default and, for a big module, only goal-named and required fields. The skill
  says to use it "for the fields and picklist values" without saying to put the field words in `goal`.
- No end-to-end build eval; the strongest evidence for most rules is commit subjects from cold-agent runs, which are not
  stored as transcripts in the repo.

## AngularJS behaviour (was the widget-angularjs skill)

Shipped files: `src/fsr_agentic_toolkit/skills/widget-building/SKILL.md` and `references/` (`rules.md`, `footguns.md`,
`services.md`, `testing.md`, `packaging.md`, `traceability.md`).

### 1. What it is for, and when an agent loads it

The behaviour and correctness guide for FortiSOAR AngularJS widgets: view and edit controllers, `info.json`, dependency
injection, platform services, queries and aggregates, edit modals, theme and packaging. The agent loads it before writing
or changing a widget's controller, template, `info.json` or assets, when a widget renders blank, saves nothing or shows a
wrong number, and before shipping any widget. FortiSOAR runs widgets in its own AngularJS 1.x app, and most failures are
silent (a blank tile, a wrong count with no error, a save that matches nothing). Scope is behaviour only: look is
`references/design.md`; the find-to-readback loop is the checklist in `SKILL.md`.

### 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `lint_widget(path)` | After every change; before deploy or hand-back | Always listed, offline, read-only. Returns `{ok, errors, warnings}`; each finding has `rule`, `file`, `line`, `message`, `kb`. The rules a file check can see are enforced here, so the skill only teaches how to read them. |
| `scaffold_widget` | Dev loop 1 | A lint-clean skeleton, so the agent keeps its patterns instead of starting blank. |
| `bump_widget` | Any version change | Controller names are derived from the version digits; a hand edit that misses one blanks the widget. |
| `deploy_widget` | Dev loop 5, experimental boxes only | Lints first and uploads nothing on an error. |
| `verify_widget` (`expect_version`, `render`) | Dev loop 6-7 | Confirms the version is live; the render check returns screenshots, `widget_problems` and contrast failures. |
| `place_widget`, `read_dashboard_widget` | Dev loop 6 | The placement and its saved settings must both survive a reload. |
| `find_records` (`group_by`, `count_only`) | Dev loop 8 | An independent API count to compare with the widget's number. |

### 3. Decisions and why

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

### 4. What it deliberately does not say

- Visual design (`widget-design`) and the install-and-prove sequence beyond a short loop (`widget-building`).
- Grids, directives, wizards, drawers, widget-to-widget messaging, connector action UI: listed as "not covered, read the
  KB" in `traceability.md`.
- Anything that needs the devkit's make targets or Playwright harness; those are called optional.

### 5. How to evaluate it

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

## House style (was the widget-design skill)

Shipped files: `src/fsr_agentic_toolkit/skills/widget-building/references/design.md` and `references/patterns.md` (the token block and
component snippets).

### 1. What it is for, and when an agent loads it

The house design style for FortiSOAR AngularJS widgets: layout, card and header structure, buttons, tables, tabs, forms,
badges and pills, empty, loading and error states, relative times, theme handling and CSS scoping. The agent loads it when
building, restyling or reviewing the look of a widget's `view.html` or `edit.html`, or when asked to make a widget look
good or match the other widgets. The goal in the skill's own words: new widgets look sleek and match the house style, not
stock FortiSOAR (Bootstrap `btn-*`, margin helpers, FA4 icons).

### 2. Tools it tells the agent to use

None. The skill names no toolkit tool. Its enforcement is indirect:

| Tool (not named in the skill) | What it checks of the design rules |
|---|---|
| `lint_widget` | `fixed-colour` (a literal colour in markup or CSS) is an error; `light-surface-class` and `unscoped-generic-css` are warnings. These cover the "tokens, not a palette" and "scope every selector" rules. |
| `verify_widget(render=true, edit=true)` | Measures the WCAG contrast of every visible text element on the tile and in the settings form against its composited background; below 3:1 sets `ok` false and `illegible_text` names the elements. |

Everything else in the review checklist (state components, buttons, status words, relative times, no raw IDs in the UI) is
manual.

### 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| Derive colours from the platform's theme tokens with `color-mix`; test on deepSea, dark, steel and light | A widget that is unreadable on one of the platform themes | The theme-contrast failure behind `76c7e4c` (pale labels on a near-white section in the dark settings modal passed lint, tests and the API count) and the follow-up `f408454`. The skill's token list itself has no recorded origin beyond the reference widgets. |
| One shared status palette, same hues in every widget | Inconsistent meaning of green/amber/red across widgets | Skill text only ("Decided house rules"). No dated decision record is in the repo. |
| Tinted primary buttons in panels; solid only in modal footers | Visual drift from the house style | Skill text only. |
| One widget-unique root class; every selector prefixed; no `!important`; no bare `.btn`/`table` selectors | Widget CSS leaking into, or being overridden by, the host page | Lint rule `unscoped-generic-css` mirrors it; the skill also cites existing widgets that break the rule. |
| Solid `color-mix` surfaces, not translucent `rgba` overlays | Popovers showing the content behind them | Skill text only. |
| Four distinct states (loading, empty, error, action feedback); loading never looks like empty | A panel that reads as "no data" while loading | Skill text only. |
| No raw JSON, IRIs, UUIDs, enum values or tool names in visible text | Internal identifiers shown to analysts | Skill text; the same analyst-facing-text rule appears in `widget-building` reference section 4. |
| No `$uibModal` for in-widget detail views; use an in-root overlay | A platform modal fighting the widget's own layout | Cites KB 7.0 (devkit knowledgebase, not in this repo). |
| Existing widgets that break these rules are retrofitted in a separate pass later | Rewriting every old widget at once | Stated in the skill as a decision; the retrofit itself is not tracked in this repo. |

The skill's history is short: it arrived as `fsr-widget-design` in `7723480`, was renamed `widget-design` in `43d030c`,
and had its description reworded in `faf30c6` so the FortiAgent skill scan raised no `quality.description_trigger`
finding. None of those commits records why a specific visual rule was chosen.

### 4. What it deliberately does not say

- Controller wiring, queries, saves and DI (`widget-angularjs`) and the build and prove loop (`widget-building`).
- Any specific colour for a brand beyond the status tokens and the platform's own theme variables.
- How to take pictures of a widget; screenshots go through the repo's documented picture process, not this skill.

### 5. How to evaluate it

Pass/fail checks (mostly visual, so partly manual):

- `lint_widget` shows no `fixed-colour` error and no `unscoped-generic-css` warning for the widget.
- `verify_widget(render=true, edit=true)` returns `ok: true` with no `illegible_text`, on at least the default theme.
- The review checklist in the skill passes: root class present, token-only colours, distinct loading/empty/error states,
  consistent badge wording, no raw IDs in visible text.
- The widget looks right on deepSea, dark, steel and light (needs screenshots on each theme).

Blind-eval goal (none exists in `evals/goals/`): "Restyle this widget to the house style" given a widget with a
hard-coded dark palette and unscoped selectors. Score with lint (the two rules above), the contrast render, and a short
checklist of the visual rules, with screenshots read by a reviewer.

Known gaps and risks:

- No eval goal covers this skill, and most rules have no automated check, so adherence cannot be scored from tool calls.
- Most decisions rest on the skill's own text, not a recorded run or incident; they are preferences, not corrections.
- Several references (KB 7.0, 7.5, 14.1, 25.8, 32.5) point into the devkit knowledgebase that is not in this repo.
- The skill says the harness lint blocks unprefixed selectors; that is the devkit harness, not the toolkit's
  `lint_widget`, which only warns (`unscoped-generic-css`).
