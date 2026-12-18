# Plan: Jenkins failure triage agent

Status: **approved and built** on 2026-12-17. Setup is in [SETUP.md](SETUP.md).

Changes made while building:

- **Subagents run in the foreground.** They start in the background by default, and Claude Code then asked for the final answer before they had reported back. The two parallel ones still run in parallel.
- **The hooks load from `config/claude-settings.json`**, not `.claude/settings.json`. Otherwise they would block your own Claude Code sessions in this repo.
- **The allowlist is per agent**, so log-analyst can't use a GitHub tool, for example.
- **`vars/` and `Jenkinsfile` are at the top level**, because Jenkins looks for shared library steps in `vars/`.
- **Slack blocks set `verbatim`**, or Slack turns a plain `@here` into a real one.
- **Two small files were added:** `triage/context.py` (parameter checks and links) and `triage/report.py` (checks on the agent's answer).
- **`evals/replay_mcp.py` was added**, so the evals can run without a Jenkins.
- **`local/` was added**, because the runner needs Linux (file locks and process groups) and the first user is on Windows.
- **history-checker and verifier can read a build's commit.** The first evals showed that they could not prove a test flaky without it.
- **Excerpts are checked by code.** A real model sometimes added line numbers or wrote its own summary as an excerpt, so `triage/evidence.py` compares each line with what the tools returned.
- **`local/jenkins/` was added**, to prove the whole flow with a real Jenkins, because there was none to test against.
- **All three platforms are on by default.** `TRIAGE_TARGETS` can limit one Jenkins to some of them, and the local setup asks which to use.
- **Auto-fix was added**, at the user's request, after the triage worked. It replaces "diagnose only" for the repos listed under `autofix.repos`. The agents still can't write: they return JSON, and `triage/fix.py`, `triage/change.py` and `triage/github.py` check it and make the change with a separate token. It is three files so that the limits, the GitHub calls and the order of the steps can each be tested alone. The user chose to merge on the reviewer's approval alone, without tests, and to start with the demo repo only.
- **Auto-fix now waits for the repo's tests**, at the user's request, after a check against Anthropic's guidance. This replaces "the reviewer's approval alone, without tests" above. Jenkins runs them in a job named under `autofix.test_jobs`, and `triage/jenkins.py` was added to ask Jenkins for the result, so that the pipeline's word is not enough. No person approves the merge unless `autofix.auto_merge` is `false`.
- **The reviewer checks the fixer's description**, at the user's request, after a fix claimed a change that it didn't make. It used to get no words from the fixer at all. Now it gets them last, and a wrong one stops the merge in code.
- **`.github/workflows/scores.yml` was added**, at the user's request, to keep the scores up to date. It is a separate file from `tests.yml`, so that the tests still need no secret. The job with the Claude login can't change the repo, and the job that commits runs no agent.
- **The agent must list the recent PRs on every run**, at the user's request, with `list_pull_requests`. The report has a new field, `other_prs`, for those it ruled out. The audit log proves that the list was read.
- **Messages have a large title and a color for each section**, at the user's request. Slack needs its legacy attachments for that.
- **OpenSpec was added**, at the user's request, to plan later changes. Opus plans and Sonnet builds. Its skills are real copies and not links, because Git on Windows turns links into text files.
- **A hook for the Opus and Sonnet split, and a test run on GitHub, were added** after a check against Anthropic's current guidance. The split was an instruction at first, and an instruction can't guarantee anything. Until then, nothing made sure that the tests were run. The test container also got Groovy, because the pipeline tests were skipped in it.
- **CLAUDE.md has no repo map**, although the brief asked for one. Anthropic's guidance now says to leave the file layout out, because Claude finds it by itself and every agent pays to read it. The notes for developers moved to `.claude/rules/development.md`, which a triage does not load.
- **Everything is documented, and `tests/test_docs.py` enforces it.** [STEPS.md](STEPS.md) labels every step by layer.
- **The README was split up** before the repo became public. The steps, setup and examples are now pages in `docs`.
- **`local/login.py` was added**, at the user's request, so that everyone who downloads this is asked for their own Claude login. On Windows, `setup.ps1` did that already.
- **Every change needs an OpenSpec plan**, at the user's request, 2026-12-18. OpenSpec had been set up the day before and no change had used it, and the README said that Opus plans and Sonnet builds each change, which was true of none. The changes above were planned in a chat and are recorded here. From now on a change without a plan is refused when Claude Code writes a file, before a push, and on GitHub. This was the first change planned in OpenSpec, see `openspec/changes/archive`. Five files were added: `.claude/hooks/plans.mjs` (what a complete plan is), `.github/scripts/check-plan.mjs` (the check on commits), `.githooks/pre-push` (runs it before a push), `.github/workflows/openspec.yml` (runs it on GitHub) and `tests/test_plan_check.py`. `main` still accepts a direct push, because a required check would also stop the commit that saves the scores. Review found two fixes: the GitHub check is never cancelled by a newer push and skips tags, and the Git hook lets a branch or tag through when GitHub already has its commits.

The rest of this file is the plan as approved.

The brief is in [SPEC.md](SPEC.md). Docs were checked on 2026-12-17.

## 1. Where the current docs change the brief

| # | Finding | What the plan does |
| - | - | - |
| 1 | A PreToolUse hook **fails open** by default. A crash, a timeout, or any exit code other than 0 or 2 lets the call through. | Set `"onFailure": "block"` on the hook. It needs Claude Code 2.1.295 or later. A test crashes the hook on purpose and expects a block. |
| 2 | In `claude -p`, `permissions.allow` rules in the repo's `.claude/settings.json` are **ignored** unless the folder has been trusted. Deny rules and hooks still apply. | The runner passes the allowlist with `--allowedTools`. The repo settings hold only hooks and deny rules. |
| 3 | `--tools` limits built-in tools only. It does not limit MCP tools. | MCP tools are limited by the server, `--allowedTools`, `dontAsk` and the hook. |
| 4 | The Jenkins MCP plugin includes write tools (`triggerBuild`, `rebuildBuild`, `replayBuild`, `cancelBuild`, `updateBuild`, `createPipeline`). It documents no per-tool off switch. | Use a dedicated Jenkins user with read permissions only. Jenkins API tokens carry all of their user's permissions, so the user itself must be read-only. |
| 5 | The documented GitHub MCP tools include no "compare commits" tool and no "PRs for a commit" tool. | change-investigator combines Jenkins `getBuildChangeSets` with GitHub `list_commits`, `get_commit` and `search_pull_requests`. |
| 6 | Large MCP results (25,000 tokens or 50,000 characters) are saved to a file outside the repo. | log-analyst searches first, then reads small pages of the log. Reads outside the working directory stay blocked. |
| 7 | With `--output-format json`, a bad MCP entry is skipped and the run continues. | The runner requires at least one successful Jenkins call in the audit log. Otherwise it reports "triage failed". This also proves the hooks ran. |
| 8 | Teams Workflows answers 202 when it *accepts* a message, which does not prove the card was posted. | The log says "accepted", not "delivered", for Teams. |
| 9 | `--bare` is due to become the default for `-p`, and bare mode skips hooks. | Pin the version. An upgrade must pass the hook tests first. |

## 2. File tree

```text
jenkins-triage-agent/
├── CLAUDE.md                      # hard rules, job naming, flaky tests (<200 lines)
├── .claude/
│   ├── settings.json              # hooks and deny rules only
│   ├── skills/triage-build/SKILL.md
│   ├── agents/
│   │   ├── log-analyst.md
│   │   ├── change-investigator.md
│   │   ├── history-checker.md
│   │   └── verifier.md
│   └── hooks/
│       ├── allowlist.py           # PreToolUse
│       └── audit.py               # PostToolUse
├── config/
│   ├── triage.json                # targets, routing, limits, Claude Code version
│   ├── allowed_tools.json         # single allowlist, read by the runner and the hook
│   ├── mcp.json                   # ${VAR} placeholders, no secrets
│   └── output.schema.json
├── triage/
│   ├── run.py                     # runs claude, writes result.json
│   ├── dedupe.py                  # failure fingerprint and expiry
│   ├── redact.py                  # shared by the audit hook and the notifier
│   └── notify/
│       ├── __main__.py            # validate, redact, route, send
│       ├── base.py                # adapter interface, retry, truncation order
│       ├── teams.py
│       ├── slack.py
│       └── discord.py
├── jenkins/
│   ├── vars/triageFailure.groovy  # shared library step
│   └── Jenkinsfile                # the triage job
├── evals/
│   ├── cases/                     # past failures, no answers
│   ├── answers.json               # agent is denied access to this
│   └── run_evals.py
├── tests/
└── docs/
```

## 3. Data flow

```text
Failing job: post { failure } -> triageFailure()
   |  starts the triage job without waiting; every error is caught
   v
Triage job (agent label, never the controller)
   1. Check the kill switch and validate the parameters
   2. Fingerprint the failure; stop if it was reported recently
   3. Run claude -p from this repo            [read-only Jenkins + GitHub tokens]
        log-analyst
          -> change-investigator + history-checker (parallel)
          -> verifier
        -> result.json
   4. Validate, redact, route, send           [webhook credentials only]
        -> Teams / Slack / Discord, each independent of the others
   5. Archive result.json, audit log and payloads
```

- Steps 3 and 4 are separate processes with separate credentials. Claude never holds a webhook URL.
- The runner adds the job name and build link from the trigger parameters. The agent cannot alter them.
- The notifier accepts only evidence links that point to your Jenkins or GitHub hosts.
- The trigger step refuses to run inside the triage job, so it cannot loop.

## 4. Permissions

Built-in tools are `Read`, `Skill` and `Agent`. MCP tools are allowed one by one:

| Agent | Tools |
| - | - |
| Main session | `Read`, `Skill`, `Agent`, Jenkins `getBuild` |
| log-analyst | Jenkins `getBuild`, `searchBuildLog`, `getBuildLog`, `getTestResults` |
| change-investigator | Jenkins `getBuild`, `getBuildChangeSets`, `getBuildScm`; GitHub `list_commits`, `get_commit`, `search_pull_requests`, `pull_request_read`, `get_file_contents` |
| history-checker | Jenkins `getJob`, `getBuild`, `searchBuildLog`, `getTestResults`, `getFlakyFailures` |
| verifier | Jenkins `searchBuildLog`, `getBuildLog`; GitHub `get_commit`, `pull_request_read` |

A write has to get past all of these layers:

1. Read-only Jenkins user, and a read-only GitHub token limited to the repos in scope.
2. GitHub MCP server in read-only mode with named tools.
3. `--tools`, `--allowedTools` and `--permission-mode dontAsk`.
4. The PreToolUse hook, which blocks on any error.

Also set:

- Nested subagents and built-in subagents are off.
- Skill shell commands are off.
- `Read` is denied for `evals/` and blocked outside the repo.
- A clean config directory per run, so nothing on the Jenkins node leaks in.

## 5. Notifiers

| | Teams | Slack | Discord |
| - | - | - | - |
| Format | Adaptive Card | Block Kit | Embed |
| Size limit | 28 KB | 3,000 characters per section, 50 blocks | 6,000 characters per embed |
| Success | 202 (accepted) | 200 `ok` | 204, or 200 with `wait=true` |
| Rate limit | Workflows limits are not clearly documented; back off on 429 | 429 with `Retry-After` | 429 with `retry_after` |
| Mentions | No mention entities; strip `<at>` | Escape `&`, `<`, `>` | Break `@`; `allowed_mentions: {"parse": []}` |

The Slack `ok` body and any limit taken from a secondary source get rechecked against the vendor docs in step 5.

Unbuilt targets get a stub that raises a clear error if it is configured.

## 6. Operations

- **Dedupe:** the key is the job name plus a normalised first error (numbers, timestamps and hashes removed). It runs before Claude, so repeats cost nothing. Default expiry is 24 hours.
- **Concurrency:** set by the number of executors on the triage label, so no extra plugin is needed.
- **Kill switch:** a Jenkins global variable, `TRIAGE_ENABLED`, checked by both the trigger step and the runner.
- **Limits:** turns, spend and Jenkins timeout come from `triage.json`. The spend cap uses Claude Code's own estimate and can be passed slightly, so it is set below your real ceiling.

## 7. Build order

Each step ends with passing tests and its own commit.

1. **Runner and schema.** Uses a fake `claude` for success, bad JSON, missing output, timeout and over budget. Also confirms how `--json-schema` interacts with the tool allowlist, which the docs don't cover.
2. **MCP.** Config, allowlist, and a check that a write tool is refused by each layer.
3. **Skill and subagents.** Confirms the order, the parallel step and the final JSON in `-p` mode.
4. **Hooks.** Allow, deny, crash, timeout, redaction, prompt-injection log.
5. **Notifiers.** The same contract fixtures for every built adapter, plus dry run.
6. **Jenkins trigger.** Proves that a triage failure leaves the original build's result unchanged and does not loop.

The eval set runs after step 4. It reports category accuracy, root cause accuracy and cost per run.

## 8. Decisions made, easy to change

- **Python 3 with one runtime dependency (`jsonschema`).** Hooks, runner and notifiers share the redaction code.
- **Claude Code 2.1.352 as the starting pin.** It is the version in the build environment and it supports `onFailure`.
- **`claude-sonnet-5-5` for every agent to start.** The evals decide whether any agent can use a cheaper model.
- **GitHub MCP server run locally in Docker**, pinned by digest, so the read-only flag is under your control.

No components were added beyond the brief. `dedupe.py` and `redact.py` implement items it already asks for.

## 9. Open questions

Needed before step 1:

1. Which notification targets: Teams, Slack, Discord?
2. Is Python available on the Jenkins agent, or do you prefer Node?
3. How does Claude authenticate: API key, Bedrock, Google Cloud or Foundry?

Needed before step 2:

4. Jenkins URL and version. The MCP plugin needs **2.541.3 or later**. Can you install plugins?
5. GitHub organisation and repos. Is it github.com or GitHub Enterprise Server?
6. Triage node label. Does it have Docker, and network access to GitHub, the Claude API and the webhooks?

Needed later:

7. Test and build stack, job naming and known flaky tests (step 3).
8. Webhook credential IDs, and one channel or a job-to-channel map (step 5).
9. 10 to 20 past failures with known causes, with logs exported (evals).
10. Spend cap per run, and whether 24 hours is the right dedupe window.

## Sources

- Claude Code: [headless](https://code.claude.com/docs/en/headless), [CLI](https://code.claude.com/docs/en/cli-reference), [hooks](https://code.claude.com/docs/en/hooks), [subagents](https://code.claude.com/docs/en/sub-agents), [skills](https://code.claude.com/docs/en/skills), [MCP](https://code.claude.com/docs/en/mcp), [permissions](https://code.claude.com/docs/en/permissions)
- [Jenkins MCP Server plugin](https://plugins.jenkins.io/mcp-server/)
- GitHub MCP server: [README](https://github.com/github/github-mcp-server), [configuration](https://raw.githubusercontent.com/github/github-mcp-server/main/docs/server-configuration.md)
- [Teams webhooks](https://learn.microsoft.com/en-us/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook), [Slack rate limits](https://docs.slack.dev/apis/web-api/rate-limits), [Discord webhooks](https://docs.discord.com/developers/resources/webhook)
