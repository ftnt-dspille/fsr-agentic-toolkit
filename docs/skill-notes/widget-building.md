# Skill notes: widget-building

Shipped files: `src/fsr_agentic_toolkit/skills/widget-building/SKILL.md` and `reference.md` (numbered sections the
checklist points at).

## 1. What it is for, and when an agent loads it

Build, test and validate a custom FortiSOAR widget: `info.json`, the view and edit controllers, a dashboard or View Panel
tile. The agent loads it when someone needs a visualization the built-in dashboard builder cannot give (for example a
count across several modules), when creating or changing a widget, or when checking that a widget works on a box before
calling it done. It is the toolkit loop (find, scaffold, lint, deploy, verify, place, read back, render, prove the
numbers). Behaviour rules live in `widget-angularjs`; the look in `widget-design`; a whole dashboard in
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

- AngularJS correctness details beyond the patterns above (`widget-angularjs` and `references/footguns.md`).
- Visual style (`widget-design`).
- Content Hub packaging and publishing steps beyond deploy (`widget-angularjs/references/packaging.md`).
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
