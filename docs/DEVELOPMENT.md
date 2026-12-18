# Change it

[Back to the README](../README.md)

## Changing things

| To change | Layer | Edit |
| - | - | - |
| Model, limits, channels or dedupe time | 🟦 Harness | `config/triage.json`, explained in the [settings guide](../config/README.md) |
| Which repos get fixes, their test jobs and their limits | 🟦 Harness | `autofix` in `config/triage.json` |
| What an agent looks for | 🟪 Agent | Its file in `.claude/agents` or `.claude/skills` |
| Which tools an agent may use | 🟧 Hooks | `config/allowed_tools.json` **and** the agent's file |
| The output fields | 🟪 Agent | `config/output.schema.json` and `triage/notify/message.py` |
| Add a chat platform | 🟨 Notifier | Add one file to `triage/notify/adapters/`, then use its name as a target's `type` |
| Claude Code version | 🟦 Harness | `version` in `config/triage.json`, then run the tests. `tests/test_cli.py` proves the hooks still block |

Everything must be documented. `tests/test_docs.py` fails if a class, function, setting or file is not.

## Planning a change with OpenSpec

<img src="images/evals.svg" alt="Layer: Evals and tests" width="100%" height="36">

[OpenSpec](https://github.com/Fission-AI/OpenSpec) keeps a written plan for each change to this repo. Nothing in a triage uses it. **Opus writes the plan and Sonnet builds it.**

**Every change needs a plan, also a fix to the docs.** A plan is a folder in `openspec/changes` with a `proposal.md`, a `tasks.md` that has at least one task, and at least one `spec.md` below `specs/`. The changes that were made before this rule were planned in a chat, and are recorded in [PLAN.md](PLAN.md).

Install it once. It needs Node.js 22.20 or later:

```bash
npm install -g @fission-ai/openspec@2.4.1
```

Then open Claude Code in this folder and type:

| Type | To | Model |
| - | - | - |
| `/openspec-explore` | Think something through first | Opus |
| `/openspec-propose add a PagerDuty adapter` | Write the proposal, specs, design and tasks | Opus |
| `/openspec-update-change` | Change the plan | Opus |
| `/openspec-apply-change` | Build it, task by task | Sonnet |
| `/openspec-sync-specs` | Copy its specs into the main ones | Sonnet |
| `/openspec-archive-change` | Finish it | Sonnet |

How the rule is checked, in three places:

| Where | When | What happens |
| - | - | - |
| `.claude/hooks/models.mjs` | Claude Code writes a file in your own session | Sonnet may only write a file outside `openspec/` while a complete, unfinished change exists. The main specs and the archive need none |
| `.githooks/pre-push` | You push | The commits must touch a complete plan, or nothing is sent. A branch or tag on commits that GitHub already has is let through, because it brings no new change |
| `.github/workflows/openspec.yml` | After each push to a branch, and for each pull request | The same check, plus `openspec validate --all --strict`. A failure shows on the commit. A newer push never cancels the check of an older one, because each run covers only its own commits |

Both checks run `.github/scripts/check-plan.mjs`, and all three use `.claude/hooks/plans.mjs` to decide if a plan is complete. A plan counts if the commits add or change a file in its folder, and it is complete at the last commit. If the commits archive it, that counts too, but a plan that was archived before them does not. The only commit that needs no plan is the one where GitHub saves new scores: it comes from `github-actions[bot]` and changes only `evals/latest.json` and the table in the README.

**Switch on the Git hook once in each clone.** `local/setup.ps1` does it for you. Otherwise run:

```bash
git config core.hooksPath .githooks
```

It needs Node.js, like OpenSpec does.

**If a push or a write is refused:** it names the files and what the plan lacks. Type `/openspec-propose` followed by what you want to change, let Opus write the plan, then build it with `/openspec-apply-change`, and push again. Archive the change in the same push (`/openspec-archive-change`), so that the plan is in `openspec/changes/archive` and the next change starts clean.

**Keep the plan short for a small change.** Two or three lines in the proposal, one task, and `skip_specs: true` in the change's `.openspec.yaml` instead of a spec. The check still wants all three parts, because a rule with an exception for small changes would soon cover all of them.

**What this does not stop:** `git push --no-verify` skips the Git hook, and `main` still accepts a direct push, because a required check on GitHub would also stop the commit that saves the scores. Such a push is marked as failed on GitHub, but it is not refused. The checks are for people and agents who forget, and a made-up plan gets past them. Whether the plan is good, or fits the code, is for the reviewer.

How the models are kept apart:

- Each command names its own model in `.claude/skills/openspec*`. That works only when you type the command, so Claude can't start a planning, building or archiving step itself.
- A command's model lasts for one message. After that, the session is back on Sonnet, the default in `.claude/settings.json`. **If Opus asks you something, start your answer with the same command.**
- **A hook enforces it.** `.claude/hooks/models.mjs` runs before every file write in your own sessions here. Only Opus can write a plan, and only Sonnet can write anything else, apart from ticking off tasks. Sonnet must also have a complete plan first, unless it writes the main specs or the archive. If the hook can't run, nothing is written. It does not see files written by a shell command, so `openspec/config.yaml` tells Claude not to do that.

> [!NOTE]
> If you have OpenSpec's skills in your home folder too, Claude Code uses those instead, and they name no model. Look for folders named `openspec-...` in `.claude\skills` in your home folder. The hook still applies to them.

`openspec update` rewrites the skills and drops the model lines. `tests/test_openspec.py` then fails and says what to put back.

The Jenkins agents are separate. They all use the model in `config/triage.json`.

## Guidance it follows

Checked on 2026-12-18 against Anthropic's [best practices for Claude Code](https://code.claude.com/docs/en/best-practices) and its [security page](https://code.claude.com/docs/en/security). The main idea there: a rule with no exceptions belongs in code, and a prompt is for judgment.

| Practice | Here |
| - | - |
| Enforce hard rules with hooks, and block when a hook fails | `allowlist.py` in every run, `models.mjs` in your own sessions |
| Deny rules and least privilege | One tool list for each agent, read-only accounts, and the token that can write only in steps without an agent |
| MCP for systems that Claude can't see, with only the tools it needs | Jenkins and GitHub, each limited to named read tools |
| Skills for procedures, typed only if they have side effects | `triage-build`, `fix-build`, `review-fix`, and OpenSpec's planning and building commands |
| Subagents for parallel work and independent review | Two run in parallel. The verifier doesn't see the main agent's confidence. The reviewer judges the change first and the fixer's description last |
| Treat what the agent reads as untrusted | Logs, PRs and code are data. Answers are checked by code before use, and a planted instruction is one of the evals |
| Limits for unattended runs | Turns, cost, time, one try for each commit, and two off switches |
| A check that returns pass or fail | Auto-fix merges only after the repo's tests pass. This repo's own tests run on every push, and the agent is scored again when its instructions change |
| Records | An audit log for each agent, kept with the build |
| A short CLAUDE.md, without the file layout | It holds only what the triage agents need. Notes for developers load by themselves from `.claude/rules` |

**Where it departs from that guidance, on purpose:** a person should approve a merge. Auto-fix merges by itself once the tests pass and the reviewer approves. That was chosen for the demo repo. Before adding a real repo, set `autofix.auto_merge` to `false`, or protect its default branch so that GitHub requires a person's review.

## Every file

| File | Layer | What it does |
| - | - | - |
| `vars/triageFailure.groovy` | 🟥 Jenkins | The step that failing jobs call |
| `Jenkinsfile` | 🟥 Jenkins | The triage job |
| `triage/run.py` | 🟦 Harness | Starts the agent and writes `result.json` |
| `triage/context.py` | 🟦 Harness | Checks the parameters and builds links |
| `triage/dedupe.py` | 🟦 Harness | Skips repeats |
| `triage/report.py` | 🟦 Harness | Checks the agent's answer |
| `triage/evidence.py` | 🟦 Harness | Checks excerpts against what the agent read |
| `triage/fix.py` | 🟦 Harness | Runs auto-fix: propose, open, check the tests, review and merge |
| `triage/change.py` | 🟦 Harness | Refuses unsafe changes |
| `triage/github.py` | 🟦 Harness | The few GitHub calls that auto-fix needs |
| `triage/jenkins.py` | 🟦 Harness | Asks Jenkins how a test build ended, and which commit it tested |
| `triage/redact.py` | 🟦 Harness | Removes secrets, for the hooks and the notifier |
| `config/triage.json` | 🟦 Harness | Main settings |
| `config/claude-settings.json` | 🟧 Hooks | Turns on the hooks and the refusals |
| `config/allowed_tools.json` | 🟧 Hooks | The tools each agent may use |
| `.claude/hooks/allowlist.py` | 🟧 Hooks | Refuses other tools |
| `.claude/hooks/audit.py` | 🟧 Hooks | Writes the audit log |
| `.claude/hooks/models.mjs` | 🟧 Hooks | Only in your own sessions: lets Opus write plans, and Sonnet write the rest once a complete plan exists |
| `.claude/hooks/plans.mjs` | 🟧 Hooks | The one definition of a complete OpenSpec plan, used by the model hook and the commit check |
| `config/mcp.json` | 🟩 MCP | The two servers |
| `CLAUDE.md` | 🟪 Agent | Rules and background for every run |
| `.claude/rules/development.md` | ⬛ Development | Notes for changing this repo. Loads only in your own sessions, so the agents never see it |
| `.claude/skills/triage-build/SKILL.md` | 🟪 Agent | The playbook |
| `.claude/skills/fix-build/SKILL.md` | 🟪 Agent | How to write a fix |
| `.claude/skills/review-fix/SKILL.md` | 🟪 Agent | How to review one |
| `.claude/agents/log-analyst.md` | 🟪 Agent | Finds the first real error |
| `.claude/agents/change-investigator.md` | 🟪 Agent | Finds likely related PRs |
| `.claude/agents/history-checker.md` | 🟪 Agent | Spots flaky and infrastructure problems |
| `.claude/agents/verifier.md` | 🟪 Agent | Tries to disprove the conclusion |
| `config/output.schema.json` | 🟪 Agent | The format of the diagnosis |
| `config/fix.schema.json` | 🟪 Agent | The format of a proposed fix |
| `config/review.schema.json` | 🟪 Agent | The format of a review |
| `triage/notify/__main__.py` | 🟨 Notifier | Checks, cleans, routes and sends |
| `triage/notify/message.py` | 🟨 Notifier | The fields, their order and how they are shortened |
| `triage/notify/base.py` | 🟨 Notifier | Sending and retries |
| `triage/notify/adapters/teams.py` | 🟨 Notifier | Teams format |
| `triage/notify/adapters/slack.py` | 🟨 Notifier | Slack format |
| `triage/notify/adapters/discord.py` | 🟨 Notifier | Discord format |
| `evals/run_evals.py` | ⬛ Evals | Scores the agent on recorded failures |
| `evals/replay_mcp.py` | ⬛ Evals | Stands in for Jenkins and GitHub |
| `local/setup.ps1` | ⬛ Tests | First-time setup on Windows |
| `local/Dockerfile` | ⬛ Tests | The container that setup uses |
| `local/login.py` | ⬛ Tests | Asks for your own Claude login on Linux and macOS, once |
| `local/common.ps1` | ⬛ Tests | Functions that both setup scripts share |
| `local/jenkins.ps1` | 🟥 Jenkins | Starts the throwaway Jenkins and runs the demo |
| `local/jenkins/compose.yaml` | 🟥 Jenkins | Its two containers |
| `local/jenkins/jenkins.yaml` | 🟥 Jenkins | Its users, credentials and jobs |
| `local/jenkins/init.groovy` | 🟥 Jenkins | Sets its API tokens and connects the triage node |
| `local/jenkins/plugins.txt` | 🟥 Jenkins | Its plugins |
| `local/jenkins/controller.Dockerfile` | 🟥 Jenkins | The controller |
| `local/jenkins/agent.Dockerfile` | 🟥 Jenkins | The triage node |
| `local/jenkins/start-agent.sh` | 🟥 Jenkins | Connects the node to the controller |
| `local/jenkins/mcp.json` | 🟩 MCP | The two servers, with GitHub's running without Docker |
| `local/jenkins/demo.py` | ⬛ Tests | Builds the demo job, shows the triage, and builds `main` again after a fix is merged |
| `local/jenkins/demo-repo/`, `demo-bug/` | ⬛ Tests | The good version of the demo repo, and the bug |
| `tests/` | ⬛ Tests | One file for each part |
| `docs/examples/` | ⬛ Tests | The real output shown in the [examples](EXAMPLES.md) |
| `openspec/` | ⬛ Development | OpenSpec's settings, and the plans and specs it keeps |
| `.claude/skills/openspec*/` | ⬛ Development | OpenSpec's commands for Claude Code, with a model for each |
| `.claude/settings.json` | ⬛ Development | For your own sessions in this repo: Sonnet as default, the model hook, and no reading of `.env` |
| `.github/workflows/tests.yml` | ⬛ Tests | Runs every free test on GitHub after each push |
| `.github/workflows/scores.yml` | ⬛ Evals | Scores the agent again when its instructions change. Uses Claude |
| `.github/workflows/openspec.yml` | ⬛ Tests | Checks after each push to a branch and for each pull request that the commits come with a plan, and validates every spec and change |
| `.github/scripts/check-plan.mjs` | ⬛ Development | Decides if a set of commits has a plan. The Git hook and GitHub both run it |
| `.githooks/pre-push` | ⬛ Development | Runs that check before a push, once you switch it on |
