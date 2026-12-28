"""Fail if a `>=` floor on one of our own packages names a version PyPI does not have.

CI installs from PyPI, so a floor such as ``pyfsr>=0.38.9`` that is merged before that release is
published turns every job red for a reason no PR touched. Run from the pre-push hook and `make ci`.
A network error is a warning, not a failure: the check cannot prove anything offline.
"""

import re
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

OWN_PACKAGES = ("pyfsr", "fsr-playbooks")
ROOT = Path(__file__).resolve().parent.parent
FLOOR = re.compile(r">=\s*([0-9][^,;\s]*)")


def declared(pyproject: dict) -> list[tuple[str, str]]:
    project = pyproject["project"]
    reqs = list(project.get("dependencies", []))
    for extra in project.get("optional-dependencies", {}).values():
        reqs.extend(extra)
    out = []
    for req in reqs:
        name = re.split(r"[\s<>=!~\[;]", req, maxsplit=1)[0].strip().lower()
        if name in OWN_PACKAGES:
            m = FLOOR.search(req)
            if m:
                out.append((name, m.group(1)))
    return out


def on_pypi(name: str, version: str) -> bool | None:
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    try:
        with urllib.request.urlopen(url, timeout=15):
            return True
    except urllib.error.HTTPError as exc:
        return False if exc.code == 404 else None
    except OSError:
        return None


def serving(name: str, version: str, wait: int) -> bool | None:
    """on_pypi, polling up to `wait` seconds: a release lands on the JSON API before pip's index serves it."""
    deadline = time.monotonic() + wait
    while True:
        ok = on_pypi(name, version)
        if ok is not False or time.monotonic() >= deadline:
            return ok
        print(f"check_floors: {name}=={version} not served yet; retrying", file=sys.stderr)
        time.sleep(20)


def main() -> int:
    # `--wait SECONDS` (CI): ride out PyPI lag right after a release instead of failing every job.
    wait = int(sys.argv[sys.argv.index("--wait") + 1]) if "--wait" in sys.argv else 0
    with (ROOT / "pyproject.toml").open("rb") as fh:
        floors = sorted(set(declared(tomllib.load(fh))))
    bad = []
    for name, version in floors:
        ok = serving(name, version, wait)
        if ok is None:
            print(f"check_floors: could not reach PyPI for {name}>={version}; not checked", file=sys.stderr)
        elif not ok:
            bad.append(f"{name}>={version}")
    if bad:
        print("check_floors: these floors name versions not on PyPI yet (CI installs from PyPI and would fail):\n  "
              + "\n  ".join(bad) + "\nPublish the dependency first (or wait a minute if you just did: PyPI lags), or lower the floor.", file=sys.stderr)
        return 1
    print(f"check_floors: {len(floors)} floor(s) on our own packages exist on PyPI", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
