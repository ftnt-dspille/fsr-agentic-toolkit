"""Link .githooks/pre-push into this clone's hooks folder (shared by every worktree).

The machine's global hooks (core.hooksPath) chain to a repo's own .git/hooks/pre-push, so this adds the
CI gate without bypassing them. Re-running is safe: it only (re)points the link.
"""

import subprocess
from pathlib import Path

root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
common = Path(subprocess.check_output(["git", "rev-parse", "--git-common-dir"], text=True, cwd=root).strip())
hooks = (root / common).resolve() / "hooks" if not common.is_absolute() else common / "hooks"
hooks.mkdir(parents=True, exist_ok=True)
link = hooks / "pre-push"
target = root / ".githooks" / "pre-push"
if link.is_symlink() or link.exists():
    if link.resolve() == target.resolve():
        print("pre-push hook: already installed (ruff check + pytest, what CI runs)")
        raise SystemExit(0)
    link.replace(link.with_suffix(".old"))
link.symlink_to(target)
print("pre-push hook: installed (ruff check + pytest, what CI runs)")
