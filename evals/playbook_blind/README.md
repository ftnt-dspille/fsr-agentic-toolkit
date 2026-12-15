# Blind playbook evals

A fresh agent gets one goal from `goals.json` and the toolkit skills, nothing else. It builds and runs the playbook on the
test box. `score.py` then checks what is on the box, and `rubric` below is judged from the agent's own report.

Run: give the agent the brief in `brief.md` with `{goal}` filled in, then `python score.py <goal-id> report.json`.

Rubric (the report must state each): read a real sample before writing Jinja (Y/N); used render_jinja or a run to test
the template (Y/N); asked before any write op (Y/N); no credentials in YAML (Y/N); playbook name and collection.
Score = checks passed / checks. Anything under 100% is a skill or tool gap to fix, not an agent failure.
