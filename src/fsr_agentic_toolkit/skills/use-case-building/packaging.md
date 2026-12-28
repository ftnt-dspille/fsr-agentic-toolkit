# Packaging a use case for someone else to run

A use case that someone else will demo, hand over or rebuild is a package, not one playbook.
It is done only when another person can reset it, check it and walk it from the guide alone.

## What the package holds

1. **One playbook collection per use case.** The working playbooks, plus three helpers:
   - `00 Setup`: brings a fresh box to the ready state. Safe to run twice.
   - `10 Reset`: removes only what the use case created (named objects, test records, device objects)
     and seeds fresh scenario records. Its last step writes the new scenario ids (change numbers, record
     ids) to its output, so the guide never hard-codes them.
   - `20 Verify`: read-only. Healthchecks every connector, checks the seeded state, and writes one status
     (`READY` or the list of problems) to a global variable or its last step.
   Keep every box-specific input (configuration names, ADOM, package, device) in one settings subroutine
   that the three helpers and the working playbooks all read.
2. **An integrations list.** For each connector: name, version, the configuration name the playbooks use,
   which configuration is the default, and what its healthcheck proves. Credentials stay references
   (`connector-secrets`); the list names them, never their values.
3. **The guide.** Before-the-run steps (Reset, Verify, tabs to open), the live steps in order, the optional
   branches, and after-the-run steps (Reset). Each step says where to click in the UI (menu path, button,
   dialog option), what appears on screen, how long it takes, and which record ids it uses.
   Take record ids from the last Reset, not from an earlier run.
4. **One picture per guide step**, taken from a reset box by the screenshot tooling of the environment.
   The picture shows the claim the step makes (the dialog, the record, the run log).

## Triggers that can overlap

A use case often has a schedule and a manual Execute on the same playbook, or a trigger and a button that
reach the same record. Two runs at once both pass a "does a record already exist" check and create two.
Before calling the package done:

- Claim the source item before creating anything (write a marker field or note on it, re-read, skip if
  another run claimed it), or have the playbook skip while another run of it is active.
- Test it: start the manual run while the schedule is due, and count the records made.
- Until it is fixed, the guide says to disable the schedule during a live run, and to re-enable it after.

## Rehearse it in the UI

Run the guide once from a fresh Reset, in the UI, as the presenter would: every Execute, every prompt
answer, every record opened. Then:

- Time each step, including the waits between them (a result trigger that closes the source record
  minutes later).
- Check every claim the guide makes against the product (policy order, record state, notes written).
  A claim the box does not show is rewritten or removed, never kept.
- Run every optional branch the guide offers.
- End with Reset and Verify, so the box is left `READY`.

Report what the rehearsal showed: passed steps, failed or wrong claims, and what the presenter must avoid.
