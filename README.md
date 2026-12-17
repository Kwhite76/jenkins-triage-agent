# jenkins-triage-agent

When a Jenkins job fails, this agent finds the likely cause and reports it to Teams, Slack or Discord.

It diagnoses only. It never edits code, pushes, reruns jobs or changes Jenkins.

**Status:** built and tested without a live Jenkins, GitHub or Claude model. See [What is not tested yet](#what-is-not-tested-yet).

## How it works

1. A failing job calls `triageFailure()`, which starts the triage job and does not wait.
2. `triage/dedupe.py` stops if the same job already reported the same first error in the last 24 hours.
3. `triage/run.py` runs Claude Code with read-only tools. Four subagents read the log, the changes and the history, then try to disprove the conclusion.
4. `triage/notify` checks the answer, removes secrets and sends it. Claude never sees a webhook.

If the agent fails at any point, the channel gets a "Triage failed" message with the build link.

## Try it without Jenkins

You need Python 3.10 or later on Linux or macOS, and Claude Code.

```bash
npm install -g @anthropic-ai/claude-code@2.1.352
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest ruff

python3 -m pytest                     # free, no login needed

export ANTHROPIC_API_KEY=...          # or CLAUDE_CODE_OAUTH_TOKEN, not both
python3 -m evals.run_evals 01         # one recorded failure with a real model
python3 -m evals.run_evals            # all 11
```

For a Claude subscription, run `claude setup-token` to get a value for `CLAUDE_CODE_OAUTH_TOKEN`. Runs then count against that person's plan limits.

## Set up in Jenkins

### 1. Plugins and node

- Jenkins 2.541.3 or later with the **MCP Server** plugin, plus Pipeline, Git and Credentials Binding.
- A node labelled `triage`, never the controller, with Python 3.10+, Docker and Claude Code 2.1.352 on the `PATH`. Give it one executor for each triage you want to run at once.
- The node must reach Jenkins, GitHub, the Claude API and your webhooks.

### 2. Read-only accounts

This is the most important step. It is what makes a configuration mistake harmless.

- **Jenkins:** create a separate user with only **Overall/Read**, **Job/Read** and **View/Read**. A Jenkins API token can do everything its user can, so do not use a token from a normal account. The MCP plugin offers tools that start and cancel builds.
- **GitHub:** create a fine-grained token for only the repos in scope, with read-only **Contents**, **Pull requests** and **Metadata**.

### 3. Credentials

| ID | Kind | Value |
| - | - | - |
| `triage-jenkins-reader` | Username with password | The read-only user and its API token |
| `triage-github-reader` | Secret text | The read-only GitHub token |
| `triage-claude` | Secret text | Claude API key or subscription token |
| `triage-teams-webhook` | Secret text | Teams Workflows webhook URL |
| `triage-slack-webhook` | Secret text | Slack incoming webhook URL |
| `triage-discord-webhook` | Secret text | Discord webhook URL |

Remove any platform you don't use from `config/triage.json`, in both `targets` and `default`.

### 4. Global variables

| Name | Value |
| - | - |
| `GITHUB_MCP_IMAGE` | Required. `ghcr.io/github/github-mcp-server@sha256:...`. To get the digest, pull a release and run `docker image inspect --format '{{index .RepoDigests 0}}' <image>` |
| `TRIAGE_CLAUDE_AUTH` | `CLAUDE_CODE_OAUTH_TOKEN` if you use a subscription. Default `ANTHROPIC_API_KEY` |
| `TRIAGE_ENABLED` | `false` stops all triage. This is the kill switch |
| `TRIAGE_JOB_PATH` | Only if the triage job is not called `jenkins-triage` |
| `TRIAGE_AGENT_LABEL` | Only if the node label is not `triage` |
| `GITHUB_HOST` | Only for GitHub Enterprise Server. Also change `github_url` in `config/triage.json` |

### 5. Jobs

1. Create a Pipeline job called `jenkins-triage` that uses the `Jenkinsfile` in this repo.
2. Add this repo as a shared library called `jenkins-triage`. A folder-level library runs in the Groovy sandbox, which is safer than a global one.
3. Run `jenkins-triage` by hand once with `DRY_RUN` ticked, using a build that failed. The messages are in the build's `out/payloads`.
4. Add the trigger to a failing job:

```groovy
@Library('jenkins-triage') _

pipeline {
    agent any
    stages { /* ... */ }
    post { failure { triageFailure() } }
}
```

## Settings

All in `config/triage.json`: Claude version and model, limits, dedupe window, targets and routing.

Routes are checked in order and the first match wins. Jobs that match nothing go to `default`:

```json
"routes": [
  { "jobs": "payments/*", "targets": ["slack-payments"] }
]
```

Add job naming and known flaky tests to `CLAUDE.md`.

**To add a platform**, add one file to `triage/notify/adapters/` and use its name as a target's `type`. The contract tests find it and ask for its success and rate limit examples.

**To upgrade Claude Code**, change `version` in `config/triage.json`, install that version on the node and run the tests. `tests/test_cli.py` proves the safety hooks still block.

## What is not tested yet

- **A real model.** Accuracy and cost are unknown until you run the evals.
- **Your failures.** The 11 eval cases are synthetic. Replace them with 10 to 20 real ones; each is one file in `evals/cases` plus an entry in `evals/answers.json`.
- **A real Jenkins.** The trigger ran on plain Groovy with stand-in steps. The `Jenkinsfile` was only checked for valid Groovy.
- **Real tool schemas.** The replay server copies the tool names from the Jenkins plugin and GitHub docs, with simplified arguments.
- **How the cards look.** Payloads match the documented limits but were not posted to Teams, Slack or Discord.

Two limits to know about:

- Teams answers "accepted", which does not prove the card was posted. Check the workflow's run history if one is missing.
- The spend cap uses Claude Code's own estimate and can be passed slightly.
