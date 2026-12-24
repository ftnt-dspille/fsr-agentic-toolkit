"""Playbook step logs: why a failed run shows no step error, and the setting that keeps it.

A step's input, output and error text are stored only when the run logs at DEBUG. The box
decides that in System Settings > Playbooks (``workflow_log_config``): ``debug`` for every
run, ``failed_workflow`` for failed runs only, and ``allow_pb_to_override`` for whether a
playbook's own ``debug: true`` counts. With all three off, a failed run shows the failed step
and an empty result. The check only runs when a run has failed with no step text, so a healthy
run costs nothing extra.
"""

from __future__ import annotations

from typing import Any

from .result import WorkflowRun
from .run_view import status_kind, step_error

#: The cheapest fix: DEBUG logging for failed runs only (no per-playbook change, no cost on passing runs).
FIX_CALL = "set_playbook_log_config(failed_runs=True)"
OVERRIDE_CALL = "set_playbook_log_config(allow_playbook_override=True)"

_CODES = ("logs_on_still_empty", "playbook_debug_ignored", "failed_run_logs_info")


def run_has_no_step_text(steps: list[Any]) -> bool:
    """True when no failed step carries error text or output, so the run's logs are empty."""
    failed = [s for s in steps if isinstance(s, dict) and status_kind(s.get("status")) == "failed"]
    return not any(step_error(s) or s.get("result") not in (None, {}, []) for s in failed)


def settings_text(cfg: Any) -> str:
    """The three log settings, as the box stores them, for evidence and claims."""
    debug = str(bool(cfg.debug)).lower()
    failed = str(bool(cfg.failed_workflow)).lower()
    allow = str(bool(cfg.allow_pb_to_override)).lower()
    return f"workflow_log_config debug={debug} failed_workflow={failed} allow_pb_to_override={allow}"


def classify(cfg: Any, playbook_debug: bool | None) -> tuple[str, str]:
    """``(code, claim)`` for a failed run with no step text, given the box's log settings.

    ``playbook_debug`` is the playbook's own ``debug: true`` flag, or ``None`` when it was not read.
    """
    text = settings_text(cfg)
    if cfg.debug or cfg.failed_workflow:
        return (
            "logs_on_still_empty",
            (
                f"the box keeps DEBUG logs for this failed run ({text}), yet no step names an error: the "
                "settings do not explain it. A run that started before the setting changed keeps no logs; "
                "otherwise the cause is inside the connector or the platform"
            ),
        )
    if playbook_debug and not cfg.allow_pb_to_override:
        return (
            "playbook_debug_ignored",
            (
                "the playbook sets debug: true, but the box ignores it because allow_pb_to_override is off, "
                f"so this failed run was logged at INFO and kept no step error ({text})"
            ),
        )
    return (
        "failed_run_logs_info",
        f"step logs are empty because the box logs playbooks at INFO and failed-run DEBUG is off ({text})",
    )


def read_settings(client: Any) -> tuple[Any | None, str | None]:
    """``(settings, None)``, or ``(None, reason)`` when the box's log settings cannot be read."""
    try:
        return client.system_settings.get_playbook_log_config(), None
    except Exception as exc:  # noqa: BLE001 -- a diagnosis must not fail on a read it cannot make
        return None, f"{type(exc).__name__}: {exc}"[:200]


def playbook_debug(client: Any, playbook: str | None, yaml_text: str | None = None) -> bool | None:
    """The playbook's own ``debug`` flag: from the YAML when given, else from its definition; ``None`` if unknown."""
    if yaml_text:
        try:
            import yaml

            doc = yaml.safe_load(yaml_text) or {}
            return any(bool((pb or {}).get("debug")) for pb in (doc.get("playbooks") or []))
        except Exception:  # noqa: BLE001 -- an unparseable YAML just leaves the flag unknown
            return None
    if not playbook:
        return None
    try:
        definition = client.playbooks.get_definition(str(playbook), relationships=False)
    except Exception:  # noqa: BLE001
        return None
    value = definition.get("debug") if hasattr(definition, "get") else None
    return bool(value) if value is not None else None


def hidden_logs_report(client: Any, playbook: str | None, yaml_text: str | None = None) -> dict[str, Any]:
    """The box-side cause for a failed run with no step text, as a plain dict (get_playbook_run and the waits)."""
    cfg, err = read_settings(client)
    if cfg is None:
        return {"code": "unreadable", "cause": f"the playbook log settings could not be read ({err})", "fix": None}
    code, claim = classify(cfg, playbook_debug(client, playbook, yaml_text))
    return {
        "code": code,
        "cause": claim,
        "settings": {
            "debug": bool(cfg.debug),
            "failed_workflow": bool(cfg.failed_workflow),
            "allow_pb_to_override": bool(cfg.allow_pb_to_override),
        },
        "fix": FIX_CALL if code != "logs_on_still_empty" else None,
    }


def diagnose_into(run: WorkflowRun, client: Any, *, playbook: str | None, yaml_text: str | None, run_ev: str) -> bool:
    """Add the log-settings finding (with evidence) to a debug_playbook_run result. True when it named a cause."""
    cfg, err = read_settings(client)
    if cfg is None:
        run.unknown(
            f"the playbook log settings could not be read ({err}), so whether they hide the step error is unknown"
        )
        return False
    code, claim = classify(cfg, playbook_debug(client, playbook, yaml_text))
    ev = run.evidence("op", "workflow_log_config", settings_text(cfg))
    run.finding(claim, [ev, run_ev], "high")
    if code == "logs_on_still_empty":
        run.unknown(
            "the step error is absent although the box logs failed runs at DEBUG: rerun the playbook "
            "(a run started before the setting changed keeps no logs) and debug the new run"
        )
        run.next("run_playbook(...)", "rerun the failed playbook, then debug the new run by its pk", 1)
        return True
    run.next(
        FIX_CALL,
        "keeps the step errors of failed runs (DEBUG for failed runs only; no per-playbook change "
        "and no cost on passing runs). Then rerun the playbook: a run started before the change keeps no logs",
        2,
    )
    if code == "playbook_debug_ignored":
        run.next(
            OVERRIDE_CALL,
            "lets the playbook's own debug: true count (a full DEBUG run); not needed for the failed-run errors above",
            2,
        )
    return True


def set_log_config(
    client: Any,
    *,
    failed_runs: bool | None = None,
    debug: bool | None = None,
    allow_playbook_override: bool | None = None,
) -> Any:
    """Set the playbook log settings named (failed_runs=true when nothing is named), read them back, and report.

    Only the settings named are written. ``debug`` (DEBUG for every run) is never set unless it is named.
    """
    run = WorkflowRun("set_playbook_log_config")
    wanted = {"failed_workflow": failed_runs, "debug": debug, "allow_pb_to_override": allow_playbook_override}
    if all(v is None for v in wanted.values()):
        wanted["failed_workflow"] = True
    named = {k: v for k, v in wanted.items() if v is not None}
    before = client.system_settings.get_playbook_log_config()
    before_ev = run.evidence("op", "workflow_log_config before", settings_text(before))
    client.system_settings.set_playbook_log_config(
        debug=named.get("debug"),
        failed_runs=named.get("failed_workflow"),
        allow_playbook_override=named.get("allow_pb_to_override"),
    )
    after = client.system_settings.get_playbook_log_config()
    after_ev = run.evidence("op", "workflow_log_config after (read back)", settings_text(after))
    stuck = [k for k, v in named.items() if bool(getattr(after, k)) != bool(v)]
    if stuck:
        run.unknown("did not stick on read-back: " + ", ".join(f"{k} wanted {named[k]}" for k in stuck))
        return run.result("partial")
    changed = [k for k, v in named.items() if bool(getattr(before, k)) != bool(v)]
    if changed:
        run.finding("the box now logs as set (read back): " + settings_text(after), [after_ev], "high")
    else:
        run.finding("the box already held these settings: " + settings_text(after), [before_ev, after_ev], "high")
    run.data["before"] = {
        "debug": bool(before.debug),
        "failed_workflow": bool(before.failed_workflow),
        "allow_pb_to_override": bool(before.allow_pb_to_override),
    }
    run.data["after"] = {
        "debug": bool(after.debug),
        "failed_workflow": bool(after.failed_workflow),
        "allow_pb_to_override": bool(after.allow_pb_to_override),
    }
    run.next(
        "run_playbook(...) then debug_playbook_run(...) on the run",
        "a run that starts from now on keeps its step errors; the failed run before this change keeps none",
        1,
    )
    return run.result("answered")


def forced_debug_note(run: WorkflowRun, client: Any) -> None:
    """Say, on a run this tool started with force_debug=true, that its step logs do not show the box's setting.

    The run keeps its step logs at DEBUG whatever the box logs, so a clean run (or a failed run with step text)
    proves nothing about whether the box keeps logs of failed runs. The box's own settings are read and named
    beside it, and ``run.data["logging"]`` carries them for the caller.
    """
    cfg, err = read_settings(client)
    if cfg is None:
        box = f"the box's playbook log settings could not be read ({err})"
        run.data["logging"] = {"forced_debug": True, "box": None, "unreadable": err}
    else:
        box = settings_text(cfg)
        run.data["logging"] = {"forced_debug": True, "box": {
            "debug": bool(cfg.debug), "failed_workflow": bool(cfg.failed_workflow),
            "allow_pb_to_override": bool(cfg.allow_pb_to_override)}}
    ev = run.evidence("op", "workflow_log_config", box)
    run.finding(
        "this run was forced to DEBUG (force_debug=true on its trigger), so its step logs are kept whatever the "
        f"box logs and say nothing about the box's own log setting; {box}",
        [ev], "high")


# -- runs whose step outputs are empty --------------------------------------------------------------------------
#: The setting that keeps a FINISHED run's step outputs (failed_workflow keeps only failed runs).
DEBUG_CALL = "set_playbook_log_config(debug=True)"
OVERRIDE_FIX_CALL = "set_playbook_log_config(allow_playbook_override=True)"


def outputs_gap(cfg: Any | None, kind: str | None, playbook_debug: bool | None) -> tuple[str, str, str | None]:
    """``(code, claim, fix)`` for a run whose step results are empty, from the box's log settings.

    Only a setting that is OFF is named: "logging is on, this step produced nothing" is not a logging problem
    and gets no fix. ``cfg`` None means the settings could not be read, so logging may be off.
    """
    if cfg is None:
        return ("unreadable", ("the step outputs are empty and the box's log settings could not be read, so "
                "logging may be off"), DEBUG_CALL if kind != "failed" else FIX_CALL)
    text = settings_text(cfg)
    if cfg.debug:
        return ("logs_on", (f"DEBUG logging is on for every run ({text}): an empty step output here is what the "
                "step produced, or the run started before the setting changed"), None)
    if kind == "failed" and cfg.failed_workflow:
        return ("logs_on", (f"DEBUG logging is on for failed runs ({text}): an empty step output here is what "
                "the step produced"), None)
    if playbook_debug and not cfg.allow_pb_to_override:
        return ("playbook_override_off", ("the playbook sets debug: true, but the box ignores it because "
                f"allow_pb_to_override is off, so its step outputs were not kept ({text})"), OVERRIDE_FIX_CALL)
    if kind == "failed":
        return ("failed_run_logs_off", ("the failed run kept no step outputs: failed-run DEBUG is off "
                f"({text})"), FIX_CALL)
    return ("debug_off", ("the run kept no step outputs: DEBUG logging is off for every run, and failed-run "
            f"logging does not keep a finished run ({text})"), DEBUG_CALL)


def outputs_report(client: Any, *, kind: str | None, playbook: str | None, yaml_text: str | None = None) -> dict[str, Any]:
    """``outputs_gap`` as a plain dict (for get_playbook_run and debug_playbook_run). Always says to rerun."""
    cfg, err = read_settings(client)
    code, claim, fix = outputs_gap(cfg, kind, playbook_debug(client, playbook, yaml_text) if cfg else None)
    report: dict[str, Any] = {"code": code, "cause": claim, "fix": fix,
                              "then": "rerun the playbook: a run keeps step outputs only if it starts after the setting changes"
                              if fix else None}
    if cfg is not None:
        report["settings"] = {"debug": bool(cfg.debug), "failed_workflow": bool(cfg.failed_workflow),
                              "allow_pb_to_override": bool(cfg.allow_pb_to_override)}
    elif err:
        report["unreadable"] = err
    return report
