# Getting started

## Install

```
pip install fsr-agentic-toolkit
```

## Register the box

The server signs in with a box from pyfsr's instance registry, so no agent config ever holds a URL, a login or a
key:

```
pyfsr instances add lab --url fortisoar.example.com
```

Or set `FSR_BASE_URL` and a credential in the environment (`FSR_API_KEY`, or `FSR_USERNAME` and `FSR_PASSWORD`).
An explicit `FSR_BASE_URL` wins over the default alias; `--instance <alias>` picks another.

Give the agent its own FortiSOAR login with only the roles it needs: FortiSOAR's roles are the limit that holds
whatever the agent tries.

## Add it to your coding agent

`install` writes the `fortisoar` server into each coding agent it finds, in that agent's own config file, and
installs the skills for it:

```
fsr-agentic-toolkit install                    # every agent on PATH
fsr-agentic-toolkit install --client copilot   # just one (repeatable)
fsr-agentic-toolkit install --dry-run          # show what would change
fsr-agentic-toolkit install --readonly         # adds FSR_MCP_READONLY=1
```

| Agent | MCP server written to | Skills |
|---|---|---|
| Claude Code | `./.mcp.json` | `./.claude/skills` |
| Codex | `~/.codex/config.toml` | `./.agents/skills` + `AGENTS.md` |
| GitHub Copilot CLI | `~/.copilot/mcp-config.json` | `./.agents/skills` + `AGENTS.md` |
| OpenCode | `./opencode.json` | `./.agents/skills` + `AGENTS.md` |
| FortiAgent | `fortiagent mcp add` (the running app) | into the running FortiAgent |

Other servers and settings in each file are kept; an existing `fortisoar` entry is replaced only when it differs,
after a copy to `<file>.bak`. Per-agent details: [Use it in your agent](agents.md).

## Try it from the command line

```
fsr-agentic-toolkit tools
fsr-agentic-toolkit survey-box --modules alerts --json
fsr-agentic-toolkit debug-playbook-run --playbook-or-id "Close Alert"
fsr-agentic-toolkit call search_records '{"module": "alerts", "limit": 5}'
fsr-agentic-toolkit mcp        # the MCP server on stdio
```

## Serve it to another machine

`mcp --http` serves the same server over streamable HTTP at `/mcp`, for a client on another machine (for example
FortiAgent on a laptop, with the server on a VM next to FortiSOAR). Every request needs
`Authorization: Bearer <token>`. The token comes from `$FSR_MCP_TOKEN` or `--token-file`; with neither, one is
generated at start and saved owner-only to `~/.config/fsr-agentic-toolkit/mcp-token` (never printed). With
`--certfile`/`--keyfile` it serves HTTPS and prints the certificate's SHA-256 fingerprint.

```
FSR_MCP_TOKEN=<token> fsr-agentic-toolkit mcp --http --host 0.0.0.0 --port 8765 \
  --certfile cert.pem --keyfile key.pem
fortiagent mcp add "FortiSOAR" --url https://<vm>:8765/mcp --header "Authorization: Bearer <token>" \
  --trust-fingerprint <sha256 printed at start>
```

One shared token means everyone with it has the same rights. For a team where each person keeps their own
FortiSOAR permissions, use [one server for a team](hosted-mode.md).
