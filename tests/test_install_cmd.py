"""``fsr-agentic-toolkit install``: each client's config gets the fortisoar server, nothing else is touched."""

import json
import tomllib

import pytest

from fsr_agentic_toolkit import install_cmd


@pytest.fixture(autouse=True)
def _homes(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "copilot"))
    monkeypatch.setattr(install_cmd, "_server_command", lambda: ("/venv/bin/fsr-agentic-toolkit", ["mcp"]))
    monkeypatch.chdir(tmp_path)


def test_claude_merges_into_project_mcp_json(tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    assert install_cmd.install_mcp("claude").startswith("added")
    data = json.loads((tmp_path / ".mcp.json").read_text())
    assert data["mcpServers"]["other"] == {"command": "x"}
    assert data["mcpServers"]["fortisoar"] == {"command": "/venv/bin/fsr-agentic-toolkit", "args": ["mcp"]}
    assert (tmp_path / ".mcp.json.bak").exists()
    assert install_cmd.install_mcp("claude").startswith("unchanged")


def test_copilot_writes_user_config_in_cli_form(tmp_path):
    install_cmd.install_mcp("copilot")
    entry = json.loads((tmp_path / "copilot" / "mcp-config.json").read_text())["mcpServers"]["fortisoar"]
    assert entry == {"type": "local", "command": "/venv/bin/fsr-agentic-toolkit", "args": ["mcp"], "tools": ["*"]}


def test_opencode_uses_its_own_shape(tmp_path):
    install_cmd.install_mcp("opencode", readonly=True)
    entry = json.loads((tmp_path / "opencode.json").read_text())["mcp"]["fortisoar"]
    assert entry["command"] == ["/venv/bin/fsr-agentic-toolkit", "mcp"]
    assert entry["environment"] == {"FSR_MCP_READONLY": "1"} and entry["enabled"] is True


def test_codex_replaces_only_its_own_tables(tmp_path):
    cfg = tmp_path / "codex" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text('model = "x"\n\n[mcp_servers.fortisoar]\ncommand = "old"\n\n[mcp_servers.fortisoar.env]\nA = "1"\n\n[mcp_servers.keep]\ncommand = "k"\n')
    assert install_cmd.install_mcp("codex").startswith("updated")
    data = tomllib.loads(cfg.read_text())
    assert data["model"] == "x" and data["mcp_servers"]["keep"] == {"command": "k"}
    assert data["mcp_servers"]["fortisoar"] == {"command": "/venv/bin/fsr-agentic-toolkit", "args": ["mcp"], "startup_timeout_sec": 60}
    assert install_cmd.install_mcp("codex").startswith("unchanged")


def test_dry_run_writes_nothing(tmp_path):
    install_cmd.install_mcp("claude", dry_run=True)
    assert not (tmp_path / ".mcp.json").exists()


def test_broken_json_is_refused_not_overwritten(tmp_path):
    (tmp_path / ".mcp.json").write_text("{not json")
    with pytest.raises(SystemExit):
        install_cmd.install_mcp("claude")
    assert (tmp_path / ".mcp.json").read_text() == "{not json"


def test_skills_for_codex_form_clients_write_agents_md(tmp_path):
    lines = install_cmd.install_skills("copilot")
    assert (tmp_path / ".agents" / "skills").is_dir()
    assert "AGENTS.md" in lines[-1]
    assert ".agents/skills/" in (tmp_path / "AGENTS.md").read_text()


def test_report_shows_paths_as_typed(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CODEX_HOME")
    assert install_cmd.install_mcp("claude") == "added      ./.mcp.json"
    assert install_cmd.install_mcp("codex") == "added      ~/.codex/config.toml"
