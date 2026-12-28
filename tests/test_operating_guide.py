"""The guide an agent reads at connect time names only tools the server has."""

import inspect
import re

from fsr_agentic_toolkit.verbs import tools
from fsr_agentic_toolkit.verbs.mcp import OPERATING_GUIDE


def test_the_guide_names_no_removed_tool():
    source = inspect.getsource(tools)
    folded = set(re.findall(r'Fold\("([a-z_]+)"', source))
    assert "build_playbook" in folded
    gone = (folded | tools._DROPPED) - {t.name for t in tools._TOOLS}
    named = set(re.findall(r"[a-z]+(?:_[a-z]+)*", OPERATING_GUIDE))
    assert not gone & named
