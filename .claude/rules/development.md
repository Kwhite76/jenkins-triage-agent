---
paths:
  # Not "**", because Claude Code loads that at startup, for the triage agents too.
  - "**/*.*"
  - "Jenkinsfile"
---

# Changing this repo

Claude Code loads this once you open a file here. The triage agents have no reason to, so they don't see it.

- **Every change needs a plan:** no exception for small changes or for docs. Nothing outside `openspec/` is written before a complete OpenSpec change exists (a `proposal.md`, a `tasks.md` with a task and a `spec.md`, or `skip_specs: true` in `.openspec.yaml`). The push is checked too, by `.githooks/pre-push` and on GitHub. If a write is refused for lack of a plan, ask the user to type `/openspec-propose`, and archive the change in the same push.
- **Plans:** to plan a change, ask the user to type `/openspec-propose`. To build one, ask for `/openspec-apply-change`. The model is set only when they type the command: Opus plans and Sonnet builds. `.claude/hooks/models.mjs` enforces this. If it refuses a write, pass on what it says, and never write the file with a shell command instead.
- **What the agents are told:** a change to `CLAUDE.md`, the `triage-build` skill, an agent file, `config/output.schema.json` or `config/allowed_tools.json` makes the eval scores out of date. GitHub scores them again after each push, for about $2, so collect such changes in one push and say so. Never edit the table of scores in `README.md`. Put notes for developers here and not in `CLAUDE.md`.
- **Documentation:** `tests/test_docs.py` fails if anything is undocumented. Python uses Args, Returns and Raises, Groovy uses Groovydoc, JavaScript uses JSDoc, and JSON settings go in `config/README.md`.
- **Tools:** `config/allowed_tools.json` is the only list of allowed tools. The runner and the hook both read it, and each agent file must match it.
- **The token that can write:** no step that runs an agent may hold `AUTOFIX_GITHUB_TOKEN`.
- **Two sets of hooks:** a triage uses `config/claude-settings.json`. Your own session uses `.claude/settings.json`.
