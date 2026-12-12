- `SKILL.md`, the `jira-communication` references and the `jira-syntax`
  templates start every shipped script in the two-step uv form
  (`uv python find --system`, then `uv run --python "$PY"`), so a `.venv`
  in the session's directory can no longer supply the interpreter (CWE-427,
  lufox-digital/skill-repo-skill#518). The `Bash(uv run …)` entry is gone
  from `allowed-tools`, so Claude Code asks before each script start.
