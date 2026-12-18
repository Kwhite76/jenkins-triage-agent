# Proposal

## Why

OpenSpec was set up on 2026-12-17, but not one change has gone through it since. The rule was only a request, so nothing noticed. The README even says that Opus plans and Sonnet builds each change, which was not true of any change so far.

## What Changes

- **A change without a plan is refused.** Every change to this repo, docs included, needs an OpenSpec change with a proposal, specs and tasks. This is checked in three places:
  - when Claude Code writes a file in your own session, where today only the model is checked (⬛ Development)
  - when you push, before anything leaves your computer (⬛ Development)
  - on GitHub, after each push and for each pull request, where the plan is also validated (⬛ Evals and tests)
- **One exception:** the commit in which GitHub saves new scores. It contains results and no decisions.
- **The README and docs say what is true:** which changes were made before this rule, and that every change from now on has a plan.

Out of scope:

- Plans for changes that are already finished. Writing them now would fake a history.
- Specs for what the repo already does. They would be useful, but are a change of their own.
- Making GitHub refuse a direct push to `main`. It would also refuse the commit that saves the scores.
- Everything that a triage does. No agent, prompt or setting of it changes.

## Capabilities

### New Capabilities

- `change-process`: how a change to this repo is planned, built and checked, and what happens to one that skips a step.

### Modified Capabilities

None.

## Impact

- `.claude/hooks/models.mjs`, the hook for your own sessions
- A new script that decides if a set of commits has a plan, a Git hook that runs it before a push, and a GitHub workflow that runs it after one
- `local/setup.ps1`, which switches the Git hook on
- `.claude/rules/development.md`, `openspec/config.yaml`, `README.md`, `docs/DEVELOPMENT.md`, `docs/PLAN.md`
- The new workflow downloads OpenSpec 2.4.1 to validate the plans. It is the version that the docs already name, and it gets no secret and no right to write.
- The instructions of the triage agents stay the same, so the eval scores stay up to date.
