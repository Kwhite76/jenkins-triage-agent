# Design

## Context

See proposal.md for the reason. What is there today:

- `.claude/hooks/models.mjs` runs before every file write in a Claude Code session here. It checks the model and fails closed.
- `.github/workflows/tests.yml` runs on every push, with no secret. `scores.yml` pushes a commit with new scores straight to the branch, as `github-actions[bot]`.
- The only ruleset on `main` blocks force pushes and deletion.
- The hook is JavaScript, because OpenSpec needs Node.js anyway and Python is often missing on Windows.

## Goals / Non-Goals

**Goals:**
- One definition of "has a plan", used in all three places.
- Each refusal says what to do next.

**Non-Goals:**
- Stopping someone who wants to cheat. `git push --no-verify` and a made-up plan both get past the first two checks. This is for people and agents who forget.
- Judging if a plan is good, or if it matches the code. That stays with the reviewer.

## Decisions

**1. One module with the rule: `.claude/hooks/plans.mjs`.** It answers two questions: what does a change folder still lack, and which unfinished changes are complete. Both the Claude Code hook and the commit check import it. Alternative: the OpenSpec CLI. It is slower, has to be installed, and would have to run before every single write.

A change is complete if it has a `proposal.md`, a `tasks.md` with at least one task, and at least one `spec.md` below `specs/`. `skip_specs: true` in `.openspec.yaml` replaces the last one.

**2. The commit check is `.github/scripts/check-plan.mjs`.** It takes a start and an end commit, and reads everything from Git at the end commit, not from the working folder. So it judges what is pushed, not what happens to lie around. A plan counts if a file in its folder changed between the two commits and the folder is complete at the end. A folder under `archive/` counts only if it did not exist at the start.

**3. Files come from the commits, not from one diff.** The bot's commits have to be left out one by one. Merge commits are skipped, because their content came in with the merged commits.

**4. The bot is recognized by its email address and by which files changed.** An author can be faked, but then only those two files get through, which is harmless.

**5. A Git hook in `.githooks/pre-push`, switched on with `git config core.hooksPath .githooks`.** Git never switches a repo's hooks on by itself, so `local/setup.ps1` does it, and the docs give the command. It is a short shell script that runs the commit check, because Git for Windows brings a shell. Alternative: a package such as husky. That is a dependency for one line.

**6. Its own workflow, `.github/workflows/openspec.yml`.** It also runs for pull requests, which `tests.yml` does not. It uses `pull_request` and never `pull_request_target`, so a fork gets no secret and no right to write. It also runs `openspec validate --all --strict`, with the pinned version.

No run is ever cancelled for a newer one, unlike in `tests.yml`. Each run covers only the commits of its own push, so a cancelled run would be a push that nobody checked. It runs for branches and not for tags, because a tag has no start commit.

**7. Commits that are on GitHub already are not checked again before a push.** A new branch or tag often brings none of its own. The Git hook skips a ref if a remote branch that this clone knows already contains its commit.

**8. Main stays open for direct pushes.** A required check would also stop the bot's commit with the scores. Until that is solved, a direct push that skips the Git hook is marked as failed, but not refused.

## Risks / Trade-offs

- [A forgotten unfinished change leaves the door open for any write in a session] → The push is still checked, and needs a plan that was touched in the same push.
- [A tiny fix now needs a plan] → Intended. The user asked for all changes. `skip_specs: true` keeps the plan short.
- [Shell commands that write files are not seen by the Claude Code hook] → As before. The push check and GitHub see the result.
- [A new branch has no start commit] → The check uses the point where it left the default branch.
- [PowerShell can't be tested here] → Keep the addition to `setup.ps1` to one command, and cover it with the existing text checks.

## Migration Plan

This change is the first one under the rule, so its own push passes the check. Afterwards, each clone needs `git config core.hooksPath .githooks` once. To undo it all, remove the workflow, the Git hook and the plan part of the Claude Code hook.
