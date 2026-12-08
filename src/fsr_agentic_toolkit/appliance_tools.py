"""Appliance tools: run commands on the FortiSOAR box itself over SSH.

Three tools, from narrow to broad, so an agent reaches for the narrowest one that does the job:

- ``run_read_command``: a fixed list of commands that only read (csadm status reads, disk, memory,
  service status, recent logs). Marked read-only, so a client that auto-allows reads may run it.
- ``run_csadm_command``: any ``csadm`` subcommand. Changes the box (restart services, HA, certs,
  licences), so it needs ``confirm=true``.
- ``run_any_command``: any shell command. Root-equivalent; needs ``confirm=true``.

The group is off by default (``FSR_MCP_TOOL_GROUPS=appliance``) and needs SSH key access:
``FSR_SSH_HOST`` (default: the host of ``FSR_BASE_URL``), ``FSR_SSH_PORT`` (22), ``FSR_SSH_USER``,
``FSR_SSH_KEY_PATH``. A non-root user runs csadm through ``sudo -n`` (``FSR_SSH_SUDO=0`` turns that off).
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from typing import Any
from urllib.parse import urlparse

from .spec import ToolSpec, _obj

_MAX_OUT = 20_000
_TIMEOUT_MAX = 1800.0

# Commands that only read. Each entry is a full-match regex over the command as typed; arguments are
# limited to plain words, numbers and log paths, and the whole command may hold no shell syntax.
_N = r"\d{1,5}"
_SVC = r"[\w@.-]+"
_LOG = r"/var/log/[\w./-]+"
READ_COMMANDS: tuple[str, ...] = (
    r"csadm services --status",
    r"csadm license --show-details",
    r"csadm license --get-device-uuid",
    r"csadm ha list-nodes",
    r"csadm ha show-health",
    r"csadm ha get-replication-stat",
    r"csadm db --getsize",
    r"csadm network list-proxy",
    r"df -h",
    r"free -m",
    r"uptime",
    r"hostname",
    r"cat /etc/os-release",
    rf"systemctl status {_SVC}( --no-pager)?",
    rf"systemctl is-active {_SVC}",
    rf"journalctl -u {_SVC} -n {_N}( --no-pager)?",
    rf"tail -n {_N} {_LOG}",
    r"rpm -qa",
    rf"rpm -q {_SVC}",
    r"ps aux",
    r"ss -tlnp",
)
_READ_RE = [re.compile(rf"^{p}$") for p in READ_COMMANDS]
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SHELL_SYNTAX = re.compile(r"[;&|<>`$(){}\\\n*?\[\]~!]")


def _is_read_command(command: str) -> bool:
    c = " ".join(command.split())
    return not _SHELL_SYNTAX.search(c) and ".." not in c and any(r.match(c) for r in _READ_RE)


def _ssh_target(env: dict[str, str] | None = None) -> dict[str, str]:
    e = os.environ if env is None else env
    host = e.get("FSR_SSH_HOST") or (urlparse(e.get("FSR_BASE_URL", "")).hostname or "")
    user = e.get("FSR_SSH_USER", "")
    key = os.path.expanduser(e.get("FSR_SSH_KEY_PATH", ""))
    missing = [n for n, v in (("FSR_SSH_HOST or FSR_BASE_URL", host), ("FSR_SSH_USER", user), ("FSR_SSH_KEY_PATH", key)) if not v]
    if missing:
        raise ValueError(f"the appliance tools need SSH key access to the box; set {', '.join(missing)} in this server's env")
    return {"host": host, "user": user, "key": key, "port": e.get("FSR_SSH_PORT", "22"), "sudo": e.get("FSR_SSH_SUDO", "")}


def _run_on_box(command: str, *, timeout: float = 120.0, sudo_csadm: bool = False, env: dict[str, str] | None = None) -> dict[str, Any]:
    t = _ssh_target(env)
    remote = command
    # csadm always needs root: a non-root SSH user runs it through sudo -n (FSR_SSH_SUDO=0 turns that off).
    if sudo_csadm and t["user"] != "root" and t["sudo"] not in ("0", "false", "no"):
        remote = "sudo -n " + command
    argv = [
        "ssh", "-i", t["key"], "-p", str(t["port"]),
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=15",
        f"{t['user']}@{t['host']}", "--", remote,
    ]
    timeout = max(1.0, min(float(timeout), _TIMEOUT_MAX))
    try:
        p = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"command": command, "exit_code": None, "timed_out": True,
                "note": f"no answer within {int(timeout)}s; pass a larger timeout for a long command"}
    stdout, stderr = _ANSI.sub("", p.stdout), _ANSI.sub("", p.stderr)   # csadm colours its status words
    out = {"command": command, "exit_code": p.returncode,
           "stdout": stdout[-_MAX_OUT:], "stderr": stderr[-4000:]}
    if len(stdout) > _MAX_OUT:
        out["stdout_truncated"] = f"showing the last {_MAX_OUT} of {len(stdout)} characters"
    if p.returncode == 255 and not p.stdout:
        out["note"] = "ssh itself failed (connection, key or host key); see stderr"
    return out


def _h_run_read_command(client, *, command: str, timeout: float = 120.0) -> Any:
    if not _is_read_command(command):
        raise ValueError(
            f"{command!r} is not on the read-only list. Read commands: {', '.join(READ_COMMANDS)}. "
            "For a csadm command that changes the box use run_csadm_command; for anything else run_any_command "
            "(both need confirm=true)."
        )
    return _run_on_box(" ".join(command.split()), timeout=timeout, sudo_csadm=command.startswith("csadm "))


def _h_run_csadm_command(client, *, args: str, timeout: float = 300.0) -> Any:
    if re.search(r"[;&|<>`$\n]", args):
        raise ValueError("args is one csadm command: no ;, &&, |, redirects or $(...); use run_any_command for a shell line")
    words = shlex.split(args)
    if words and words[0] == "csadm":
        words = words[1:]
    if not words:
        raise ValueError("args is the csadm subcommand and its options, e.g. 'services --restart'")
    return _run_on_box("csadm " + " ".join(shlex.quote(w) for w in words), timeout=timeout, sudo_csadm=True)


def _h_run_any_command(client, *, command: str, timeout: float = 120.0) -> Any:
    if not command.strip():
        raise ValueError("command is empty")
    return _run_on_box(command, timeout=timeout)


_TIMEOUT = {"type": "number", "description": "Seconds to wait for the command (default 120, max 1800)."}

APPLIANCE_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "run_read_command",
        "Run a read-only command on the FortiSOAR appliance over SSH: csadm status reads (services --status, "
        "license --show-details, ha show-health, ha list-nodes, db --getsize ...), disk and memory, a service's "
        "status or recent journal, the tail of a /var/log file. Only a fixed list of commands is accepted; the "
        "error lists them. Nothing on the box changes. Returns {command, exit_code, stdout, stderr}.",
        _obj({"command": {"type": "string", "description": "The command exactly, e.g. 'csadm services --status' or 'tail -n 200 /var/log/cyops/cyops-integrations/connectors.log'."},
              "timeout": _TIMEOUT},
             ["command"]),
        _h_run_read_command,
        group="appliance",
    ),
    ToolSpec(
        "run_csadm_command",
        "Run a csadm command on the FortiSOAR appliance over SSH (the appliance admin CLI: services, ha, license, "
        "certs, db, network, log, upgrade). Use it for a csadm command that changes the box, such as "
        "'services --restart'; for a status read use run_read_command. Needs confirm=true: tell the user exactly "
        "what it will change first. Returns {command, exit_code, stdout, stderr}.",
        _obj({"args": {"type": "string", "description": "The csadm subcommand and options, without 'csadm', e.g. 'services --restart'."},
              "timeout": {"type": "number", "description": "Seconds to wait (default 300, max 1800)."},
              "confirm": {"type": "boolean", "description": "Must be true: the command can change or restart the box."}},
             ["args"]),
        _h_run_csadm_command,
        mutating=True,
        destructive=True,
        group="appliance",
    ),
    ToolSpec(
        "run_any_command",
        "Run any shell command on the FortiSOAR appliance over SSH. Root-equivalent: reach for run_read_command or "
        "run_csadm_command first, and use this only when neither fits. Needs confirm=true: show the user the exact "
        "command first. Returns {command, exit_code, stdout, stderr}.",
        _obj({"command": {"type": "string", "description": "The shell command to run on the box."},
              "timeout": _TIMEOUT,
              "confirm": {"type": "boolean", "description": "Must be true: the command runs as written, with the SSH user's rights."}},
             ["command"]),
        _h_run_any_command,
        mutating=True,
        destructive=True,
        group="appliance",
    ),
)
