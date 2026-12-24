"""``fsr-agentic-toolkit skills``: put the toolkit's agent skills where an agent reads them.

The skills ship inside the package (``fsr_agentic_toolkit/skills/<name>/SKILL.md``).
Claude Code loads a skill folder from ``.claude/skills``; agents that read
``AGENTS.md`` (Codex, OpenCode) get a marked block that lists each skill and
points at its installed file. FortiAgent keeps skills in its own engine: they are
filed through the engine's skill import (the route its Skills dialog uses) and applied.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import shutil
import sys
import tarfile
import time
import urllib.error
import urllib.request
from importlib import resources
from pathlib import Path

_BEGIN = "<!-- fsr-agentic-toolkit skills: begin -->"
_END = "<!-- fsr-agentic-toolkit skills: end -->"


def bundled() -> dict[str, Path]:
    """Skill name -> its packaged folder."""
    root = Path(str(resources.files("fsr_agentic_toolkit") / "skills"))
    return {p.name: p for p in sorted(root.iterdir()) if (p / "SKILL.md").is_file()}


def _description(skill_md: Path) -> str:
    """The ``description`` in the skill's YAML header, on one line."""
    import yaml

    text = skill_md.read_text(encoding="utf-8")
    head = yaml.safe_load(text.split("\n---", 1)[0].removeprefix("---")) if text.startswith("---") else None
    return " ".join(str((head or {}).get("description") or "").split())


#: Skills that were folded into another one: an old copy left beside it would compete for the same requests.
RETIRED = {"widget-angularjs": "widget-building", "widget-design": "widget-building",
           "fsr-widget-design": "widget-building"}  # its name before 0.4.37


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and not any(x.startswith(".") or x == "__pycache__" for x in p.relative_to(folder).parts)}


def install(dest: Path, *, force: bool = False) -> list[str]:
    """Copy every bundled skill into ``dest``; returns one status line per skill.

    A skill folder that exists and differs is left alone unless ``force``, so a
    team's local edits are never overwritten silently.
    """
    out = []
    dest.mkdir(parents=True, exist_ok=True)
    for name, src in bundled().items():
        target = dest / name
        if target.exists():
            if _files(target) == _files(src):
                out.append(f"unchanged  {name}")
                continue
            if not force:
                out.append(f"kept       {name} (differs from the bundled copy; --force to replace)")
                continue
            shutil.rmtree(target)
        shutil.copytree(src, target)
        out.append(f"installed  {name}")
    for old, now in RETIRED.items():
        if not (dest / old / "SKILL.md").is_file():
            continue
        if force:
            shutil.rmtree(dest / old)
            out.append(f"removed    {old} (now part of {now})")
        else:
            out.append(f"retired    {old} is now part of {now}: delete the folder, or --force to remove it")
    return out


# Measured in the eval rounds: agents searched the tool list 1-6 times per run before their first real call.
_TOOL_MAP = (
    ("The box, a goal's modules, connectors, access", "`survey_box(goal=...)` (start here)"),
    ("Records: find, count, group, duplicates, free text", "`find_records`, one record `get_record`, history `record_timeline`"),
    ("Fields and picklists", "`describe_module`, `picklists`"),
    ("Write records", "`create_record` (`upsert=`), `update_record`, `link_records`; prove it with `verify_write`"),
    ("Playbooks: find, read", "`list_playbooks(match=...)`, `get_playbook_yaml`, `list_playbook_runs`, `get_playbook_run`"),
    ("Playbooks: write", "`playbook_yaml_reference`, `compile_playbook_yaml`, `publish_playbook`, `run_playbook` (waits)"),
    ("A run failed or did nothing", "`debug_playbook_run`, then `repair_playbook`, `publish_playbook`, `run_playbook`"),
    ("Alerts: investigate", "`investigate_alert`, `lookup_connector_operation`, `run_connector_operation`"),
    ("Connectors", "`list_connectors`, `healthcheck_connector`, `setup_connector`, `search_content_hub`, `install_connector`"),
    ("Dashboards and widgets", ("`list_dashboards`, `get_dashboard`, `widget_config_fields`, "
                                "`create_dashboard` (dry_run first), `update_dashboard`, `verify_widget`")),
    ("Modules", "`provision_module`"),
    ("Plan a use case", "`plan_use_case`"),
)


def agents_md_block(skills_dir: Path) -> str:
    lines = [_BEGIN, "## FortiSOAR skills", "",
             "Before a FortiSOAR task, read the matching skill file and follow it:", ""]
    for name, src in bundled().items():
        lines.append(f"- **{name}** (`{skills_dir / name / 'SKILL.md'}`): {_description(src / 'SKILL.md')}")
    lines += ["", "## fortisoar tools by job", "",
              "Call these by name; no need to search the tool list first.", ""]
    lines += [f"- {job}: {tools}" for job, tools in _TOOL_MAP]
    lines.append(_END)
    return "\n".join(lines) + "\n"


def write_agents_md(path: Path, skills_dir: Path) -> str:
    """Add or refresh the marked block in ``path``; text outside it is untouched."""
    block = agents_md_block(skills_dir)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if _BEGIN in text and _END in text:
        start, end = text.index(_BEGIN), text.index(_END) + len(_END)
        text = text[:start] + block.rstrip("\n") + text[end:]
        verb = "updated"
    else:
        text = (text.rstrip("\n") + "\n\n" if text else "") + block
        verb = "added"
    path.write_text(text, encoding="utf-8")
    return f"{verb} the skills block in {path}"


def _fortiagent_runtime() -> Path:
    """The engine's runtime file (host, port, token). FORTIAGENT_RUNTIME overrides."""
    if os.environ.get("FORTIAGENT_RUNTIME"):
        return Path(os.environ["FORTIAGENT_RUNTIME"]).expanduser()
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    elif sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / "ftnt-ai-agent-harness" / "engine" / "runtime.json"


def _engine(rt: dict, method: str, path: str, body: dict | None = None) -> dict:
    """One engine call. ``rt`` is refreshed from runtime.json before every retry: a restarted engine listens on a new
    port with a new token, and retrying the old endpoint only waits out timeouts (live: 139 s for one install)."""
    data = None if body is None else json.dumps(body).encode()
    for attempt in range(4):
        if attempt:
            try:
                rt.update(json.loads(_fortiagent_runtime().read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        req = urllib.request.Request(
            f"http://{rt['host']}:{rt['port']}/v1{path}", method=method, data=data,
            headers={"Authorization": f"Bearer {rt['token']}", "content-type": "application/json"})
        t0 = time.monotonic()
        try:
            # A healthy engine answers in well under a second (live 1.0.2: GET /skills 0.1-1 s, an import 0.4-0.6 s).
            with urllib.request.urlopen(req, timeout=20) as r:
                text = r.read().decode()
            break
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"{method} {path} answered {exc.code}: {exc.read().decode()[:900]}") from None
        except (TimeoutError, ConnectionError, urllib.error.URLError) as exc:
            print(f"engine {method} {path}: {type(exc).__name__} after {time.monotonic() - t0:.1f}s "
                  f"(port {rt['port']}); retrying", file=sys.stderr)
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
        finally:
            took = time.monotonic() - t0
            if took > 5:
                print(f"engine {method} {path} took {took:.1f}s", file=sys.stderr)
    return json.loads(text) if text else {}


def _fortiagent_manifest(md: str, tags: list[str]) -> str:
    """SKILL.md with FortiAgent's extension block added to its frontmatter: autoLoad on, and the toolkit's tags."""
    lines = md.split("\n")
    if not lines or lines[0].strip() != "---" or "---" not in lines[1:]:
        raise ValueError("SKILL.md has no frontmatter")
    end = lines.index("---", 1)
    block = [f"{_FORTIAGENT_EXTENSION}:", "  autoLoad: true", "  tags:"] + [f"    - {t}" for t in tags]
    return "\n".join(lines[:end] + block + lines[end:])


def _skill_archive(name: str, folder: Path, manifest: str) -> str:
    """The skill folder as a base64 .tar.gz whose top-level directory is the skill id, the layout the engine imports."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for f in sorted(folder.rglob("*")):
            rel = f.relative_to(folder)
            if not f.is_file() or any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
                continue
            data = manifest.encode("utf-8") if rel.as_posix() == "SKILL.md" else f.read_bytes()
            info = tarfile.TarInfo(f"{name}/{rel.as_posix()}")
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def install_fortiagent(*, force: bool = False) -> list[str]:
    """File and apply every bundled skill in the running FortiAgent engine.

    Each one is tagged with the toolkit version. A skill already filed by this version
    is left alone; one filed by an older toolkit is updated; a skill of the same id that
    the toolkit did not file (the user's own) is kept unless ``force``."""
    rf = _fortiagent_runtime()
    if not rf.is_file():
        raise SystemExit(f"FortiAgent is not running here (no {rf}). Start FortiAgent, then run this again.")
    rt = json.loads(rf.read_text(encoding="utf-8"))
    have = {}
    for s in (_engine(rt, "GET", "/skills").get("skills") or []):
        if isinstance(s, dict) and s.get("id"):
            have[s["id"]] = s
    try:
        from importlib.metadata import version
        ver = version("fsr-agentic-toolkit")
    except Exception:  # noqa: BLE001
        ver = "dev"
    mine, this = "fsr-toolkit", "fsr-toolkit-v" + re.sub(r"[^a-z0-9]+", "-", ver.lower()).strip("-")
    out = []
    for name, src in bundled().items():
        md = (src / "SKILL.md").read_text(encoding="utf-8")
        cur = have.get(name)
        tags = set((cur or {}).get("tags") or [])
        if cur is not None and this in tags and not force:
            out.append(f"unchanged  {name}")
            continue
        if cur is not None and mine not in tags and not force:
            out.append(f"kept       {name} (not installed by this toolkit; --force to replace)")
            continue
        # The whole folder goes as one archive, so the references/ files travel with SKILL.md. The toolkit's
        # tags ride in SKILL.md's FortiAgent extension block, which is how a later install finds its own copy.
        tags = ["fortisoar", mine, this]
        try:
            manifest = _fortiagent_manifest(md, tags)
            res = _engine(rt, "POST", "/skills/import", {"archiveBase64": _skill_archive(name, src, manifest)})
            if res.get("status") == "pending":
                _engine(rt, "POST", f"/skills/proposals/{res['proposalId']}/apply",
                        {"expectedRevision": res["revision"]})
            out.append(f"{'updated' if cur else 'installed':10} {name}")
        except Exception as exc:  # noqa: BLE001 - report each skill, keep going
            out.append(f"failed     {name}: {str(exc)[:160]}")
    out += [f"retired    {old} is now part of {now}: delete it in FortiAgent's skill list"
            for old, now in RETIRED.items() if old in have]
    return out


_FORTIAGENT_EXTENSION = "ftnt-ai-agent"  # FortiAgent's frontmatter key for its own skill fields (autoLoad, tags)

_CLIENT_DIRS = {"claude": ".claude/skills", "codex": ".agents/skills", "opencode": ".agents/skills"}


def _project_of(skills_dir: Path) -> Path:
    """The project a skills folder belongs to: ``<project>/.agents/skills`` (or ``.opencode``/``.codex``) -> ``<project>``.

    AGENTS.md goes there, next to the skills it lists. A bare relative default followed the shell's working folder
    instead, and once wrote a block into an unrelated repo that named skills in a temporary folder."""
    parts = skills_dir.parts
    if len(parts) >= 2 and parts[-1] == "skills" and parts[-2] in (".agents", ".opencode", ".codex"):
        return skills_dir.parent.parent
    return Path(".")


def cmd_skills(args: argparse.Namespace) -> int:
    client = getattr(args, "client", None)
    if client == "fortiagent":
        lines = install_fortiagent(force=args.force)
        print("\n".join(lines))
        print("Open a new FortiAgent chat to use them (Skills in the sidebar lists them).")
        return 1 if any(x.startswith("failed") for x in lines) else 0
    if client in ("codex", "opencode"):
        args.install = True
        args.dir = args.dir if args.dir != ".claude/skills" else _CLIENT_DIRS[client]
        args.agents_md = args.agents_md or str(_project_of(Path(args.dir).expanduser()) / "AGENTS.md")
    elif client == "claude":
        args.install = True

    if not args.install and not args.agents_md:
        for name, src in bundled().items():
            print(f"{name:22} {_description(src / 'SKILL.md')}")
        return 0
    dest = Path(args.dir).expanduser()
    if args.install:
        for line in install(dest, force=args.force):
            print(line)
    if args.agents_md:
        print(write_agents_md(Path(args.agents_md).expanduser(), dest))
    return 0


def build_subparser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("skills", help="list the agent skills, or install them for your coding agent")
    p.add_argument("--install", action="store_true", help="copy the skills into --dir")
    p.add_argument("--dir", default=".claude/skills", help="skills folder (default .claude/skills, Claude Code)")
    p.add_argument("--force", action="store_true", help="replace installed skills that differ")
    p.add_argument("--client", choices=["claude", "codex", "opencode", "fortiagent"],
                   help="install for this agent: claude (.claude/skills), codex/opencode "
                        "(.agents/skills + AGENTS.md), fortiagent (into the running FortiAgent)")
    p.add_argument("--agents-md", metavar="PATH", help="add/refresh a skills block in this AGENTS.md (Codex, OpenCode)")
    p.set_defaults(func=cmd_skills)
