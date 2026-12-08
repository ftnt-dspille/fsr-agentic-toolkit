from pathlib import Path

from fsr_agentic_toolkit.skills_cmd import _project_of


def test_agents_md_goes_next_to_the_skills_it_lists(tmp_path):
    assert _project_of(tmp_path / "proj" / ".opencode" / "skills") == tmp_path / "proj"
    assert _project_of(tmp_path / "proj" / ".agents" / "skills") == tmp_path / "proj"
    assert _project_of(Path(".agents/skills")) == Path(".")
    assert _project_of(tmp_path / "somewhere") == Path(".")
