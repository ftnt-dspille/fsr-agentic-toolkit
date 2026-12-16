# `set_playbook_log_config`

## In one minute

FortiSOAR stores a playbook step's inputs, outputs and error text only when the run is logged at DEBUG. With the box's default settings a failed run shows which step failed and an empty result, so there is nothing to diagnose. `set_playbook_log_config` changes the box's playbook log setting so failed runs keep their step errors.

With nothing named it turns on DEBUG for failed runs only: the cheapest setting, with no change to any playbook and no cost on runs that pass. It reads the setting before and after, so the answer shows exactly what changed.

**This tool writes a box-wide setting.** Ask the user before calling it.

```
set_playbook_log_config()
set_playbook_log_config(failed_runs=true, allow_playbook_override=true)
```

## In detail

### Arguments

The three settings live under System Settings > Playbooks. Only the ones you name are written.

| Argument | Box setting | What it does |
|---|---|---|
| `failed_runs` | `failed_workflow` | DEBUG logging for runs that fail. The default when you name nothing. |
| `debug` | `debug` | DEBUG logging for **every** run. Costs storage on every run, so it is never set unless you name it. |
| `allow_playbook_override` | `allow_pb_to_override` | Honour a playbook's own `debug: true`. Not needed for failed-run errors. |

### What it does

1. Reads the three settings (the "before" evidence).
2. Writes only the settings named. If you named none, it writes `failed_runs=true`.
3. Reads the settings again and compares. A setting that did not take is listed under `unknowns` and the answer is `partial`.
4. Reports whether anything changed, or that the box already held those settings.

A run that started before the change keeps no logs. The answer says to rerun the playbook, then debug the new run.

### How the other tools use it

`debug_playbook_run`, `get_playbook_run` and the playbook wait calls read these settings (without changing them) when a failed run has no step error. They then say which setting explains it: DEBUG for failed runs is off, the playbook's `debug: true` is ignored because overrides are off, or the box logs at DEBUG yet the step is still empty (a run that began before the setting changed). `survey_box` also reports the current settings under `data.box.playbook_logs`.

### What comes back

```json
{
  "id": "set_playbook_log_config-5d9c42765929",
  "status": "answered",
  "findings": [
    {"claim": "the box now logs as set (read back): workflow_log_config debug=false failed_workflow=true allow_pb_to_override=true",
     "evidence": ["e2"], "confidence": "high"}
  ],
  "evidence": {"e1": "op workflow_log_config before", "e2": "op workflow_log_config after (read back)"},
  "next": [
    {"action": "run_playbook(...) then debug_playbook_run(...) on the run",
     "why": "a run that starts from now on keeps its step errors; the failed run before this change keeps none",
     "tier": 1}
  ],
  "data": {
    "before": {"debug": false, "failed_workflow": false, "allow_pb_to_override": true},
    "after":  {"debug": false, "failed_workflow": true,  "allow_pb_to_override": true}
  }
}
```

(Sample produced by the tool's own code against a stand-in settings object, so the box's real setting was not touched.)

When the box already held the settings, the finding reads `the box already held these settings: ...` and cites both reads.

### Reading the answer

- **`data.before` / `data.after`** are the three settings as stored. Compare them for what changed.
- **`status: answered`**: the settings are as requested, read back.
- **`status: partial`**: one did not stick; `unknowns` names it and the value that was wanted.

### What it does not do

It does not turn DEBUG on for every run unless you name `debug=true`. It does not change any playbook. It does not recover logs from a run that has already finished.

### When to use it

When `debug_playbook_run` says a failed run has no step error because the box is not keeping logs, or when `survey_box` shows `failed_workflow=false` on a box you are about to debug.

See also: [`debug_playbook_run`](debug_playbook_run.md), [`survey_box`](survey_box.md), and the [debug-and-repair skill](../reference/skills/debug-and-repair.md).
