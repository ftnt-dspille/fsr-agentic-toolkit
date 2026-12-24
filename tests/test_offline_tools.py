"""Tools that only touch local files run with no box configured."""
import json

import pytest

from fsr_agentic_toolkit import cli
from fsr_agentic_toolkit.verbs import lanes, mcp
from fsr_agentic_toolkit.verbs.tools import REGISTRY


@pytest.fixture(autouse=True)
def _no_box(monkeypatch, tmp_path):
    for k in ("FSR_BASE_URL", "FSR_HOST", "FSR_API_KEY", "FSR_USERNAME", "FSR_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PYFSR_INSTANCES", str(tmp_path / "none.toml"))
    monkeypatch.setenv("HOME", str(tmp_path))


def test_the_command_line_scaffolds_and_lints_without_a_box(tmp_path, capsys):
    folder = str(tmp_path / "w")
    assert cli.main(["call", "scaffold_widget", json.dumps({"directory": folder, "name": "myTile", "title": "My tile"})]) == 0
    assert cli.main(["call", "lint_widget", json.dumps({"path": folder}), "--json"]) == 0
    assert "missing required configuration" not in capsys.readouterr().out


def test_the_server_runs_them_when_the_box_cannot_be_reached():
    class Down:
        def client(self, alias):
            raise RuntimeError("box is down")

        def names(self):
            return ["one"]

    assert "box is down" not in mcp._route_call(Down(), "playbook_yaml_reference", {})[0].text
    assert "box is down" in mcp._route_call(Down(), "find_records", {"module": "alerts"})[0].text


def test_the_offline_list_names_real_tools():
    assert set(REGISTRY) >= lanes.OFFLINE_TOOLS
