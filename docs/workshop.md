# The workshop

The [FortiSOAR agentic workshop](https://ftnt-dspille.github.io/fsr-agentic-workshop/) is a hands-on lab built on this toolkit. Part 1 covers FortiSOAR's own agentic
features; Part 2 connects a coding agent (Claude Code, Codex, Copilot, OpenCode or FortiAgent) through the toolkit
and has it do real SOC work, with every write approved by you.

| Chapter | What you do | Toolkit features it uses |
|---|---|---|
| [Set Up the Agent](https://ftnt-dspille.github.io/fsr-agentic-workshop/06-setup-agent.html) | Create the agent's FortiSOAR login, run `install`, approve and decline a write, map the box | [install](getting-started.md#add-it-to-your-coding-agent), [approvals](agents.md), `survey_box` |
| [Alerts, Modules and Records](https://ftnt-dspille.github.io/fsr-agentic-workshop/07-users-modules-records.html) | Triage the alert queue, create a custom module, fill it with records | `find_records`, `bulk_update_records`, `provision_module`, `verify_write` |
| [Playbooks](https://ftnt-dspille.github.io/fsr-agentic-workshop/08-playbook.html) | Author, publish, trigger and repair a playbook; run one from YAML in one call | `build_playbook`, `debug_playbook_run`, `repair_playbook`, `run_playbook_yaml` |
| [Connectors](https://ftnt-dspille.github.io/fsr-agentic-workshop/09-connectors.html) | Run connector actions, install from the Content Hub, configure without sharing secrets, build a connector | `setup_connector` (secret references), `build_connector` |
| [Widgets and Dashboards](https://ftnt-dspille.github.io/fsr-agentic-workshop/10-widgets-dashboards.html) | Build a widget, put it on a dashboard, break it and fix it | widget and dashboard tools (`FSR_MCP_TOOL_GROUPS`) |
| [Agent-Led Investigation](https://ftnt-dspille.github.io/fsr-agentic-workshop/11-agent-led-investigation.html) | One end-to-end investigation, bottled as a playbook at the end | `investigate_alert`, the playbook workflows |
| [Wide-Fabric Agentic Labs](https://ftnt-dspille.github.io/fsr-agentic-workshop/12-fabric-integrations.html) | The agent works across FortiGate, FortiAnalyzer and FortiManager | connectors through `setup_connector`, approval-gated containment |
| [Reference](https://ftnt-dspille.github.io/fsr-agentic-workshop/13-reference.html) | Every tool and skill, and troubleshooting | [workflows](workflows.md), [skills](skills.md) |

The workshop runs each agent on the student's own machine. For a classroom or team that shares one server, with
each person on their own FortiSOAR permissions, see [One server for a team](hosted-mode.md).
