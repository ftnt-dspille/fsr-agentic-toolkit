# Skill notes: widget-design

Shipped files: `src/fsr_agentic_toolkit/skills/widget-design/SKILL.md` and `references/patterns.md` (the token block and
component snippets).

## 1. What it is for, and when an agent loads it

The house design style for FortiSOAR AngularJS widgets: layout, card and header structure, buttons, tables, tabs, forms,
badges and pills, empty, loading and error states, relative times, theme handling and CSS scoping. The agent loads it when
building, restyling or reviewing the look of a widget's `view.html` or `edit.html`, or when asked to make a widget look
good or match the other widgets. The goal in the skill's own words: new widgets look sleek and match the house style, not
stock FortiSOAR (Bootstrap `btn-*`, margin helpers, FA4 icons).

## 2. Tools it tells the agent to use

None. The skill names no toolkit tool. Its enforcement is indirect:

| Tool (not named in the skill) | What it checks of the design rules |
|---|---|
| `lint_widget` | `fixed-colour` (a literal colour in markup or CSS) is an error; `light-surface-class` and `unscoped-generic-css` are warnings. These cover the "tokens, not a palette" and "scope every selector" rules. |
| `verify_widget(render=true, edit=true)` | Measures the WCAG contrast of every visible text element on the tile and in the settings form against its composited background; below 3:1 sets `ok` false and `illegible_text` names the elements. |

Everything else in the review checklist (state components, buttons, status words, relative times, no raw IDs in the UI) is
manual.

## 3. Decisions and why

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

## 4. What it deliberately does not say

- Controller wiring, queries, saves and DI (`widget-angularjs`) and the build and prove loop (`widget-building`).
- Any specific colour for a brand beyond the status tokens and the platform's own theme variables.
- How to take pictures of a widget; screenshots go through the repo's documented picture process, not this skill.

## 5. How to evaluate it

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
