# Skill notes

Each skill is a short instruction file an agent loads before a kind of task. These pages record, for each one,
which tools it tells the agent to use and why, the decisions in it and the evidence behind them (a commit, an eval,
a failure seen on a real box), what it leaves to the tools, and how to test it.

Use them to judge a skill: does it recommend the right tool at each step, does every instruction still match what
the tool does, and is there an eval that would catch it going wrong. The generated
[skills and tools matrix](../reference/skills-and-tools.md) shows the same tool recommendations counted from the
skills' own text, plus the tools no skill mentions.

| Skill | Notes |
|---|---|
| playbook-authoring | [notes](playbook-authoring.md) |
| debug-and-repair | [notes](debug-and-repair.md) |
| prove-the-work | [notes](prove-the-work.md) |
| use-case-building | [notes](use-case-building.md) |
| box-onboarding | [notes](box-onboarding.md) |
| module-building | [notes](module-building.md) |
| connector-building | [notes](connector-building.md) |
| connector-secrets | [notes](connector-secrets.md) |
| dashboard-building | [notes](dashboard-building.md) |
| investigation | [notes](investigation.md) |
| widget-building | [notes](widget-building.md) |
| widget-angularjs | [notes](widget-angularjs.md) |
| widget-design | [notes](widget-design.md) |

Where a decision has no recorded evidence, the page says so. That is a to-do for an eval, not a verdict.
