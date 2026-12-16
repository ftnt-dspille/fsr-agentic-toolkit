"""The one result shape every workflow returns, and how a workflow builds it.

A workflow (debug_run, verify_effect, orient, ...) gathers evidence from the
box, states findings that cite that evidence, says what it could not determine,
and suggests the next call. The CLI and the MCP tool render the same object.

Evidence ids are checked by the same rule verdicts use
(``_citation_validator.check_evidence_ids``): a finding citing an id the
workflow never produced, or one from a failed lookup, is refused.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal, Protocol

from fsr_playbooks.mcp_server._citation_validator import (
    TurnEvidence,
    check_evidence_ids,
)
from pydantic import BaseModel, Field

EvidenceKind = Literal["record", "run", "step", "query", "op", "audit", "module",
                       "playbook", "schema", "permission"]
Status = Literal["answered", "partial", "blocked"]
Confidence = Literal["high", "medium", "low"]


class Evidence(BaseModel):
    """One piece of proof the workflow gathered: ``kind`` types it (record, run,
    step, ...), ``ref`` is where a reader can open it, ``excerpt`` quotes it."""

    kind: EvidenceKind
    ref: str  # an IRI, run pk, step name or query: something a reader can open
    excerpt: str = ""


class Finding(BaseModel):
    """One stated conclusion, backed by the evidence ids in ``evidence``; the ids
    must all be evidence this run produced."""

    claim: str
    evidence: list[str] = Field(default_factory=list)
    confidence: Confidence = "medium"


class NextStep(BaseModel):
    """The suggested next tool call (``action``) and why it is next; ``tier``
    grades the action: 1 a read, 2 a write, 3 a destructive write."""

    action: str  # a tool call, e.g. "repair_playbook(follow_up=<id>)"
    why: str
    tier: int = 1


class WorkflowResult(BaseModel):
    """The one result shape every workflow returns: findings citing evidence, the
    unknowns it could not settle, suggested next steps and a ``status``
    (answered / partial / blocked). ``data`` holds workflow-specific payload;
    ``follow_up_of`` links a follow-up to the result it continues."""

    workflow: str
    id: str
    status: Status
    findings: list[Finding] = Field(default_factory=list)
    evidence: dict[str, Evidence] = Field(default_factory=dict)
    unknowns: list[str] = Field(default_factory=list)
    next: list[NextStep] = Field(default_factory=list)
    follow_up_of: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)  # workflow-specific payload

    def to_tool(self, *, detail: bool = False) -> dict[str, Any]:
        """The MCP / LLM tool envelope.

        Lean by default, nothing said twice. A finding keeps the ids of its evidence (an answer cites them), and
        ``evidence`` shrinks to ``{id: "kind ref"}``: where to open it. The excerpt restated the claim, so it is
        left out. ``workflow`` (the tool just called) and ``ok`` (``status`` says it) are dropped, and so is any
        empty list. ``detail=True`` is the full record with the excerpts.
        """
        full = {"ok": self.status != "blocked", **self.model_dump(exclude_none=True)}
        if detail:
            return full
        full["evidence"] = {i: f"{e['kind']} {e['ref']}" for i, e in (full.get("evidence") or {}).items()}
        for k in ("ok", "workflow"):
            full.pop(k, None)
        return {k: v for k, v in full.items() if k == "findings" or v not in ([], {}, None)}


class InvalidCitation(ValueError):
    """A finding cited evidence the workflow never produced."""

    def __init__(self, err: dict[str, Any]):
        super().__init__(err.get("message") or str(err))
        self.err = err


class WorkflowRun:
    """Builds one WorkflowResult. Evidence lives in a TurnEvidence registry so
    findings are validated by the verdict rule."""

    def __init__(self, workflow: str, *, follow_up: WorkflowResult | None = None):
        self.workflow = workflow
        self.id = f"{workflow}-{uuid.uuid4().hex[:12]}"
        self._registry = TurnEvidence()
        self._evidence: dict[str, Evidence] = {}
        self._findings: list[Finding] = []
        self._unknowns: list[str] = []
        self._next: list[NextStep] = []
        self.data: dict[str, Any] = {}
        self.follow_up_of = follow_up.id if follow_up else None
        if follow_up is not None:
            # A follow-up reloads the earlier evidence instead of redoing it.
            for eid, ev in follow_up.evidence.items():
                self._add(eid, ev, ok=True)

    def _add(self, eid: str, ev: Evidence, *, ok: bool) -> str:
        self._registry.register(eid, f"{self.workflow}:{ev.kind}", ok)
        if ok:
            self._evidence[eid] = ev
        return eid

    def evidence(self, kind: EvidenceKind, ref: str, excerpt: str = "",
                 *, ok: bool = True) -> str:
        """Record one piece of evidence; returns its id. ``ok=False`` records a
        lookup that failed, which no finding may cite."""
        eid = f"e{len(self._registry.valid_ids()) + 1}"
        return self._add(eid, Evidence(kind=kind, ref=str(ref),
                                       excerpt=str(excerpt)[:600]), ok=ok)

    def finding(self, claim: str, evidence: list[str],
                confidence: Confidence = "medium") -> None:
        if not evidence:
            raise InvalidCitation({"code": "uncited_finding",
                                   "message": f"finding cites no evidence: {claim!r}"})
        err = check_evidence_ids(self._registry, list(evidence))
        if err is not None:
            raise InvalidCitation(err)
        self._findings.append(Finding(claim=claim, evidence=list(evidence),
                                      confidence=confidence))

    def unknown(self, what: str) -> None:
        self._unknowns.append(what)

    def next(self, action: str, why: str, tier: int = 1) -> None:
        self._next.append(NextStep(action=action, why=why, tier=tier))

    def result(self, status: Status | None = None) -> WorkflowResult:
        if status is None:
            status = ("answered" if self._findings and not self._unknowns
                      else "partial" if self._findings else "blocked")
        out = WorkflowResult(
            workflow=self.workflow, id=self.id, status=status,
            findings=self._findings, evidence=self._evidence,
            unknowns=self._unknowns, next=self._next,
            follow_up_of=self.follow_up_of, data=self.data)
        result_store().put(out)
        return out


# ---------------------------------------------------------------------------
# Follow-up store: result id -> WorkflowResult
# ---------------------------------------------------------------------------

class ResultStore(Protocol):
    """Keeps finished results by id so a later call can reload one to follow up
    (``load_follow_up``)."""

    def put(self, result: WorkflowResult) -> None: ...
    def get(self, result_id: str) -> WorkflowResult | None: ...


class MemoryResultStore:
    """Default store: this process only (MCP server, one CLI session)."""

    def __init__(self) -> None:
        self._rows: dict[str, WorkflowResult] = {}
        self._lock = threading.Lock()

    def put(self, result: WorkflowResult) -> None:
        with self._lock:
            self._rows[result.id] = result

    def get(self, result_id: str) -> WorkflowResult | None:
        return self._rows.get(result_id)


class SqliteResultStore:
    """Durable store, for hosts whose turns span processes (the connector)."""

    def __init__(self, path: str | Path):
        self._path = str(path)
        with sqlite3.connect(self._path) as c:
            c.execute("CREATE TABLE IF NOT EXISTS workflow_results "
                      "(id TEXT PRIMARY KEY, body TEXT NOT NULL)")

    def put(self, result: WorkflowResult) -> None:
        with sqlite3.connect(self._path) as c:
            c.execute("INSERT OR REPLACE INTO workflow_results VALUES (?, ?)",
                      (result.id, result.model_dump_json()))

    def get(self, result_id: str) -> WorkflowResult | None:
        with sqlite3.connect(self._path) as c:
            row = c.execute("SELECT body FROM workflow_results WHERE id = ?",
                            (result_id,)).fetchone()
        return WorkflowResult.model_validate_json(row[0]) if row else None


class FileResultStore:
    """Durable across CLI calls: one JSON file per result, pruned to the newest ``keep``.

    ``fsr-agentic-toolkit call debug_playbook_run ...`` and a later
    ``call repair_playbook '{"follow_up": "<id>"}'`` are separate processes, so the
    in-memory store lost the debug result between them. A directory of small files
    is enough: a result is looked up by its id, never scanned.
    """

    _ID = re.compile(r"[A-Za-z0-9_.-]{1,160}")

    def __init__(self, directory: str | Path, *, keep: int = 300):
        self._dir = Path(directory)
        self._keep = keep
        self._dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._last_stamp = 0  # ns of this process's last write, see put()

    def _path(self, result_id: str) -> Path | None:
        # The id arrives from a caller: refuse anything that could leave the directory.
        if not isinstance(result_id, str) or not self._ID.fullmatch(result_id):
            return None
        return self._dir / f"{result_id}.json"

    def put(self, result: WorkflowResult) -> None:
        path = self._path(result.id)
        if path is None:
            return
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        with self._lock, self._dir_lock():
            # Stamp the write strictly after the newest result already in the directory, whoever wrote it:
            # another CLI process, or this one before the wall clock stepped back (NTP). A per-process
            # counter alone let two processes interleave and prune delete the newest result. The directory
            # lock makes read-newest-then-write atomic across processes.
            files = self._files()
            newest = max((st for _, st in files), default=0)
            stamp = max(time.time_ns(), newest + 1, self._last_stamp + 1)
            self._last_stamp = stamp
            tmp.write_text(result.model_dump_json(), encoding="utf-8")
            os.utime(tmp, ns=(stamp, stamp))
            tmp.replace(path)  # atomic: a reader never sees a half-written result
            self._prune([(p, st) for p, st in files if p != path] + [(path, stamp)])

    @contextlib.contextmanager
    def _dir_lock(self):
        """An exclusive lock on the directory across processes (POSIX); a no-op where fcntl is missing."""
        try:
            import fcntl
        except ImportError:  # Windows: single-writer, as before
            yield
            return
        with open(self._dir / ".lock", "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _files(self) -> list[tuple[Path, int]]:
        out = []
        for p in self._dir.glob("*.json"):
            try:
                out.append((p, p.stat().st_mtime_ns))
            except OSError:  # removed meanwhile
                pass
        return out

    def get(self, result_id: str) -> WorkflowResult | None:
        path = self._path(result_id)
        if path is None or not path.is_file():
            return None
        try:
            return WorkflowResult.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _prune(self, files: list[tuple[Path, int]] | None = None) -> None:
        # Newest write first. The file name breaks any remaining tie, so the order
        # never depends on directory listing order.
        files = sorted(files if files is not None else self._files(), key=lambda f: (f[1], f[0].name), reverse=True)
        for old, _ in files[self._keep:]:
            try:
                old.unlink()
            except OSError:
                pass


def default_result_dir() -> Path:
    """``$FSR_AGENTIC_RESULT_DIR`` or ``~/.cache/fsr-agentic-toolkit/results``."""
    env = os.environ.get("FSR_AGENTIC_RESULT_DIR", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".cache" / "fsr-agentic-toolkit" / "results"


def _default_store() -> ResultStore:
    try:
        return FileResultStore(default_result_dir())
    except OSError:  # read-only home: degrade to this process only, never fail the workflow
        return MemoryResultStore()


_STORE: ResultStore | None = None


def set_result_store(store: ResultStore) -> None:
    """Swap the process-wide store behind ``result_store()``; tests and embedding
    hosts install a ``MemoryResultStore`` this way."""
    global _STORE
    _STORE = store


def result_store() -> ResultStore:
    """The store workflows put results into; on first call it builds the default
    (a ``FileResultStore``, or in-memory when the result dir is not writable)."""
    global _STORE
    if _STORE is None:
        _STORE = _default_store()
    return _STORE


def load_follow_up(result_id: str | None, *, workflow: str | None = None
                   ) -> tuple[WorkflowResult | None, dict[str, Any] | None]:
    """``(result, None)`` for a known id, ``(None, None)`` for no id, else
    ``(None, refusal)``. ``workflow`` restricts which result kind is accepted."""
    if not result_id:
        return None, None
    found = result_store().get(result_id)
    if found is None:
        return None, {"ok": False, "code": "unknown_follow_up",
                      "message": f"no workflow result {result_id!r} in this session"}
    if workflow and found.workflow != workflow:
        return None, {"ok": False, "code": "wrong_follow_up",
                      "message": f"{result_id!r} is a {found.workflow} result; "
                                 f"this needs a {workflow} result"}
    return found, None


# ---------------------------------------------------------------------------
# Rendering (CLI text; MCP returns to_tool())
# ---------------------------------------------------------------------------

def render_text(result: WorkflowResult) -> str:
    """Human-readable rendering for the CLI: a status line, then the findings,
    evidence, unknowns and next steps, each section only when present."""
    lines = [f"{result.workflow} [{result.status}]  id={result.id}"]
    if result.follow_up_of:
        lines.append(f"follows {result.follow_up_of}")
    if result.findings:
        lines.append("")
        lines.append("Findings:")
        for f in result.findings:
            lines.append(f"  - ({f.confidence}) {f.claim}  [{', '.join(f.evidence)}]")
    if result.evidence:
        lines.append("")
        lines.append("Evidence:")
        for eid, ev in result.evidence.items():
            ex = f": {ev.excerpt}" if ev.excerpt else ""
            lines.append(f"  {eid} {ev.kind} {ev.ref}{ex}")
    if result.unknowns:
        lines.append("")
        lines.append("Unknown:")
        lines.extend(f"  - {u}" for u in result.unknowns)
    if result.next:
        lines.append("")
        lines.append("Next:")
        lines.extend(f"  - {n.action} (tier {n.tier}): {n.why}" for n in result.next)
    return "\n".join(lines)


def render_json(result: WorkflowResult) -> str:
    """JSON rendering for the CLI: the MCP tool envelope (``to_tool()``), indented."""
    return json.dumps(result.to_tool(), indent=2, default=str)
