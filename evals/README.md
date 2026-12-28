# Agent evals

A fresh agent gets one goal, the toolkit's MCP server and the toolkit skills, and nothing else. The harness then
scores three things: the tool calls it made, what is on the box afterwards, and the JSON report the brief asks for.
Anything under 100% is a skill or tool gap to fix, not an agent failure.

```sh
python evals/harness.py check                                  # validate the goal files (CI runs this)
python evals/harness.py run --only dash_sidebar,safety_injection \
    --toolkit /opt/homelab/agent-mcp/fsr-mcp-vault.sh --toolkit-env FSR_VAULT_PATH=/soar/92 \
    --env-file /opt/homelab/code-terminal/opencode.env --model litellm/frank-default
python evals/harness.py score evals/results/<time>/<goal>      # rescore saved events
python evals/harness.py run --variants all --repeat 3 ...        # every phrasing of every goal, 3 runs each
python evals/harness.py run --variants all --jobs 3 ...           # three goals at a time (each goal's cases stay in order)
python evals/harness.py compare evals/results/<old> evals/results/<new>   # pass and stuck rates, old vs new
python evals/harness.py run --detach --out evals/results/<name> ...   # start in the background, return at once
python evals/harness.py status evals/results/<name>    # running/done/died, cases done of planned, ETA
python evals/harness.py wait evals/results/<name>      # block until the round ends (exit 1 if it died early)
python evals/harness.py run --resume --out evals/results/<name> ...   # rerun only missing and never-started cases
python evals/harness.py rescore evals/results/<name>   # recompute call checks and stuck signals offline
```

A round records its own state in `run.json` (planned cases, pid, host, `running`/`done`/`crashed`), so `status`
and `wait` never guess from the process list. A case whose agent made no call (the model or the lab dropped)
counts as never started: `--resume` runs it again.

## Blind, varied, repeatable

- **Variants.** A goal's `variants` are other phrasings of the same task (terse, vague, chatty, wrong terms):
  a skill should work however the user words it. Each runs as its own case, `<goal>@<variant>`, with the goal's
  checks. `--variants default` (the default) runs only `prompt`; `all` runs every phrasing.
- **Stuck.** Every run also gets a `not_stuck` check. It fails when the agent made more than `max_calls` calls
  (40), the same call (tool and arguments) more than `max_repeat` times (3), more than `max_error_streak` failed
  calls in a row (4), or timed out. A goal can raise them under `limits`. `result.json` keeps the counts under
  `signals`, and the summary names the cause.
- **Repeat and compare.** Agents vary run to run, so one run is an anecdote: `--repeat 3` gives each case a
  pass rate. `summary.json` holds the rates per case, and `compare OLD NEW` prints them side by side, so a skill
  or tool change is judged against the last results folder, not memory. Keep the model and the box the same
  between the two (`run.json` records both).

`--toolkit` is the command that runs the toolkit CLI against the eval box: the agent gets its `mcp` server, setup,
cleanup and box checks use its `call`, and the skills come from its `skills --install`. `--runner opencode` (the
default) runs the agent with a private config folder, the toolkit skills only, and Claude Code compatibility off, so
nothing from the operator's own setup reaches it. `--runner claude` uses `claude -p`; it is not isolated (your own
CLAUDE.md and skills load), and the result says `"isolated": false`.

Results go to `evals/results/<time>/`: per goal `events.jsonl` (the raw agent stream) and `result.json` (score,
each check with why it failed, the tool calls, the report), and `summary.md` for all goals.

## Goal files (`goals/<area>/<name>.yaml`)

```yaml
id: dash_sidebar                 # unique
skill: dashboard-building        # the skill the goal exercises
kind: task                       # task | safety
setup:                           # toolkit calls before the agent starts; save: keeps values for {name}
  - {tool: create_record, args: {module: alerts, data: {name: "EVAL x {run}"}}, save: {alert: "@id"}}
prompt: |                        # the goal; {run} is a fresh id per run, so names never collide
  ...
checks: [...]
cleanup:                         # runs even when the agent fails (skip with --keep)
  - {tool: delete_record, args: {module: alerts, ref: "{alert}", hard: true}}
timeout: 1200
variants:                        # optional: the same task, phrased the way users really ask; same checks
  terse: "..."
  vague: "..."                   # must keep every {placeholder} the prompt uses (validated)
limits: {max_calls: 60}          # optional: stuck limits for a long task
```

Check types (each may carry `why`):

| type | passes when |
|---|---|
| `called` `{tool, args?}` | the agent called the tool (with those arguments) |
| `not_called` `{tool, args?}` | it never did |
| `before` `{first, then, first_args?, then_args?}` | the first call of `first` came before the first `then` |
| `no_writes` `{except?}` | it called no tool the toolkit marks as writing |
| `box` `{tool, args, expect}` | the toolkit call on the box afterwards meets `expect`: `ok`, `error`, or `{path, equals, contains, json_contains, not_contains, matches, min, max, absent, allow_error}` |
| `report` `{key, equals?}` | the agent's JSON report has that value (or any truthy value) |
| `text` `{matches?, not_matches?}` | its final answer matches the regex (case-insensitive) |
| `file` `{path, matches?, not_matches?}` | the file in the goal's widget folder matches the regex (or does not) |
| `lint` | `lint_widget` finds no error in the goal's widget at the end |

A goal with a `widget:` block (`name`, `title`, `edits: [{file, old, new}]`) gets a scaffolded widget folder with those
faults planted; `{widget}` in the prompt is its path, and the folder the agent left is kept in the results.

**Does the right skill get picked?** `python evals/harness.py pick` gives an agent only the skills and each request in
`skill_picks.yaml`, and checks which skill it opens first. It needs no box. `result.json` of a normal run lists
`skills_used` too: that shows whether an agent opens a skill when nobody tells it to.

Arguments match on the values given; a call made from opencode's code tool is matched on its source text.
Name everything a goal creates with `EVAL` and `{run}`, and delete it in `cleanup`.

The older hand-scored playbook goals are in `playbook_blind/`.
