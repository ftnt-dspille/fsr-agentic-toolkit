# Operating guide for agents

`fsr-agentic-toolkit` lets a coding agent drive FortiSOAR through the REST API.
It gives you **evidence-backed workflows** on top of the raw operations. The same
guidance is advertised to your client as the MCP server's `instructions` and
printed by `fsr-agentic-toolkit init`.

## Route your goal to a workflow first

Workflows are the recommended path and are listed first in the tool catalog. Reach
for a low-level tool only when no workflow fits.

| Your goal | Start with |
| --- | --- |
| Understand a box, or a goal's modules / access / connectors | `survey_box` |
| Create a usable custom module | `provision_module` |
| A playbook run misbehaved | `debug_playbook_run` → `repair_playbook` (pass its result id) |
| Author a playbook | `build_playbook` → `publish_playbook` → `verify_write` |
| Run a playbook from its YAML (gate, publish, trigger, wait, read the steps) | `run_playbook_yaml` - one call, do not chain the primitives |
| Build or fix a connector | `scaffold_connector` (creates the folder), edit the files, then `build_connector` (checks only; re-run after each edit), then pyfsr `deploy_connector(client, dir, config={...})` - pass the configuration in the same call, or follow with `setup_connector`; an installed connector without a configuration cannot healthcheck or run |
| Configure a connector (credentials!) | `setup_connector` - give a **reference** to each secret, never its value; the operator sets `FSR_SECRET_<CONNECTOR>__<FIELD>` where the server runs (a key works only for its own connector; `FSR_SECRET_ALLOWED_HOSTS` pins where it may be sent); installing runs third-party code, so say so before you call with `install=true` |
| Confirm a write actually landed | `verify_write` |
| Gather an alert's evidence | `investigate_alert` |
| Build a dashboard from installed widgets | `widget_config_fields` per widget, then `create_dashboard` with `dry_run=true` until `ready`, then without it (skill `dashboard-building`; needs `FSR_MCP_TOOL_GROUPS=dashboards,widgets`) |
| Share a playbook, pack, connector or widget to soarshelf (the community site) | `share_to_soarshelf` (dry run first; `dry_run=false` opens a public PR) |

**Do not hand-roll a workflow from primitives.** For example, creating a module is
`provision_module` - not a hand-rolled create + `publish_only` + a role grant + a probe
write. The workflow handles the post-publish settle, the grant and the read-back,
and it never makes you sleep or poll. A module left staged-but-unpublished, or
published without a role grant, is not usable; that is the trap the workflow exists
to remove.

## How to work

- **Summary-first.** Start from the smallest useful read (`survey_box`) and expand only
  when the result leaves a concrete gap. Do not repeat an identical call.
- **Trust the workflow's waiting.** Right after a schema publish the box rejects
  record writes for a few seconds; the workflow waits that out. Never add your own
  `sleep`/poll around a publish.
- **Cite evidence.** Results carry `findings` and `evidence`; separate what was
  verified from what was assumed, and name the evidence for a claim.
- **Destructive calls need the user's go-ahead.** Deletes, `terminate_playbook_run`, arbitrary appliance
  commands, `provision_module` with `publish_only` (commits every staged change), `install_connector` over an
  installed version (`replace` or `on_existing_version="allow"`) and `deploy_widget` with `bump="none"`
  are destructive-hinted. Tell the user exactly what will change before you make the call.

## The low-level surface

The primitives (`provision_module` with `stage_only`, `create_record`, record CRUD, connector
config, schedules, and the connector-authoring verbs `scaffold_connector` /
`validate_connector` / `scan_connector_code`, …) are still available and are listed
after the workflows, tagged `[low-level building block]`. Use them for the cases a
workflow does not cover - or when you deliberately need one step of a workflow on
its own (e.g. re-running `validate_connector` after a single edit).

## Safety knobs (set in the MCP server's `env`)

- `FSR_MCP_READONLY=1` - hide and refuse every mutating tool.
- `FSR_MCP_TOOL_TIMEOUT=<seconds>` - wall-clock ceiling on every tool call (default 120; `0` disables). A tool with its own `timeout` argument gets that plus 30s. A timed-out call returns a `ToolTimeout` error and may still finish on the appliance: read state back before retrying a mutating tool.
- `FSR_MCP_ALLOW_TOOLS` / `FSR_MCP_DENY_TOOLS` - comma-separated names or globs to
  narrow the surface.

Approval is the MCP client's job: the server does not prompt. Every tool is advertised with
`readOnlyHint` / `destructiveHint`, and the client asks the user from those (Claude Code users can
generate matching allow/ask rules with `fsr-agentic-toolkit permissions`). If the client reports
that the user declined a call, do not retry the same call: ask what they want.
