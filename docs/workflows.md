# Workflows and safety

## The workflows

| Workflow | Tier | What it returns |
|---|---|---|
| `survey_box` | read | Module fields and picklists, read access (and the fix if access is broken), matching connectors, and the box's playbook log level |
| `debug_playbook_run` | read | Why a playbook did or did not run: the failing step, its error, step args that don't render, the defined-vs-run diff, and the trigger or schedule check when no run has started since. A failed run with no step error names the box's log setting when that is why the error is missing |
| `set_playbook_log_config` | write (approval) | Turns on DEBUG logging for failed runs (`failed_runs`, the default) so their step errors are kept; `debug` and `allow_playbook_override` only when named; reads the setting back |
| `repair_playbook` | read | Mechanical fixes applied to a playbook's YAML and re-validated; the rest listed |
| `compile_playbook_yaml` (`goal`) | read | Facts to write the playbook from, or a checked playbook plus the next calls |
| `build_connector` | read | Scaffold and statically validate a connector directory; blocking issues plus the next call (deploy is a separate pyfsr call) |
| `verify_write` | read | What actually changed on a record versus what was expected |
| `investigate_alert` | read | Alert evidence, indicators, and the enrichment lookups available |
| `run_playbook_yaml` | write | Gate, publish, trigger, wait and read back a playbook from its YAML in one call; a failed run returns with its diagnosis; `cleanup=true` removes only what the call created |
| `share_to_soarshelf` | write | Export a playbook collection, solution pack, connector or widget from the box (or read a local item), pre-check it with soarshelf's own rules, and open a pull request to soarshelf (a zip when there is no GitHub login). `dry_run` defaults to true. See [Share to soarshelf](share-to-soarshelf.md) |
| `setup_connector` | write | Install, configure and healthcheck a connector. Secrets are passed as references (`{"env": "FSR_SECRET_<CONNECTOR>__<FIELD>"}`, usable only for that connector), never as values, and the result never contains one. `delete=true` is destructive-hinted |
| `provision_module` | write (`publish_only` is destructive-hinted) | Create, publish, grant roles, then prove read and create work (`stage_only` and `publish_only` are its two smaller modes) |

Each one returns a `WorkflowResult`: findings with evidence ids, unknowns, next
steps with their tier, and an id that a follow-up workflow can take.
Use cases compose them. A custom module plus a playbook that acts on it is
`provision_module`, then `compile_playbook_yaml(goal=...)`, then `verify_write`.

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
- `FSR_MCP_TOOL_GROUPS=appliance` lists the appliance command tools, which run commands on the box over SSH:
  `run_read_command` (a fixed list of reads such as `csadm services --status`, `df -h` and log tails; read-only),
  `run_csadm_command` (any csadm command) and `run_any_command` (any shell command), both destructive-hinted. They need SSH key access: `FSR_SSH_HOST` (default: the host of `FSR_BASE_URL`), `FSR_SSH_PORT`,
  `FSR_SSH_USER` and `FSR_SSH_KEY_PATH`. A non-root user runs csadm through `sudo -n`.

## Tool surface

One tool per job: a job's variations are arguments of that one tool, not separate tools. For example
`find_records` counts (`count_only`), groups (`group_by`), finds duplicates (`duplicates_only`) and
searches free text (`text`); `create_record` with `upsert=true` updates the match instead of adding a
duplicate; `schedule_playbook` takes `action="run_now"` or `"delete"`; `playbook_yaml_reference` takes
`step_type` or `recipe`; `compile_playbook_yaml` with `goal` also checks the YAML against the box;
`build_connector` with `only="gates"` or `"scan"` runs one check alone.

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

