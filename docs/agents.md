# Use it in your agent

The same `fortisoar` server and skills work in every agent below. `fsr-agentic-toolkit install` sets each one up;
this page says what each agent gets, how it asks you before a write, and where the
[FortiSOAR agentic workshop](workshop.md) shows it working step by step.

**Every agent asks before a write.** The server advertises `readOnlyHint` / `destructiveHint` on every tool, from
its tier in the registry, and each agent turns those into its own approval prompt. The server itself never prompts
and has no "confirm" argument: the agent's prompt is the gate. Decline a prompt and nothing changes on the box.

=== "Claude Code"

    `install` writes `./.mcp.json` and `./.claude/skills` in the folder you run it in.

    1. Start `claude` there and approve the **fortisoar** server when asked.
    2. `/mcp` shows **fortisoar** connected, with its tools.

    ![Claude Code connected to fortisoar](https://ftnt-dspille.github.io/fsr-agentic-workshop/06-setup-agent/fsa06-03-agent-init.png)

    **Approvals:** `fsr-agentic-toolkit permissions --write .claude/settings.json` adds `allow` rules for every
    read and `ask` rules for every write, generated from the tool registry. A write tool added later is on neither
    list, so it prompts by default.

=== "Codex"

    `install` adds the server to `~/.codex/config.toml`, and the skills to `./.agents/skills` with a pointer in
    `AGENTS.md`.

    1. `codex mcp list` shows **fortisoar** enabled.
    2. In `codex`, `/mcp` waits for **fortisoar: connected (N tools)**; then `/new`, because Codex gives a chat the
       server's tools only when that chat starts.

    ![Codex connected to fortisoar](https://ftnt-dspille.github.io/fsr-agentic-workshop/06-setup-agent/fsa06-12b-codex-mcp-connected.png)

=== "GitHub Copilot CLI"

    `install` adds the server to `~/.copilot/mcp-config.json`, and the skills to `./.agents/skills` with a pointer
    in `AGENTS.md`.

    Start `copilot` in that folder and type `/mcp`: **fortisoar** is listed next to the GitHub server Copilot ships
    with. `copilot skill list` shows the skills under **Project skills**.

    ![Copilot CLI listing fortisoar](https://ftnt-dspille.github.io/fsr-agentic-workshop/06-setup-agent/fsa06-20-copilot-mcp-list.png)

=== "OpenCode"

    `install` adds the server to `./opencode.json`, and the skills to `./.agents/skills` with a pointer in
    `AGENTS.md`. Restart OpenCode in that folder: `opencode mcp list` shows **fortisoar** connected.

=== "FortiAgent"

    Have FortiAgent running when you run `install`: it adds the **fortisoar** server and the skills to the app. In
    **Settings > MCP servers** the `fortisoar` row has a green dot when connected; **Skills** lists the toolkit's
    skills, which FortiAgent uses by itself when a task fits.

    ![FortiAgent MCP servers](https://ftnt-dspille.github.io/fsr-agentic-workshop/06-setup-agent/fsa06-16-fortiagent-mcp-list.png)

    For FortiAgent on another machine than the server, see
    [Serve it to another machine](getting-started.md#serve-it-to-another-machine).

## See it working in the workshop

| You want to see | Workshop page |
|---|---|
| Every agent wired to FortiSOAR, with pictures | [Wire the Agent](https://ftnt-dspille.github.io/fsr-agentic-workshop/06-setup-agent/02-wire-the-agent.html) |
| Each agent's approval prompt, approve and decline | [Approve Every Write](https://ftnt-dspille.github.io/fsr-agentic-workshop/06-setup-agent/03-approve-every-write.html) |
| A first read of the box | [Map the Box](https://ftnt-dspille.github.io/fsr-agentic-workshop/06-setup-agent/04-map-the-box.html) |
| The agent changing records and building a module | [Alerts, Modules and Records](https://ftnt-dspille.github.io/fsr-agentic-workshop/07-users-modules-records.html) |
| Playbooks written, run and repaired by the agent | [Playbooks](https://ftnt-dspille.github.io/fsr-agentic-workshop/08-playbook.html) |

The [workshop page](workshop.md) maps every chapter to the toolkit features it uses.

## A shared server instead

Each agent above runs its own server on the user's machine. To give a whole team one server where each person
signs in and keeps their own FortiSOAR permissions, see [One server for a team](hosted-mode.md).
