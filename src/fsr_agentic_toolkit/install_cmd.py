"""``fsr-agentic-toolkit install`` -- add the FortiSOAR MCP server and the skills to your coding agents.

One command instead of copying a config block by hand. For each agent it finds on this machine (or the
ones named with ``--client``) it writes the ``fortisoar`` server into that agent's own config file, the
way the agent reads it, then installs the toolkit's skills for that agent:

=============  ================================================  =====================================
client         MCP server written to                             skills
=============  ================================================  =====================================
claude         ``./.mcp.json`` (project)                         ``./.claude/skills``
codex          ``$CODEX_HOME/config.toml`` (``~/.codex``)        ``./.agents/skills`` + ``AGENTS.md``
copilot        ``$COPILOT_HOME/mcp-config.json`` (``~/.copilot``) ``./.agents/skills`` + ``AGENTS.md``
opencode       ``./opencode.json`` (project)                     ``./.agents/skills`` + ``AGENTS.md``
fortiagent     ``fortiagent mcp add`` (the running app)          into the running FortiAgent
=============  ================================================  =====================================

The server entry carries no credentials: the toolkit reads the box from the pyfsr instance registry
(``pyfsr instances add``), so no password lands in an agent config. Anything else in each file is kept;
an existing ``fortisoar`` entry is replaced only when it differs, and the file is copied to ``<file>.bak``
first. ``--dry-run`` prints what would change and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import skills_cmd
from .init_cmd import _server_command

SERVER = "fortisoar"
CLIENTS = ("claude", "codex", "copilot", "opencode", "fortiagent")
_EXE = {"claude": "claude", "codex": "codex", "copilot": "copilot", "opencode": "opencode", "fortiagent": "fortiagent"}


def detect() -> list[str]:
    """The supported agents whose command is on PATH, in table order."""
    return [c for c in CLIENTS if shutil.which(_EXE[c])]


def _env(readonly: bool) -> dict[str, str]:
    return {"FSR_MCP_READONLY": "1"} if readonly else {}


def _read_json(path: Path) -> dict:
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path} is not valid JSON ({exc}); fix it or move it aside, then run this again")
    if not isinstance(data, dict):
        raise SystemExit(f"{path} does not hold a JSON object; fix it or move it aside, then run this again")
    return data


def _write(path: Path, text: str, dry_run: bool) -> None:
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    path.write_text(text, encoding="utf-8")


def _show(path: Path) -> str:
    """A path as the user would type it: ./name under the current folder, ~/... under home."""
    # The closer base wins: a project file under home reads ./x, a home file reads ~/x.
    bases = sorted(((Path.cwd().resolve(), "."), (Path.home().resolve(), "~")), key=lambda b: -len(b[0].parts))
    for base, mark in bases:
        try:
            return f"{mark}/{path.resolve().relative_to(base)}"
        except ValueError:
            continue
    return str(path)


def _merge_json(path: Path, key: str, entry: dict, dry_run: bool) -> str:
    data = _read_json(path)
    servers = data.setdefault(key, {})
    if not isinstance(servers, dict):
        raise SystemExit(f"{path}: '{key}' is not an object; fix it, then run this again")
    if servers.get(SERVER) == entry:
        return f"unchanged  {_show(path)}"
    verb = "updated" if SERVER in servers else "added"
    servers[SERVER] = entry
    _write(path, json.dumps(data, indent=2) + "\n", dry_run)
    return f"{verb:10} {_show(path)}"


def _codex_block(command: str, args: list[str], env: dict[str, str]) -> str:
    q = json.dumps   # a JSON string is a valid TOML basic string
    lines = [f"[mcp_servers.{SERVER}]", f"command = {q(command)}", "args = [" + ", ".join(q(a) for a in args) + "]",
             # Codex waits 10 s for a server by default; a first start can take longer, and the chat then has no tools.
             "startup_timeout_sec = 60"]
    if env:
        lines += ["", f"[mcp_servers.{SERVER}.env]"] + [f"{k} = {q(v)}" for k, v in env.items()]
    return "\n".join(lines) + "\n"


def _merge_codex(path: Path, block: str, dry_run: bool) -> str:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    # Our tables: [mcp_servers.fortisoar] and its sub-tables, up to the next table that is not ours.
    ours = re.compile(rf"^\[mcp_servers\.{SERVER}(\.[^\]]+)?\]\s*$")
    out, kept, skipping, had = [], [], False, False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("["):
            skipping = bool(ours.match(line.strip()))
            had = had or skipping
        (kept if skipping else out).append(line)
    if had and "".join(kept).strip() == block.strip():
        return f"unchanged  {_show(path)}"
    body = "".join(out).rstrip()
    new = (body + "\n\n" if body else "") + block
    _write(path, new, dry_run)
    return f"{'updated' if had else 'added':10} {_show(path)}"


def _fortiagent(command: str, args: list[str], dry_run: bool) -> str:
    exe = shutil.which("fortiagent")
    if not exe:
        return "skipped    fortiagent: the fortiagent command is not on PATH"
    def run(*a: str) -> subprocess.CompletedProcess:
        return subprocess.run([exe, *a], capture_output=True, text=True, timeout=120, check=False)
    listed = run("mcp", "list", "--json")
    if listed.returncode != 0:
        return f"skipped    fortiagent: FortiAgent is not running ({(listed.stderr or listed.stdout).strip()[:120]})"
    try:
        rows = json.loads(listed.stdout or "[]")
        rows = rows.get("servers", rows) if isinstance(rows, dict) else rows
    except json.JSONDecodeError:
        rows = []
    have = any(isinstance(r, dict) and (r.get("id") == SERVER or r.get("name") == SERVER) for r in rows)
    if dry_run:
        return f"{'updated' if have else 'added':10} fortiagent mcp server '{SERVER}' (dry run)"
    res = run("mcp", "update" if have else "add", SERVER, "--", command, *args)
    if res.returncode != 0:
        return f"failed     fortiagent: {(res.stderr or res.stdout).strip()[:200]}"
    return f"{'updated' if have else 'added':10} fortiagent mcp server '{SERVER}'"


def install_mcp(client: str, *, readonly: bool = False, dry_run: bool = False, cwd: Path | None = None) -> str:
    """Write the fortisoar server into one client's config. Returns one report line."""
    cwd = cwd or Path.cwd()
    command, args = _server_command()
    env = _env(readonly)
    if client == "claude":
        entry = {"command": command, "args": args, **({"env": env} if env else {})}
        return _merge_json(cwd / ".mcp.json", "mcpServers", entry, dry_run)
    if client == "copilot":
        home = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")
        entry = {"type": "local", "command": command, "args": args, **({"env": env} if env else {}), "tools": ["*"]}
        return _merge_json(home / "mcp-config.json", "mcpServers", entry, dry_run)
    if client == "opencode":
        entry = {"type": "local", "command": [command, *args], **({"environment": env} if env else {}), "enabled": True}
        return _merge_json(cwd / "opencode.json", "mcp", entry, dry_run)
    if client == "codex":
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        return _merge_codex(home / "config.toml", _codex_block(command, args, env), dry_run)
    if client == "fortiagent":
        return _fortiagent(command, args, dry_run)
    raise SystemExit(f"unknown client {client!r}; choose from {', '.join(CLIENTS)}")


def install_skills(client: str, *, dry_run: bool = False, cwd: Path | None = None) -> list[str]:
    cwd = cwd or Path.cwd()
    if dry_run:
        where = {"claude": ".claude/skills", "fortiagent": "the running FortiAgent"}.get(client, ".agents/skills + AGENTS.md")
        return [f"skills     {len(skills_cmd.bundled())} skills into {where} (dry run)"]
    if client == "fortiagent":
        try:
            return skills_cmd.install_fortiagent()
        except SystemExit as exc:
            return [f"skipped    fortiagent skills: {exc}"]
    # Relative to the folder the agent starts in, so AGENTS.md names portable paths.
    rel = Path(".claude/skills" if client == "claude" else ".agents/skills")
    lines = skills_cmd.install(cwd / rel)
    if client != "claude":
        lines.append(skills_cmd.write_agents_md(cwd / "AGENTS.md", rel))
    return lines


_NEXT = {
    "claude": "start `claude` in this folder and approve the fortisoar server when asked",
    "codex": "run `codex mcp list` (fortisoar reads enabled), then start `codex`",
    "copilot": "start `copilot` in this folder and type /mcp (fortisoar is listed)",
    "opencode": "restart `opencode` in this folder",
    "fortiagent": "open a New chat in FortiAgent",
}


def cmd_install(args: argparse.Namespace) -> int:
    clients = args.client or detect()
    if not clients:
        print("No supported coding agent found on PATH (claude, codex, copilot, opencode, fortiagent). "
              "Install one, or name it with --client.")
        return 2
    failed = False
    for client in clients:
        print(f"--- {client} ---")
        line = install_mcp(client, readonly=args.readonly, dry_run=args.dry_run)
        print(line)
        failed = failed or line.startswith("failed")
        if not args.no_skills:
            lines = install_skills(client, dry_run=args.dry_run)
            installed = sum(1 for x in lines if "skills block" not in x and x.split()[:1] and x.split()[0] in ("installed", "updated", "unchanged"))
            if args.verbose or any(x.startswith(("failed", "skipped", "skills", "kept")) for x in lines):
                print("\n".join(lines))
            else:
                print(f"skills     {installed} skills ready")
            failed = failed or any(x.startswith("failed") for x in lines)
        if not args.dry_run:
            print(f"next:      {_NEXT[client]}")
    return 1 if failed else 0


def build_subparser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("install", help="add the FortiSOAR MCP server and the skills to your coding agents (no copy and paste)")
    p.add_argument("--client", action="append", choices=CLIENTS,
                   help="only this agent (repeatable); default: every supported agent found on PATH")
    p.add_argument("--no-skills", action="store_true", help="add the MCP server only")
    p.add_argument("--readonly", action="store_true", help="read-only server: adds FSR_MCP_READONLY=1")
    p.add_argument("--dry-run", action="store_true", help="print what would change, write nothing")
    p.add_argument("--verbose", action="store_true", help="list every skill")
    p.set_defaults(func=cmd_install)
