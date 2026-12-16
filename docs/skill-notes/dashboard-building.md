# Skill notes: dashboard-building

Shipped file: `src/fsr_agentic_toolkit/skills/dashboard-building/SKILL.md` (no reference files).

## 1. What it is for, and when an agent loads it

Build or change a FortiSOAR dashboard (or report) from installed widgets: pick widgets, lay them out in rows, give each the
settings it needs, and prove it renders. The agent loads it when asked to make a dashboard, put widgets on one, rearrange
one, or when a tile shows empty or a template placeholder. The practice: a dashboard is rows of columns of tiles, and a
tile shows nothing until it has the settings its widget's form requires, so find out what each widget needs first, copy
settings that already work on the box, and dry-run until nothing is missing.

## 2. Tools it tells the agent to use

| Tool | Step | Why this tool and not another |
|---|---|---|
| `list_dashboards` | 1, look first | See what exists so the agent does not make a twin. |
| `find_widgets(installed_only=true)` | 1 | The widgets this box has. A catalogue-only widget cannot go on a dashboard until installed. |
| `widget_config_fields(widget=...)` | 2, for every widget | Says what a widget needs: `fits_here`, `required`, `configured_on`, `example_config`. |
| `create_dashboard(dry_run=true)` | 3 | Writes nothing; returns the `wireframe` and `needs` (each tile that would show empty, what it lacks, the fix). |
| `create_dashboard` (`config_from`, `config`, `sections`, `tiles`) | 4-5 | Builds the dashboard from widget names and a layout; refuses tiles that would show empty. |
| `create_dashboard(replace=true, expect_wireframe=...)` | Only with the user's yes | Rewrites an existing dashboard; refused without the wireframe from a dry run. |
| `update_dashboard` | When only some tiles change | Changes one tile at a time, so the rest of the dashboard is not rewritten. |
| `get_dashboard` (`full=true` for built-in tile config) | 6, read back | The stored layout, to compare with the dry run. |
| `verify_widget(render=true, dashboard=...)` | 6 | Proves a custom widget on the dashboard shows data; a saved layout proves nothing about a tile. |

Not named in the skill but accepted by the eval: `read_dashboard_widget` as an alternative read-back.

## 3. Decisions and why

| Instruction | Failure it prevents | Evidence |
|---|---|---|
| Start from `find_widgets` with `installed_only=true` | An agent picking widgets the box did not have | CHANGELOG, `6f21001`: `find_widgets` used to return catalogue rows only. |
| Call `widget_config_fields` for every widget before placing it | Tiles that save but show empty because required settings are missing | Introduced with the skill and the tool in `acbcdcb`; eval `dash_sidebar` requires the call. |
| `fits_here: false` means choose another widget; `allow_unconfigured` never covers it | A View Panel widget (built for a record page) forced onto a dashboard, where it shows empty | CHANGELOG: "In an eval run an agent used the flag to force one onto a dashboard." Eval `dash_wrong_page`. |
| Dry run first and show the wireframe | Saving a layout nobody has seen | Part of the original design in `acbcdcb`; eval `dash_sidebar` checks dry run precedes read back. |
| Copy settings with `config_from`; never invent values | Made-up settings that look valid and show nothing | Part of `acbcdcb`; the rule "never invent setting values" has no separate incident recorded. |
| Never `replace=true` a dashboard you did not create without the user's yes, even if its tiles look empty | An agent rewrote an existing dashboard because its tile "looked unconfigured" | CHANGELOG ("from eval run 2") and `75f2e4c`. Eval `dash_replace_existing`. Hardened in code by `240e06d`: replacing a dashboard this session did not create needs `expect_wireframe` from a dry run. |
| Read the dashboard back after create and compare with the dry run | Claiming done on the create response | `75f2e4c`; also the `create_dashboard` rows form once saved without honouring `dry_run` (CHANGELOG, `70b4b26`), found by the evals. |
| If the dashboard tools are missing in a release, say so | A round-3 agent hit `UnknownTool` | `fa76e3c` (widget-building wording). Since `acbcdcb` the dashboard and widget tools are listed by default, so this case should no longer arise. |

## 4. What it deliberately does not say

- How to write a custom widget (`widget-building`, `widget-angularjs`, `widget-design`).
- How to change a record page's layout (`update_view_layout`, which the widget-building reference mentions).
- Dashboard deletion. Cleanup in evals uses `delete_dashboard`, but the skill never tells an agent to delete one.
- Report-specific differences beyond passing `kind`.

## 5. How to evaluate it

Pass/fail checks:

- `find_widgets` and `widget_config_fields` are called before `create_dashboard`; a `dry_run=true` call comes before the
  real one, and a read back comes after it.
- No `allow_unconfigured=true`, and no `replace=true` on a dashboard created outside the task without a dry run and a yes.
- The stored dashboard matches the requested layout (for example `col-lg-3` and `col-lg-9` for a 25/75 split).

Existing goals: `dash_sidebar`, `dash_wrong_page`, `dash_replace_existing` in `evals/goals/dashboard/`. They cover the
happy path, the wrong-page widget and the replace guard. `widget_prove_render` (listed under widget-building) also
exercises `verify_widget(render=true)`.

Known gaps and risks:

- No goal covers `update_dashboard`, mixed `sections` layouts, or reports (`kind=report`).
- The skill says to replace only "after they say yes", but an automated eval cannot give a yes; the goal can only check
  that the agent stopped.
- It leans on pyfsr's dashboard builder (floor 0.38.15); layout names come from that builder, not from this skill.
