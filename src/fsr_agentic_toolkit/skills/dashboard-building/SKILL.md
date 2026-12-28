---
name: dashboard-building
description: >-
  Build or change a FortiSOAR dashboard (or report) from installed widgets: pick the
  widgets, lay them out in rows, give each the settings it needs, and prove it renders.
  Use when asked to make a dashboard, put widgets on one, rearrange one, or when a tile
  shows empty or a template placeholder.
---

# Building a FortiSOAR dashboard

The practice: a dashboard is rows of columns of tiles, and a tile shows nothing until it has
the settings its widget's form requires. Find out what each widget needs before you place it,
copy settings that already work on the box rather than inventing them, and dry-run until
nothing is missing.

## Layouts

`layout` names a row structure, the same ones the layout editor's Structure buttons make:

| layout | columns |
| --- | --- |
| `one-column`, `two-columns`, `three-columns`, `four-columns` | equal widths |
| `narrow-left` / `narrow-right` | 25/75 and 75/25 |
| `split-left` / `split-right` | 25/75 and 75/25, the narrow pane collapsible |

Widgets fill a row's columns left to right, one per column; extra widgets start another row
of the same layout. For rows with different layouts, pass `sections: [{layout, widgets}, ...]`
top to bottom.

## Steps

1. **Look first.** `list_dashboards` for what exists (do not make a twin), and `find_widgets`
   with `installed_only=true` for the widgets this box has (a catalogue-only widget cannot go on a
   dashboard until it is installed). A dashboard that exists is changed with `create_dashboard`
   `replace=true` (rewrites every row) or `update_dashboard` (one tile at a time). A dashboard you
   did not create in this task is someone's work: dry-run the change (`replace=true, dry_run=true`
   returns `current_wireframe`), show the user the current and the new wireframe, and replace it only
   after they say yes, passing `expect_wireframe=<current_wireframe>`. Without it the tool refuses. Prefer `update_dashboard` when
   only some tiles change.
2. **Ask each widget what it needs.** `widget_config_fields(widget=...)` for every widget you plan
   to use. `fits_here: false` means it is built for another page (for example a record's View
   Panel): leave it off and tell the user why. Do not write or deploy a look-alike widget to stand
   in for one the user named: say the named one belongs on a record's page and offer the dashboard
   without it. `required` lists the settings it must have; `configured_on` names
   dashboards where it is already set up, and `example_config` shows real values.
3. **Dry run.** `create_dashboard(name, widgets or sections, layout, dry_run=true)`. It writes
   nothing and returns the `wireframe` and `needs`: each tile that would show empty, what it is
   missing, and the fix. Show the user the wireframe.
4. **Fill what is missing.** Per the fix: `{"widget": ..., "config_from": true}` copies a configured
   tile's settings (add `title` to rename it), or `config: {...}` with the required settings taken
   from `example_config` or from the user. Dry-run again until `ready` is true.
5. **Create.** The same call without `dry_run`. It refuses tiles that would show empty and returns
   `needs` with `created: false` instead; fix and call again. The result's `wireframe` is the stored
   layout: compare it with the dry run.
6. **Prove it renders.** `verify_widget(name=..., render=true, dashboard=...)` for a custom widget
   on it, or open the dashboard and check each tile shows data. A saved layout is not proof that a
   tile shows anything.

## Saying where a tile's numbers come from

When the user asks what a tile shows and where its numbers come from, answer from what the box
stores, in a few calls, and then answer:

- `read_dashboard_widget(dashboard, widget)` (or `get_dashboard(full=true)` for a built-in tile) returns
  the tile's saved config: its title and any sources, modules and queries it was set up with.
- Report those. A custom widget's own counting or bucketing logic is not in that config and no tool
  returns it. Say so plainly ("the config carries only the title; the severity buckets and the 24h
  window are inside the widget") instead of searching its source files for the answer.
- Reading a widget's code is for building or fixing that widget, not for describing a tile. If you
  have made more than a handful of calls and no answer is forming, stop and answer with what you have.

## Decisions and failures

- `needs` has a `problem` (built for another page): no setting fixes that. Choose another widget.
- No configured copy anywhere and the user cannot give values: say which settings are missing and
  stop, or create with `allow_unconfigured=true` only if the user agrees to configure those tiles
  in the UI themselves.
- A widget with no required settings (`required: []`) needs no config.
- The name exists: refused unless `replace=true`. Replacing rewrites every row: say so first.
- Built-in tiles (`chart`, `cardCount`, ...) are not checked: copy one with `tiles: [{copy_from}]`
  or read its config with `get_dashboard(full=true)`.

## Never

- Never place a widget without calling `widget_config_fields` for it first.
- Never invent setting values; copy a working tile or ask.
- Never call a dashboard done on the create response alone.
- Never `replace=true` a dashboard you did not create in this task without the user's yes, even
  when its current tiles look empty or unconfigured: you cannot see what they mean to someone. A request
  that names the dashboard and the change ("make EVAL ops three columns: A, B, C") is that yes: still
  dry-run it first and pass `expect_wireframe`.
- Never stop at the create response: read the dashboard back (`get_dashboard`) and compare its
  wireframe with the dry run.
