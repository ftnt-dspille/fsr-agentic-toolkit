"""The widget-building skill: its reference files exist, and every rule id it names is in the catalogue."""
from __future__ import annotations

import re
from pathlib import Path

from fsr_agentic_toolkit.widget_rules import BY_ID

SKILL = Path(__file__).parent.parent / "src/fsr_agentic_toolkit/skills/widget-building"
# hyphenated code-like words in backticks that are not lint rule ids (tool options, file names, product words)
NOT_RULES = {"read-back", "lint-angular", "lint-testids", "widget-building", "dashboard-building",
             "expect-version", "pip-install", "content-hub", "skill-only", "skill-only,", "chmod-r", "cs-field",
             "data-ng-controller", "ng-controller", "modal-header", "modal-body", "modal-footer", "bg-white", "control-label",
             "form-control", "form-group"}
# AngularJS directives, HTML attributes and events that are written in backticks, not rule ids
# the house style names CSS classes, properties and theme tokens, not lint rules
STYLE_FILES = {"design.md", "design-patterns.md"}
FRAMEWORK_PREFIXES = ("ng-", "data-", "cs-", "on-", "x-")


def _ids(text: str) -> set[str]:
    return set(re.findall(r"`([a-z][a-z0-9]*(?:-[a-z0-9]+)+)`", text))


def test_the_skill_names_its_reference_files_and_they_exist():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    named = set(re.findall(r"references/([a-z-]+\.md)", text))
    assert named == {p.name for p in (SKILL / "references").glob("*.md")}
    for name in named:
        assert (SKILL / "references" / name).is_file(), name


def test_every_rule_id_the_skill_names_is_in_the_catalogue():
    unknown = set()
    for path in [SKILL / "SKILL.md", *(SKILL / "references").glob("*.md")]:
        if path.name in STYLE_FILES:
            continue
        for word in _ids(path.read_text(encoding="utf-8")):
            if word not in BY_ID and word not in NOT_RULES and not word.startswith(FRAMEWORK_PREFIXES):
                unknown.add((path.name, word))
    assert not unknown, f"the skill names rule ids the catalogue does not have: {sorted(unknown)}"


def test_the_skill_frontmatter_matches_its_folder_name():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert re.search(r"^name:\s*widget-building\s*$", text, re.MULTILINE)
    assert "lint_widget" in text and "dashboard-building" in text
