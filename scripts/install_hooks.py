"""Copy .githooks/pre-push into this clone's hooks folder (shared by every worktree).

A copy, not a link: a link into a worktree breaks for every checkout once that worktree is removed.

The machine's global hooks (core.hooksPath) chain to a repo's own .git/hooks/pre-push, so this adds the
CI gate without bypassing them. Re-run after the hook changes; it replaces only its own copy.
"""

import subprocess
from pathlib import Path

root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
common = Path(subprocess.check_output(["git", "rev-parse", "--git-common-dir"], text=True, cwd=root).strip())
hooks = (root / common).resolve() / "hooks" if not common.is_absolute() else common / "hooks"
hooks.mkdir(parents=True, exist_ok=True)
link = hooks / "pre-push"
target = root / ".githooks" / "pre-push"
body = target.read_bytes()
if link.is_file() and not link.is_symlink() and link.read_bytes() == body:
    print("pre-push hook: up to date (ruff check + pytest, what CI runs)")
    raise SystemExit(0)
if link.is_symlink() or link.exists():
    link.replace(link.with_suffix(".old"))
link.write_bytes(body)
link.chmod(0o755)
print("pre-push hook: installed (ruff check + pytest, what CI runs)")
