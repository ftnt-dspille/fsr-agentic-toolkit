"""Appliance command tools: the read-only list, the destructive hints and the SSH call (no box: ssh is faked)."""

import subprocess

import pytest

from fsr_agentic_toolkit import appliance_tools as A
from fsr_agentic_toolkit.verbs import tools

ENV = {"FSR_SSH_HOST": "fortisoar.example.com", "FSR_SSH_USER": "csadmin", "FSR_SSH_KEY_PATH": "/k", "FSR_SSH_SUDO": "1"}


@pytest.mark.parametrize("cmd", [
    "csadm services --status", "csadm ha show-health", "df -h", "systemctl status nginx",
    "journalctl -u uwsgi -n 100 --no-pager", "tail -n 200 /var/log/cyops/cyops-integrations/connectors.log",
])
def test_read_list_accepts_reads(cmd):
    assert A._is_read_command(cmd)


@pytest.mark.parametrize("cmd", [
    "csadm services --restart", "csadm services --status; reboot", "df -h | sh", "tail -n 5 /etc/shadow",
    "tail -n 5 /var/log/../../etc/shadow", "cat /etc/passwd", "rm -rf /", "systemctl restart nginx",
    "csadm services --status $(id)", "csadm log --collect",
])
def test_read_list_refuses_everything_else(cmd):
    assert not A._is_read_command(cmd)


@pytest.fixture
def fake_ssh(monkeypatch):
    calls = []
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(A.subprocess, "run", run)
    return calls


def test_read_command_runs_over_ssh_with_sudo_for_csadm(fake_ssh):
    out = A._h_run_read_command(None, command="csadm  services --status")
    assert out["exit_code"] == 0 and out["stdout"] == "ok\n"
    assert fake_ssh[0][-1] == "sudo -n csadm services --status"
    assert "csadmin@fortisoar.example.com" in fake_ssh[0] and "BatchMode=yes" in fake_ssh[0]


def test_read_command_refuses_a_change(fake_ssh):
    with pytest.raises(ValueError, match="not on the read-only list"):
        A._h_run_read_command(None, command="csadm services --restart")
    assert fake_ssh == []


def test_csadm_refuses_shell_syntax_and_runs_one_command(fake_ssh):
    with pytest.raises(ValueError, match="one csadm command"):
        A._h_run_csadm_command(None, args="services --restart; reboot")
    A._h_run_csadm_command(None, args="csadm services --restart")
    assert fake_ssh[0][-1] == "sudo -n csadm services --restart"


def test_missing_ssh_settings_name_what_to_set(monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("FSR_BASE_URL", raising=False)
    with pytest.raises(ValueError, match="FSR_SSH_USER"):
        A._ssh_target()


def test_tiers_and_group():
    spec = {s.name: s for s in A.APPLIANCE_SPECS}
    assert not spec["run_read_command"].mutating
    assert spec["run_csadm_command"].destructive and spec["run_any_command"].destructive
    assert all(s.group == "appliance" for s in A.APPLIANCE_SPECS)


def test_change_tools_are_destructive_hinted_and_take_no_confirm(fake_ssh, monkeypatch):
    monkeypatch.setenv("FSR_MCP_TOOL_GROUPS", "appliance")
    for name in ("run_any_command", "run_csadm_command"):
        spec = tools.REGISTRY[name]
        assert spec.destructive and "confirm" not in spec.input_schema["properties"], name
    # no gate: the command is handed to the SSH runner (the client's approval prompt is the gate)
    monkeypatch.setattr(A, "_run_on_box", lambda command, **kw: {"command": command, "exit_code": 0})
    out = tools.dispatch(object(), "run_any_command", {"command": "uptime", "confirm": True})
    assert out == {"command": "uptime", "exit_code": 0}


def test_colour_codes_are_stripped(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(A.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout="nginx...[\x1b[48;5;34mRunning\x1b[0m]\n", stderr=""))
    assert A._h_run_read_command(None, command="csadm services --status")["stdout"] == "nginx...[Running]\n"
