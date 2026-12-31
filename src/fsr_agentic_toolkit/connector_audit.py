"""Score a connector repo against the connector-standards bar (the skill's 0-3 per part),
plus the playbook grade the same repo carries: every use-case playbook with its connector
steps, how many steps run offline (mock_result), and an optional live rehearse result.

    python -m fsr_agentic_toolkit.connector_audit <repo> [--rehearse-results FILE] [--json]

The bar (skill connector-standards): setup docs from nothing to working, the exact
permission per operation, use-case playbooks that exercise every operation, proof pictures
from both consoles, honest status, and saved response mocks per operation. A connector is
done when every part is proven, so the tier is Gold only when every part scores 3 and the
rehearse (when measured) is clean; Silver = every part at 2+; Bronze = no zero parts.

Everything here reads the repo and the files an audit already has: no box, no network, so
it runs before review and in CI. What it cannot see it says so (picture content, the exact
vendor-side shot to capture) instead of guessing.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - the toolkit venv always has yaml
    yaml = None

IMG_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg"}
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "dist", ".pytest_cache", "scratch"}
IMG_DIRS = ("images", "img", "evidence", "screenshots")
LEAK_PATTERNS = (
    (re.compile(r"\b10\.99\.\d{1,3}\.\d{1,3}\b"), "lab IP 10.99.x"),
    (re.compile(r"\b10\.100\.\d{1,3}\.\d{1,3}\b"), "lab IP 10.100.x"),
    (re.compile(r"(?i)\b(password|secret|api[_-]?key)\s*[:=]\s*[\"'][^\"']{6,}[\"']"), "hard-coded credential"),
)
PLACEHOLDER = re.compile(r"(?i)(example\.|<your-|placeholder|changeme|xxxx|REDACTED|\$\{"
                         r"|not-the-|not-a-|dummy|fake|sample|test[-_]?secret|invalid)")


# ---------------------------------------------------------------- the repo shape

def find_spec_dir(repo: Path) -> tuple[Path, dict]:
    """The connector spec (info.json) sits at the repo root, or in one named subdir."""
    candidates = [repo / "info.json"] + sorted(p / "info.json" for p in repo.iterdir()
                                               if p.is_dir() and not p.name.startswith("."))
    for f in candidates:
        if f.exists():
            info = json.loads(f.read_text(encoding="utf-8", errors="replace"))
            return f.parent, info
    found = [f for f in repo.glob("*/info.json")]
    raise SystemExit(f"no info.json under {repo} (looked at root and one level down; found: {found})")


def config_field_names(info: dict) -> list[str]:
    cfg = info.get("configuration") or {}
    fields = cfg.get("fields") if isinstance(cfg, dict) else None
    names: list[str] = []
    if isinstance(fields, list):
        names = [str(f.get("name") or f.get("key") or "") for f in fields if isinstance(f, dict)]
    elif isinstance(cfg, dict):
        names = [k for k in cfg if k != "fields"]
    return [n for n in names if n]


def real_ops(info: dict) -> list[dict]:
    return [o for o in (info.get("operations") or []) if o.get("operation")]


def docs_corpus(repo: Path, spec: Path) -> list[Path]:
    files = list(repo.glob("*.md")) + list(spec.glob("*.md")) + sorted(spec.glob("docs/**/*.md")) \
        + sorted(repo.glob("docs/**/*.md"))
    seen, out = set(), []
    for f in files:
        rp = f.resolve()
        if rp not in seen and f.is_file() and f.stat().st_size < 2_000_000:
            seen.add(rp)
            out.append(f)
    return out


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- the six parts

def _norm(s: str) -> str:
    """Fold config-field spelling: verify_ssl == 'verify SSL' == 'verify-ssl'."""
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def part_setup(repo: Path, spec: Path, info: dict) -> tuple[int, str, list[str], set[str]]:
    """Setup docs: prerequisites, every config field by name, a verify/health-check step."""
    corpus = docs_corpus(repo, spec)
    fields = config_field_names(info)
    best, best_bits, best_path, covered = 0, 0, None, set()
    for f in corpus:
        text = read(f).lower()
        prereq = any(k in text for k in ("app registration", "service principal", "register",
                                         "api key", "api token", "certificate", "oauth", "prerequisite",
                                         "client id", "client secret", "subscription"))
        flat = _norm(text)
        cov = {n for n in fields if n
               and re.search(rf"(?<![a-z0-9]){re.escape(_norm(n))}(?![a-z0-9])", flat)}
        verify = any(k in text for k in ("health check", "healthcheck", "test connectivity", "verify"))
        signals = int(prereq) + int(bool(cov)) + int(verify)
        if signals > best or (signals == best and len(cov) > len(covered)):
            best, best_path, covered = signals, f, cov
            best_bits = int(prereq) + (2 if cov else 0) + (4 if verify else 0)
    score = best  # 0-3: one point each for the prerequisite story, field coverage, the verify step
    gaps = []
    missing = [n for n in fields if n not in covered]
    if not fields:
        gaps.append("info.json declares no configuration fields - nothing to document or to check")
    elif best_path is None:
        gaps.append("no setup doc found under README/docs - write one: prereqs, every config field, a verify step")
    else:
        if not (best_bits & 1):
            gaps.append(f"{best_path.name}: no registration/prerequisite story (app registration, keys, certs)")
        if len(covered) < len(fields):
            gaps.append(f"{best_path.name}: config fields not documented by name: {', '.join(missing)}")
        if not (best_bits & 4):
            gaps.append(f"{best_path.name}: no verify/health-check step for the new user to confirm a working config")
    why = f"{best_path.name if best_path else 'no setup doc'}: " + \
        f"prereq={bool(best_bits & 1)}, fields {len(covered)}/{len(fields) or '-'}, verify={bool(best_bits & 4)}"
    return score, why, gaps, covered


def part_permissions(repo: Path, spec: Path, ops: list[dict]) -> tuple[int, str, list[str], set[str]]:
    """The exact permission each operation needs, listed per operation in the docs."""
    opnames = [o["operation"] for o in ops]
    candidates = sorted(set(spec.glob("docs/*.md")) | set(repo.glob("docs/*.md")) | set(spec.glob("*.md")))
    perm_docs = [f for f in candidates if "permission" in f.name.lower()
                 or re.search(r"(?im)^#+.*permission", read(f)[:4000])]
    covered: set[str] = set()
    doc = perm_docs[0] if perm_docs else None
    for f in perm_docs:
        text = read(f)
        # Op names are snake_case identifiers; word-boundary matching is safe against
        # prefix collisions (get_device does not match inside get_devices) and covers
        # both backticked and bare table-row spellings.
        covered |= {o for o in opnames
                    if re.search(rf"(?<![a-z0-9]){re.escape(o)}(?![a-z0-9])", text)}
    if not perm_docs and opnames:
        # fall back: any doc that mentions permissions next to several op names
        for f in candidates:
            text = read(f)
            hits = {o for o in opnames
                    if re.search(rf"(?<![a-z0-9]){re.escape(o)}(?![a-z0-9])", text)}
            if hits and re.search(r"(?i)permission", text):
                covered |= hits
                doc = f
                break
    n = len(opnames)
    frac = (len(covered & set(opnames)) / n) if n else 0.0
    score = 3 if n and frac == 1 else 2 if frac >= 0.7 else 1 if frac > 0 else 0
    gaps = []
    if n == 0:
        gaps.append("info.json declares no operations - nothing to grant permissions for")
    elif doc is None:
        gaps.append("no permissions doc: add docs/permissions.md with one row per operation "
                    "(the calls it makes and the least-privileged scope it needs)")
    else:
        missing = [o for o in opnames if o not in covered]
        if missing:
            gaps.append(f"{doc.name}: no permission row for: {', '.join(missing[:8])}"
                        + (f" (+{len(missing) - 8} more)" if len(missing) > 8 else ""))
        if score == 3:
            gaps.append(f"{doc.name}: covers all {n} operations; verify the rows still match the calls after edits")
    why = f"{doc.name if doc else 'no doc'}: {len(covered & set(opnames))}/{n} operations carry a permission row"
    return score, why, gaps, covered & set(opnames)


def _playbooks_file(repo: Path, spec: Path) -> Path | None:
    for p in (spec / "playbooks" / "playbooks.yaml", spec / "playbooks.yaml",
              repo / "playbooks" / "playbooks.yaml", repo / "playbooks.yaml"):
        if p.exists():
            return p
    return None


def parse_playbooks(path: Path) -> list[dict]:
    if yaml is None:
        return []
    try:
        doc = yaml.safe_load(read(path))
    except Exception as err:  # noqa: BLE001 - a broken yaml is an audit finding, not a crash
        return [{"name": path.name, "error": str(err), "steps": [], "connector_steps": [],
                 "ops": [], "mocked": []}]
    out = []
    for pb in (doc or {}).get("playbooks") or []:
        steps = pb.get("steps") or []
        conn_steps = [s for s in steps if isinstance(s, dict) and s.get("type") == "connector"]
        out.append({
            "name": pb.get("name") or "(unnamed)",
            "description": (pb.get("description") or "").strip(),
            "steps": steps,
            "connector_steps": conn_steps,
            "ops": [s.get("operation") for s in conn_steps if s.get("operation")],
            "mocked": [s for s in conn_steps if s.get("mock_result")],
        })
    return out


def part_usecases(repo: Path, spec: Path, ops: list[dict]) -> tuple[int, str, list[str], set[str]]:
    """Use-case playbooks that exercise the operations (the skill: every operation).

    Dropdown/choice helper operations are not required to appear in a playook: they
    fill parameters through dynamic dropdowns, not use cases. They are counted
    separately in the why line.
    """
    path = _playbooks_file(repo, spec)
    required = [o for o in ops if not _is_choice(o)]
    opnames = {o["operation"] for o in required}
    if path is None:
        return 0, "no playbooks.yaml", [("no playbooks/playbooks.yaml: add use-case playbooks that "
                                         "exercise every operation (model: connector-fortigate-cloud)")], set()
    pbs = parse_playbooks(path)
    if pbs and pbs[0].get("error"):
        return 0, f"playbooks.yaml does not parse ({pbs[0]['error'][:60]})", \
            [f"{path}: fix the YAML - it does not parse"], set()
    covered: set[str] = set()
    for pb in pbs:
        covered |= {o for o in pb["ops"] if o in opnames}
    n = len(opnames)
    n_choice = len(ops) - len(required)
    frac = (len(covered) / n) if n else 0.0
    score = 3 if n and frac >= 0.9 and len(pbs) >= 2 else 2 if frac >= 0.6 else 1 if frac > 0 or pbs else 0
    gaps = []
    missing = sorted(opnames - covered)
    if n and missing:
        gaps.append(f"{len(missing)}/{n} operations no playbook exercises: {', '.join(missing[:10])}"
                    + (f" (+{len(missing) - 10} more)" if len(missing) > 10 else ""))
    if len(pbs) < 2:
        gaps.append(f"only {len(pbs)} playbook(s); the bar wants use cases, not a single demo")
    why = f"{path.relative_to(repo)}: {len(pbs)} playbooks cover {len(covered)}/{n} operations" \
        + (f" (+{n_choice} dropdown helpers)" if n_choice else "")
    return score, why, gaps, covered


def _is_choice(o: dict) -> bool:
    name = o.get("operation") or ""
    title = (o.get("title") or "").lower()
    return name.endswith("_choices") or title.startswith("dropdown") or "dynamic dropdown" in title


def part_evidence(repo: Path, spec: Path, info: dict) -> tuple[int, str, list[str], dict]:
    """Proof pictures from BOTH consoles (FortiSOAR and the product's own UI), indexed."""
    name = (info.get("display_name") or repo.name).lower()
    vendor_tokens = [t for t in re.split(r"[-_\s]+", name) if t not in
                     ("fortinet", "connector", "v2", "v3", "the", "json", "rpc") and len(t) > 2]
    dirs: list[Path] = []
    seen_dirs: set[Path] = set()
    for base in (repo, spec):
        for pat in ("*/", "*/*/"):
            for d in base.glob(pat):
                if d.is_dir() and d.resolve() not in seen_dirs \
                        and d.name.lower() in IMG_DIRS and not (set(d.parts) & SKIP_DIRS):
                    seen_dirs.add(d.resolve())
                    dirs.append(d)
    imgs: list[Path] = []
    indexed = None
    for d in dirs:
        found = [f for f in d.rglob("*") if f.is_file() and f.suffix.lower() in IMG_EXTS]
        if found:
            imgs.extend(found)
            if indexed is None and (d / "README.md").exists():
                indexed = d / "README.md"
    names = " ".join(f.name.lower() for f in imgs)
    # Filename judgment: a FortiSOAR-side shot is named for the product, or is a playbook
    # run/summary/dashboard capture (the run and summary panels are the FortiSOAR UI).
    soar_side = bool(re.search(r"fortisoar|fsr|soar|run\.|summary|playbook|dashboard|alert|incident", names))
    vendor_side = any(t in names for t in vendor_tokens) if vendor_tokens else False
    n = len(imgs)
    score = 3 if n >= 4 and soar_side and vendor_side and indexed else \
        2 if n >= 2 and soar_side and vendor_side or (n >= 4 and indexed) else 1 if n else 0
    gaps = []
    if n == 0:
        gaps.append("no proof pictures: capture the setup and use cases from the FortiSOAR UI AND the "
                     "product's own console (docubot, publish to preview.lab), land them in docs/img with an index")
    else:
        if not soar_side:
            gaps.append("no picture is named for the FortiSOAR side - capture the connector's config and "
                        "playbook runs in the FortiSOAR UI")
        if not vendor_side:
            gaps.append(f"no picture is named for the vendor console side ({', '.join(vendor_tokens[:2]) or 'vendor UI'})")
        if indexed is None:
            gaps.append("pictures have no README index: add one saying what each shot proves")
    why = f"{n} images, soar-side={soar_side}, vendor-side={vendor_side}, index={'yes' if indexed else 'no'}" \
        + " (judged from file names only)"
    return score, why, gaps, {"count": n, "soar_side": soar_side, "vendor_side": vendor_side,
                              "indexed": indexed is not None, "dirs": sorted({str(f.parent) for f in imgs})[:3]}


def part_honest(repo: Path, spec: Path, info: dict) -> tuple[int, str, list[str], dict]:
    """Honest status: live-tested vs not, and no lab detail in anything that ships."""
    corpus = docs_corpus(repo, spec)
    marked = False
    replay_only = False
    for f in corpus:
        text = read(f)
        if re.search(r"(?i)live[- ](tested|verified|proof)", text):
            marked = True
        if re.search(r"(?i)not live[- ]tested|replayed (?:offline|from)", text):
            replay_only = True
    live_yaml = any((base / "live.yaml").exists() for base in (repo, spec))
    leaks: list[str] = []
    files = _tracked_files(repo)
    for f in files:
        try:
            text = read(f)
        except OSError:
            continue
        for rx, label in LEAK_PATTERNS:
            for m in rx.finditer(text):
                line = text[:m.start()].count("\n") + 1
                if PLACEHOLDER.search(m.group(0)):
                    continue
                leaks.append(f"{f.relative_to(repo)}:{line}: {label}")
                if len(leaks) > 12:
                    break
            if len(leaks) > 12:
                break
        if len(leaks) > 12:
            break
    score = 3 if marked and not leaks else 2 if marked else 1 if not leaks else 0
    gaps = []
    if not marked:
        gaps.append("no Live-tested / Not live-tested statement: say in the README which operations a live run "
                    "proved and which are replayed-only (live.yaml + make live is the runner)")
    if leaks:
        gaps.append("lab detail in tracked files (public-repo hygiene): " + "; ".join(leaks[:4])
                    + (f" (+{len(leaks) - 4} more)" if len(leaks) > 4 else ""))
    why = f"markers={'yes' if marked else 'no'}" + ("" if marked or not replay_only else " (replayed-only is labeled)") \
        + f", live.yaml={'yes' if live_yaml else 'no'}, hygiene findings={len(leaks)}"
    return score, why, gaps, {"marked": marked, "live_yaml": live_yaml, "leaks": leaks}


def _tracked_files(repo: Path) -> list[Path]:
    import subprocess
    try:
        out = subprocess.run(["git", "ls-files"], cwd=repo, capture_output=True, text=True,
                             timeout=20, check=True).stdout
        files = [repo / f for f in out.splitlines() if f]
    except (subprocess.SubprocessError, OSError):
        files = [f for f in repo.rglob("*") if f.is_file()
                 and not (set(f.parts) & SKIP_DIRS) and f.suffix not in (".png", ".jpg", ".jpeg", ".gif")]
    exts = {".md", ".txt", ".py", ".json", ".yaml", ".yml", ".toml", ".cfg", ".ini", ".sh", ".mts", ".ts", ""}
    return [f for f in files if f.exists() and f.stat().st_size < 2_000_000 and f.suffix in exts]


def find_mockpack_pack(repo: Path) -> Path | None:
    """The repo's saved-response pack: a dir with mappings/*.json carrying metadata.mockpack."""
    best, best_n = None, 0
    for f in list(repo.glob("tests/mockpack/mappings/*.json")) + list(repo.glob("mocks/*/mappings/*.json")):
        d = f.parent.parent
        n = len(list(d.glob("mappings/*.json")))
        if n > best_n:
            best, best_n = d, n
    if best is None:
        for d in repo.glob("*/*/"):
            m = d / "mappings"
            if m.is_dir():
                n = len(list(m.glob("*.json")))
                if n > best_n:
                    best, best_n = d, n
    return best


def part_mocks(repo: Path, ops: list[dict]) -> tuple[int, str, list[str], dict]:
    """Saved response mocks per operation (the golden-connector rule)."""
    pack = find_mockpack_pack(repo)
    opnames = [o["operation"] for o in ops]
    if pack is None:
        return 0, "no mockpack pack", [("no saved response mocks: record the real vendor API once per case "
                                        "(mockpack import-har) into tests/mockpack - every operation needs "
                                        "a success case and its error cases")], {}
    res = {o: {"success": False, "recorded_success": False, "errors": set()} for o in opnames}
    n_cases = 0
    for f in sorted((pack / "mappings").glob("*.json")):
        try:
            doc = json.loads(read(f))
        except ValueError:
            continue
        m = ((doc.get("metadata") or {}).get("mockpack") or {}) if isinstance(doc, dict) else {}
        op, kind = m.get("operation"), m.get("kind")
        if op not in res or not kind:
            continue
        n_cases += 1
        if kind == "success":
            res[op]["success"] = True
            if m.get("provenance") == "recorded":
                res[op]["recorded_success"] = True
        elif kind == "error":
            res[op]["errors"].add(m.get("case") or "error")
    n = len(opnames)
    full = sum(1 for o in opnames if res[o]["recorded_success"] and res[o]["errors"])
    succ = sum(1 for o in opnames if res[o]["success"])
    rec = sum(1 for o in opnames if res[o]["recorded_success"])
    score = 3 if n and full == n else 2 if n and succ == n else 1 if succ or full else 0
    gaps = []
    if n == 0:
        gaps.append("info.json declares no operations - nothing to mock")
    else:
        no_success = [o for o in opnames if not res[o]["success"]]
        if no_success:
            gaps.append(f"{len(no_success)}/{n} operations have no success mock: {', '.join(no_success[:8])}"
                        + (f" (+{len(no_success) - 8} more)" if len(no_success) > 8 else ""))
        synthetic = [o for o in opnames if res[o]["success"] and not res[o]["recorded_success"]]
        if synthetic:
            gaps.append(f"success mocks not recorded from the vendor API (synthetic): {', '.join(synthetic[:8])}")
        no_err = [o for o in opnames if res[o]["success"] and not res[o]["errors"]]
        if no_err:
            gaps.append(f"operations with no error-case mock: {len(no_err)} of {n}")
    why = f"{pack.name}: {n_cases} cases; success {succ}/{n} (recorded {rec}/{n}), " \
          f"recorded with error cases {full}/{n}"
    return score, why, gaps, {o: {"success": res[o]["success"], "recorded": res[o]["recorded_success"],
                                  "errors": sorted(res[o]["errors"])} for o in opnames}


def parse_rehearse(path: Path) -> dict | None:
    """A rehearse-results.jsonl from a mockpack rehearsal: per-playbook status lines."""
    rows = []
    for line in read(path).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    if not rows:
        return None
    # A run is clean when the harness recorded it so: nothing unmatched, the playbook's
    # own decision step approved, and every step finished. "finished with error" is NOT
    # automatically dirty - a designed error path (a step named for it, executed and
    # approved) rehearses clean; what is dirty is an unmatched request, a rejected
    # decision or a step that never finished. A rehearsal usually runs each playbook
    # several times (decision paths), so grade per PLAYBOOK: it rehearses clean when at
    # least one of its runs is clean; a playbook whose every run is dirty is named.
    pbs = [r for r in rows if isinstance(r, dict) and r.get("playbook")]
    by_pb: dict[str, list[dict]] = {}
    for r in pbs:
        by_pb.setdefault(r["playbook"], []).append(r)
    clean, dirty, dirty_runs = 0, [], 0
    for name, runs in by_pb.items():
        oks = []
        for r in runs:
            step_bad = [s.get("step") for s in (r.get("steps") or [])
                        if isinstance(s, dict) and s.get("status") not in ("finished", None)]
            ok = not r.get("unmatched") and r.get("decision") in ("approve", None) and not step_bad
            oks.append(ok)
            if not ok:
                dirty_runs += 1
        if any(oks):
            clean += 1
        else:
            r = runs[-1]
            why = []
            if r.get("unmatched"):
                why.append(f"{len(r['unmatched'])} unmatched")
            if r.get("decision") not in ("approve", None):
                why.append(f"decision {r.get('decision')}")
            if not any(oks) and dirty_runs:
                why.append(f"{len(runs)} runs, none clean")
            dirty.append(f"{name}: {r.get('status')} ({'; '.join(why)})")
    return {"playbooks": len(by_pb), "runs": len(pbs), "clean": clean, "dirty": dirty,
            "dirty_runs": dirty_runs, "measured": True, "source": str(path)}


# ---------------------------------------------------------------- the report

def audit(repo: Path, rehearse_path: Path | None = None) -> dict:
    repo = repo.resolve()
    spec, info = find_spec_dir(repo)
    ops = real_ops(info)
    setup_s, setup_why, setup_gaps, _setup_cov = part_setup(repo, spec, info)
    perm_s, perm_why, perm_gaps, perm_cov = part_permissions(repo, spec, ops)
    uc_s, uc_why, uc_gaps, uc_cov = part_usecases(repo, spec, ops)
    ev_s, ev_why, ev_gaps, _ev_detail = part_evidence(repo, spec, info)
    ho_s, ho_why, ho_gaps, _ho_detail = part_honest(repo, spec, info)
    mo_s, mo_why, mo_gaps, mo_detail = part_mocks(repo, ops)
    rehearse = parse_rehearse(rehearse_path) if rehearse_path else None

    parts = [
        ("setup", setup_s, setup_why), ("permissions", perm_s, perm_why),
        ("use-cases", uc_s, uc_why), ("evidence", ev_s, ev_why),
        ("honest-status", ho_s, ho_why), ("mocks", mo_s, mo_why),
    ]
    scores = [s for _, s, _ in parts]
    if rehearse:
        r_ok = not rehearse["dirty"] and rehearse["playbooks"] > 0
        parts.append(("rehearse", 3 if r_ok else 1,
                      f"{rehearse['clean']}/{rehearse['playbooks']} playbooks finished clean "
                      f"({rehearse['runs']} runs)"
                      + ("" if r_ok else f"; no clean run: {'; '.join(rehearse['dirty'][:3])}")))
    else:
        parts.append(("rehearse", None, "not measured - rehearse the playbooks against mockpack and pass the jsonl"))
    avg = sum(scores) / len(scores)
    mins = min(scores)
    if mins == 3 and rehearse and not rehearse["dirty"]:
        tier = "Gold"
    elif mins == 3:
        tier = "Silver (Gold needs a measured, clean rehearse)"
    elif mins >= 2:
        tier = "Silver"
    elif mins >= 1:
        tier = "Bronze"
    else:
        tier = "Not ready"
    matrix_rows = []
    for o in ops:
        name = o["operation"]
        matrix_rows.append({
            "operation": name,
            "permissions": name in perm_cov,
            "use-case": name in uc_cov,
            "mocks": (mo_detail or {}).get(name, {}).get("success", False),
        })
    pb_file = _playbooks_file(repo, spec)
    # rows with "error" (yaml that does not parse) are excluded here; part_usecases reports the
    # parse failure as a gap in its own pass, so the stats below only count readable playbooks.
    pbs = [p for p in (parse_playbooks(pb_file) if pb_file else []) if not p.get("error")]
    conn_steps = sum(len(p.get("connector_steps", [])) for p in pbs)
    mocked_steps = sum(len(p.get("mocked", [])) for p in pbs)
    return {
        "repo": repo.name, "display_name": info.get("display_name") or repo.name,
        "connector": info.get("connector") or info.get("name") or repo.name,
        "operations": len(ops), "tier": tier, "average": round(avg, 2),
        "scorecard": [{"part": p, "score": s, "why": w} for p, s, w in parts],
        "matrix": matrix_rows,
        "playbooks": {
            "file": str(pb_file.relative_to(repo)) if pb_file else None,
            "count": len(pbs),
            "connector_steps": conn_steps,
            "mocked_steps": mocked_steps,
            "ops_covered": len(uc_cov),
            "per_playbook": [{"name": p["name"], "steps": len(p["steps"]),
                              "connector_steps": len(p["connector_steps"]),
                              "mocked": len(p["mocked"]),
                              "described": len(p["description"]) > 40} for p in pbs],
        },
        "gaps": setup_gaps + perm_gaps + uc_gaps + ev_gaps + ho_gaps + mo_gaps,
        "rehearse": rehearse,
    }


def render(rep: dict) -> str:
    lines = []
    r = rep["scorecard"]
    width = max(len(p["part"]) for p in r) + 2
    lines.append(f"{rep['display_name']} ({rep['connector']}) - {rep['operations']} operations - "
                 f"tier {rep['tier']} (average {rep['average']})")
    lines.append("")
    lines.append(f"  {'part'.ljust(width)}score  why")
    for p in r:
        mark = "-" if p["score"] is None else str(p["score"])
        lines.append(f"  {p['part'].ljust(width)}{mark:<5}  {p['why']}")
    lines.append("")
    lines.append(f"  {'operation':<24}{'permissions':>11}{'use-case':>10}{'mocks':>8}")
    for m in rep["matrix"]:
        cells = "".join(("x" if m[c] else ".").rjust(w)
                        for c, w in (("permissions", 11), ("use-case", 10), ("mocks", 8)))
        lines.append(f"  {m['operation'][:24]:<24}{cells}")
    if rep["gaps"]:
        lines.append("")
        lines.append("  gaps (each with the fix):")
        for g in rep["gaps"]:
            lines.append(f"  - {g}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="connector-audit", description=__doc__.splitlines()[0])
    ap.add_argument("repo", help="connector repo (contains info.json, directly or one level down)")
    ap.add_argument("--rehearse-results", help="rehearse-results.jsonl from a mockpack rehearsal")
    ap.add_argument("--json", action="store_true", help="machine-readable report")
    args = ap.parse_args(argv)
    rep = audit(Path(args.repo), Path(args.rehearse_results) if args.rehearse_results else None)
    if args.json:
        print(json.dumps(rep, indent=2, default=str))
    else:
        print(render(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
