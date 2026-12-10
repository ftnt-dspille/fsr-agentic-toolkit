# fsr-agentic-toolkit

Workflows and tools that make an AI agent competent on FortiSOAR. One registry and one safety gate, served three
ways: an **MCP server** for coding agents (Claude Code, Codex, GitHub Copilot, OpenCode, FortiAgent), a **CLI**, and
a **Python API**.

```
pip install fsr-agentic-toolkit
pyfsr instances add lab --url fortisoar.example.com   # the box the server signs in to
fsr-agentic-toolkit install                            # adds the server and skills to every agent it finds
```

<div class="grid cards" markdown>

- **[Getting started](getting-started.md)**: install, register a box, add the server to your agent.
- **[Use it in your agent](agents.md)**: what each agent gets, how it asks before a write, and where the workshop
  shows it working.
- **[Workflows and safety](workflows.md)**: the eleven workflows, the tool surface, and the policy switches.
- **[One server for a team](hosted-mode.md)**: a hosted server where each person signs in and works with their own
  FortiSOAR permissions.
- **[The workshop](workshop.md)**: a hands-on lab that uses the toolkit from start to finish.

</div>

## Where it sits

```
pyfsr               SDK: typed REST client, auth, instances. No agent code.
fsr_playbooks       Domain: playbook YAML, validation, compile, run analysis.
fsr-agentic-toolkit Agent layer: verbs + eleven workflows, MCP server, CLI.   <- this project
products            SOC assistant connector, widgets, workshops.
```

Each layer depends only on the ones above it. The toolkit talks to FortiSOAR only through its REST API, using
[pyfsr](https://ftnt-dspille.github.io/pyfsr/).
