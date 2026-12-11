"""Copy .githooks/pre-push into this clone's hooks folder (shared by every worktree).

A copy, not a link: a link into a worktree breaks for every checkout once that worktree is removed.

The machine's global hooks (core.hooksPath) chain to a repo's own .git/hooks/pre-push, so this adds the
CI gate without bypassing them. Re-run after the hook changes. A different existing pre-push is kept as
pre-push.previous. Never writes into the global core.hooksPath dir, and never sets core.hooksPath.
"""

import subprocess
from pathlib import Path

root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
common = Path(subprocess.check_output(["git", "rev-parse", "--git-common-dir"], text=True, cwd=root).strip())
hooks = (root / common).resolve() / "hooks" if not common.is_absolute() else common / "hooks"
# Never write into the machine's global hooks dir (core.hooksPath): refuse instead.
global_hooks = subprocess.run(
    ["git", "config", "--global", "--get", "core.hooksPath"], capture_output=True, text=True, check=False
).stdout.strip()
if global_hooks and Path(global_hooks).expanduser().resolve() == hooks.resolve():
    raise SystemExit(f"hooks: refusing: {hooks} is the global core.hooksPath ({global_hooks}); this target never writes there")
hooks.mkdir(parents=True, exist_ok=True)
link = hooks / "pre-push"
target = root / ".githooks" / "pre-push"
body = target.read_bytes()
if link.is_file() and not link.is_symlink() and link.read_bytes() == body:
    print("pre-push hook: up to date (ruff check + pytest, what CI runs)")
    raise SystemExit(0)
if link.is_symlink() or link.exists():
    link.replace(hooks / "pre-push.previous")
    print(f"hooks: existing pre-push kept as {hooks / 'pre-push.previous'}")
link.write_bytes(body)
link.chmod(0o755)
print("pre-push hook: installed (ruff check + pytest, what CI runs)")
