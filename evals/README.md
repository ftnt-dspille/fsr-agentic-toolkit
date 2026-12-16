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
```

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

Arguments match on the values given; a call made from opencode's code tool is matched on its source text.
Name everything a goal creates with `EVAL` and `{run}`, and delete it in `cleanup`.

The older hand-scored playbook goals are in `playbook_blind/`.
