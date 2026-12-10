# fsr-agentic-toolkit

Workflows and tools that make an AI agent competent on FortiSOAR. One registry
and one safety gate, served three ways: an MCP server, a CLI, and a Python API.

**Documentation:** https://ftnt-dspille.github.io/fsr-agentic-toolkit/ (setup per agent, workflows, the hosted
team server, and how the [FortiSOAR agentic workshop](https://ftnt-dspille.github.io/fsr-agentic-workshop/) uses it).

## Where it sits

```
pyfsr               SDK: typed REST client, auth, instances. No agent code.
fsr_playbooks       Domain: playbook YAML, validation, compile, run analysis.
fsr-agentic-toolkit Agent layer: verbs + eleven workflows, MCP server, CLI.   <- this repo
products            SOC assistant connector, widgets, workshops.
```

Each layer depends only on the ones above it. The SOC assistant connector can
register the workflows into its own dispatch with
`fsr_agentic_toolkit.workflow_tools.register_into_framework()`. They stay
hidden from its model until the host opts in.

## The workflows

| Workflow | Tier | What it returns |
|---|---|---|
| `survey_box` | read | Module fields and picklists, read access (and the fix if access is broken), matching connectors |
| `debug_playbook_run` | read | Why a playbook did or did not run: the failing step, its error, step args that don't render, the defined-vs-run diff, and the trigger or schedule check when no run has started since |
| `repair_playbook` | read | Mechanical fixes applied to a playbook's YAML and re-validated; the rest listed |
| `build_playbook` | read | Facts to write the playbook from, or a checked playbook plus the next calls |
| `build_connector` | read | Scaffold and statically validate a connector directory; blocking issues plus the next call (deploy is a separate pyfsr call) |
| `verify_write` | read | What actually changed on a record versus what was expected |
| `investigate_alert` | read | Alert evidence, indicators, and the enrichment lookups available |
| `run_playbook_yaml` | write | Gate, publish, trigger, wait and read back a playbook from its YAML in one call; a failed run returns with its diagnosis; `cleanup=true` removes only what the call created |
| `share_to_soarshelf` | write | Export a playbook collection, solution pack, connector or widget from the box (or read a local item), pre-check it with soarshelf's own rules, and open a pull request to soarshelf (a zip when there is no GitHub login). `dry_run` defaults to true. See [docs/share-to-soarshelf.md](docs/share-to-soarshelf.md) |
| `setup_connector` | write | Install, configure and healthcheck a connector. Secrets are passed as references (`{"env": "FSR_SECRET_<CONNECTOR>__<FIELD>"}`, usable only for that connector), never as values, and the result never contains one. `delete=true` is destructive-hinted |
| `provision_module` | write (`publish_only` is destructive-hinted) | Create, publish, grant roles, then prove read and create work (`stage_only` and `publish_only` are its two smaller modes) |

Each one returns a `WorkflowResult`: findings with evidence ids, unknowns, next
steps with their tier, and an id that a follow-up workflow can take.
Use cases compose them. A custom module plus a playbook that acts on it is
`provision_module`, then `build_playbook`, then `verify_write`.

## API only

The toolkit talks to FortiSOAR through its REST API and nothing else. It has
no SSH, shell, log or database tools. Appliance shell tools are a human CLI:
`pyfsr appliance ...`.

## Safety

Writes are tier 2; destructive tools (deletes, irreversible replaces) are tier 3. The server
does not gate calls on a confirmation argument: the MCP client's approval prompt is the gate, driven by
the tool annotations this server advertises. Environment policy:

- `FSR_MCP_READONLY=1` drops every write.
- `FSR_MCP_TOOL_TIMEOUT=<seconds>` caps every tool call (default 120; `0` disables); a timed-out call returns a `ToolTimeout` error instead of hanging the session.
- `FSR_MCP_ALLOW_TOOLS` / `FSR_MCP_DENY_TOOLS` take comma-separated names.
- `FSR_MCP_TOOL_GROUPS=dashboards,widgets` (or `all`) lists the dashboard and widget tools. They are
  hidden by default, so an agent that does not build dashboards sees a shorter surface. A call to one
  while hidden is refused with the switch that turns it on.
- `FSR_MCP_TOOL_GROUPS=appliance` lists the appliance command tools, which run commands on the box over SSH:
  `run_read_command` (a fixed list of reads such as `csadm services --status`, `df -h` and log tails; read-only),
  `run_csadm_command` (any csadm command) and `run_any_command` (any shell command), both destructive-hinted. They need SSH key access: `FSR_SSH_HOST` (default: the host of `FSR_BASE_URL`), `FSR_SSH_PORT`,
  `FSR_SSH_USER` and `FSR_SSH_KEY_PATH`. A non-root user runs csadm through `sudo -n`.

## Tool surface

One tool per job: a tool that used to be several (a count, a group-by, a duplicate finder, a get-or-create,
a configuration save or check) now does all of them, selected by its arguments. A former name still
works: it is a hidden alias that maps its arguments onto the merged tool and returns the shape it did.

| Former name | Now |
|---|---|
| `query_records` | `find_records` (`filters`, `logic`) |
| `count_records` | `find_records` with `count_only=true` |
| `count_by` | `find_records` with `group_by=<field>` (`top`) |
| `find_duplicates` | `find_records` with `group_by=<key>`, `duplicates_only=true` (`min_count`) |
| `get_or_create_record` | `upsert_record` with `on_conflict="keep"` |
| `list_picklists`, `get_picklist_values`, `resolve_picklist` | `picklists` (no name / `name` / `name` + `value`) |
| `create_module` | `provision_module` with `stage_only=true` |
| `publish_module_changes`, `publish` | `provision_module` with `publish_only=true` |
| `create_/update_/upsert_connector_configuration`, `validate_connector_config` | `setup_connector` (`config_id`, `exist_ok`, `check_only`) |
| `get_default_connector_config`, `default_connector_config` | `setup_connector` with `get_default=true` |
| `set_default_connector_config` | `setup_connector` with `default_only=true` |
| `diagnose_playbook_run`, `diagnose_run` | `debug_playbook_run` (`run`) |
| `diagnose_trigger` | `debug_playbook_run` with `record` (and `module`) |
| `diagnose_schedule`, `schedule_audit` | `debug_playbook_run` with `schedule` (`run_limit`, `wait_for_fire`) |
| `last_playbook_run` | `list_playbook_runs` with `limit=1` |
| `wait_for_playbook_run` | `get_playbook_run` with `wait=true` |
| `get_record_history`, `record_lifecycle` | `record_timeline` (`source="history"`) |
| `list_record_activity`, `audit_activities` | `record_timeline` with `source="activity"` |
| `list_comments` | `record_timeline` with `source="comments"` |

### Approving writes

Approval is the MCP client's job, so the server does not prompt. Coding agents already ask the
user before a tool runs, and they decide what to ask about from the standard annotations the
server advertises:

1. **Tool hints.** Every tool is advertised with `readOnlyHint` / `destructiveHint`, derived
   from its tier in the registry. A client uses them to decide what may run without asking.
2. **Approval.** The client asks the user before a destructive or write tool runs, from those hints.
3. **Claude Code rules.** `fsr-agentic-toolkit permissions` prints (or `--write PATH` merges)
   `allow` rules for every read and `ask` rules for every write, generated from the tool
   registry, so the client asks on exactly the tools that change the box. A write tool added
   later is on neither list, so it prompts by default.

## Install and use

```
pip install fsr-agentic-toolkit
fsr-agentic-toolkit init --url fortisoar.example.com --api-key <key>
fsr-agentic-toolkit tools
fsr-agentic-toolkit survey-box --modules alerts --json
fsr-agentic-toolkit debug-playbook-run --playbook-or-id "Close Alert"
fsr-agentic-toolkit call search_records '{"module": "alerts", "limit": 5}'
fsr-agentic-toolkit mcp        # MCP server on stdio
```

### Add it to your coding agent

`install` writes the `fortisoar` server into each coding agent it finds on this machine, in that agent's own
config file, and installs the skills for it. Nothing to copy and paste:

```
pyfsr instances add lab --url fortisoar.example.com   # once: the box the server signs in to
fsr-agentic-toolkit install                            # every agent on PATH
fsr-agentic-toolkit install --client copilot           # just one (repeatable)
fsr-agentic-toolkit install --dry-run                  # show what would change
```

| Agent | MCP server written to | Skills |
|---|---|---|
| Claude Code | `./.mcp.json` | `./.claude/skills` |
| Codex | `~/.codex/config.toml` | `./.agents/skills` + `AGENTS.md` |
| GitHub Copilot CLI | `~/.copilot/mcp-config.json` | `./.agents/skills` + `AGENTS.md` |
| OpenCode | `./opencode.json` | `./.agents/skills` + `AGENTS.md` |
| FortiAgent | `fortiagent mcp add` (the running app) | into the running FortiAgent |

No credentials go into an agent config: the server reads the box from the pyfsr instance registry. Other servers
and settings in each file are kept; an existing `fortisoar` entry is replaced only when it differs, after a copy
to `<file>.bak`. `--readonly` adds `FSR_MCP_READONLY=1`; `--no-skills` writes the server only.

### Serve it to another machine (HTTP)

`mcp --http` serves the same server over streamable HTTP at `/mcp`, for a client on another machine (for example
FortiAgent on a laptop, with the server on a lab VM next to FortiSOAR). Every request needs
`Authorization: Bearer <token>`; the token comes from `$FSR_MCP_TOKEN` or `--token-file`; with neither, it generates
one at start and saves it, owner-only, to `~/.config/fsr-agentic-toolkit/mcp-token` (never printed). On a specific `--host` it also rejects foreign Host headers (DNS rebinding). With `--certfile`/`--keyfile` it serves HTTPS and prints the certificate's SHA-256
fingerprint at start.

```
FSR_MCP_TOKEN=<token> fsr-agentic-toolkit mcp --http --host 0.0.0.0 --port 8765 \
  --certfile cert.pem --keyfile key.pem
fortiagent mcp add "FortiSOAR" --url https://<vm>:8765/mcp --header "Authorization: Bearer <token>" \
  --trust-fingerprint <sha256 printed at start>
```

### One server for a team (each person signs in)

Full setup (FortiAuthenticator, FortiSOAR SSO roles, Docker, the admin page with its audit of who ran which tool, and each agent): [docs/hosted-mode.md](docs/hosted-mode.md).

`mcp --hosted-config hosted.toml` serves one server for many people with different rights. A person adds the server
URL to their agent (Copilot, Claude Code, Codex and others), and the agent opens their browser once to sign in with
the company identity provider (OAuth 2.1, found through the server's RFC 9728 metadata). The server never sees a
password. On every call it:

- checks the token: signature from the provider's keys, issuer, audience = this server, expiry;
- runs the call on a short-lived FortiSOAR API key that carries **that person's own FortiSOAR roles and teams**
  (read from their FortiSOAR user, SSO users included, matched by email), named `mcp-<user>` so FortiSOAR's audit
  log names them. The server holds one service login to issue those keys and stores nothing per person. FortiSOAR
  has no OAuth, so the token itself never goes to it;
- optionally narrows the tools by the person's groups (a profile uses the same switches as the env policy: `FSR_MCP_READONLY`,
  `FSR_MCP_ALLOW_TOOLS`, `FSR_MCP_DENY_TOOLS`, `FSR_MCP_TOOL_GROUPS`). Someone with no mapping sees no tools;
- writes one audit line per call (who, tool, FortiSOAR login, outcome; never argument values) to `--audit-log`.

The appliance (SSH) tools are never offered in this mode. The file's format is in
`src/fsr_agentic_toolkit/verbs/hosted.py`; a short one:

```toml
[oidc]
issuer = "https://idp.example.com/realms/soc"
resource_url = "https://mcp.example.com/mcp"
user_claim = "preferred_username"
groups_claim = "groups"

[users]
"jdoe" = "fsr-jdoe"          # pyfsr instance alias holding jdoe's own FortiSOAR API key

[groups]                     # first listed match wins
"soc-l2" = "l2"
"soc-l1" = "l1"

[profiles.l1]
FSR_MCP_READONLY = "1"
[profiles.l2]
FSR_MCP_DENY_TOOLS = "delete_*,provision_module"
```

Register the server in the identity provider as an OAuth client whose redirect URIs fit your agents, and serve it
over HTTPS (`--certfile`/`--keyfile`, or behind a reverse proxy).

**FortiAuthenticator** works as the identity provider (tested on 6.6). Its access tokens are opaque, so set
`token_check = "userinfo"`: the server confirms each token was issued to its own client with FortiAuthenticator's
`verify_token` endpoint, then reads the user and groups from `userinfo`. On FortiAuthenticator: turn on **OAuth
Service** on the interface, create a portal and a policy (limit it to the groups that may sign in), and a public
relying party with **Authorization code with PKCE**, the agents' redirect URIs, and two claims on `openid`:
`preferred_username` (Username) and `groups` (Group). FortiAuthenticator has no dynamic client registration, so
agents use the relying party's client ID, e.g. `claude mcp add --transport http --client-id <id> --callback-port
33418 fortisoar https://mcp.example.com/mcp` with `http://localhost:33418/callback` as a redirect URI.

```toml
[oidc]
issuer = "https://fac.example.com/api/v1/oauth"
resource_url = "https://mcp.example.com/mcp"
token_check = "userinfo"
client_id = "<relying party client ID>"
client_check_url = "https://fac.example.com/api/v1/oauth/verify_token/?client_id={client_id}"
```

If the provider's discovery document names addresses agents cannot reach (a port forward that drops the port),
`metadata_proxy = true` with `idp_public_base = "https://host:port"` publishes its endpoints from this server at
the reachable address; sign-in still happens at the provider.

## Agent skills

The toolkit ships skills that teach a coding agent how to use it well: playbook
authoring, debug and repair, proving the work, connector secrets, alert
investigation, box onboarding, use-case building, and connector building.

```
fsr-agentic-toolkit skills                                  # list them
fsr-agentic-toolkit skills --install                        # Claude Code: .claude/skills
fsr-agentic-toolkit skills --install --agents-md AGENTS.md  # Codex / OpenCode read AGENTS.md
```

An installed skill you have edited is kept unless you pass `--force`.

The box comes from `FSR_*` environment variables or `--instance <alias>` from
`~/.pyfsr/instances.toml`. An explicit `FSR_BASE_URL` wins over the default
alias.

## Development

One-command setup and the test loop CI runs (Python 3.11+):

```
make install    # editable install + test/lint deps into .venv
make test       # the full suite (what CI runs)
make lint       # ruff (also enforced in CI)
```

Or by hand, matching CI exactly:

```
pip install -e ".[test]"
python -m pytest -q
```

Note the `[test]` extra: `pip install -e .` alone does not pull in pytest.
