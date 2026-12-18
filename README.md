# jenkins-triage-agent

When a Jenkins job fails, this agent finds the likely cause and reports it to Teams, Slack or Discord. It diagnoses only: it never edits code, pushes, reruns jobs or changes Jenkins.

> [!WARNING]
> The whole flow has run once with a real Jenkins, GitHub, Claude model and Discord, on a small demo failure. It has not been used on a real team's failures. See [What is not tested yet](#what-is-not-tested-yet).

**Contents:** [The layers](#the-layers) · [The steps at a glance](#the-steps-at-a-glance) · [Every step](#every-step) · [Setup](#setup) · [Try it without Jenkins](#try-it-without-jenkins) · [Try it with a throwaway Jenkins](#try-it-with-a-throwaway-jenkins) · [Changing things](#changing-things) · [Every file](#every-file) · [What is not tested yet](#what-is-not-tested-yet)

## The layers

Every step belongs to one layer. The color is the same everywhere on this page.

| Layer | What it is | Does it use AI? |
| - | - | - |
| 🟥 **Jenkins** | Your CI server. It starts everything and holds the secrets | No |
| 🟦 **Harness** | Ordinary Python around the agent. It starts the agent, limits it and checks its answer | No |
| 🟧 **Hooks** | The part of the harness that Claude Code calls on every tool call. It can refuse one | No |
| 🟩 **MCP** | The connections the agent uses to read Jenkins and GitHub | No |
| 🟪 **Agent** | Claude, with its instructions and four subagents. The only part that makes judgments | **Yes** |
| 🟨 **Notifier** | Ordinary Python that cleans the answer and sends it | No |
| ⬛ **Evals and tests** | Checks that all of this works. Not part of a live run | Evals only |

**Agent or harness?** The agent decides what broke. The harness decides what the agent may do, and whether its answer is good enough to send.

```mermaid
flowchart TD
    A["1. Job fails"] --> B["2. Triage job starts"]
    B --> C["3. Check the request"]
    C --> D["4. Skip repeats"]
    D --> E["5. Start the agent, locked down"]
    E --> H["8. Follow the playbook"]
    H --> I["9. log-analyst"]
    I --> J["10. change-investigator"]
    I --> K["10. history-checker"]
    J --> L["11. verifier"]
    K --> L
    L --> M["12. Return JSON"]
    M --> N["13. Check the answer"]
    N --> O["14. Clean and format"]
    O --> P["15. Send"]
    P --> Q["16. Keep the records"]
    I & J & K & L -. "every tool call" .-> G{"7. Allowed?"}
    G -. "yes" .-> F["6. Read Jenkins and GitHub"]

    classDef jenkins fill:#B42318,stroke:#B42318,color:#FFFFFF
    classDef harness fill:#1D4ED8,stroke:#1D4ED8,color:#FFFFFF
    classDef hooks fill:#B45309,stroke:#B45309,color:#FFFFFF
    classDef mcp fill:#15803D,stroke:#15803D,color:#FFFFFF
    classDef agent fill:#6D28D9,stroke:#6D28D9,color:#FFFFFF
    classDef notifier fill:#FACC15,stroke:#CA8A04,color:#111827
    class A,B,Q jenkins
    class C,D,E,N harness
    class G hooks
    class F mcp
    class H,I,J,K,L,M agent
    class O,P notifier
```

## The steps at a glance

| Step | Layer | What happens | Where |
| - | - | - | - |
| [1](#step-1-a-job-fails-and-asks-for-a-triage) | 🟥 Jenkins | A job fails and asks for a triage | `vars/triageFailure.groovy` |
| [2](#step-2-the-triage-job-starts) | 🟥 Jenkins | The triage job starts on its own node | `Jenkinsfile` |
| [3](#step-3-check-the-request) | 🟦 Harness | Check the kill switch and the parameters | `triage/context.py` |
| [4](#step-4-skip-repeats) | 🟦 Harness | Stop if this failure was already reported | `triage/dedupe.py` |
| [5](#step-5-start-the-agent-locked-down) | 🟦 Harness | Start Claude Code with strict limits | `triage/run.py` |
| [6](#step-6-connect-to-jenkins-and-github) | 🟩 MCP | Give the agent read access to Jenkins and GitHub | `config/mcp.json` |
| [7](#step-7-check-and-log-every-tool-call) | 🟧 Hooks | Check and log every tool call | `.claude/hooks/` |
| [8](#step-8-follow-the-playbook) | 🟪 Agent | The main agent follows the playbook | `SKILL.md` |
| [9](#step-9-find-the-first-real-error) | 🟪 Agent | log-analyst finds the first real error | `log-analyst.md` |
| [10](#step-10-look-at-changes-and-history-together) | 🟪 Agent | Two subagents check the changes and the history | `change-investigator.md`, `history-checker.md` |
| [11](#step-11-try-to-prove-it-wrong) | 🟪 Agent | verifier tries to disprove the conclusion | `verifier.md` |
| [12](#step-12-return-the-answer-as-json) | 🟪 Agent | Return the answer in a fixed format | `config/output.schema.json` |
| [13](#step-13-check-the-answer) | 🟦 Harness | Reject guesses and unsafe links | `triage/report.py` |
| [14](#step-14-clean-and-format-the-message) | 🟨 Notifier | Remove secrets and build each message | `triage/notify/` |
| [15](#step-15-send-it) | 🟨 Notifier | Send to each platform, with retries | `triage/notify/adapters/` |
| [16](#step-16-keep-the-records) | 🟥 Jenkins | Keep the result and the audit log | `Jenkinsfile` |

Steps 6 and 7 are not a moment in time. They are in use the whole time that steps 8 to 12 run.

## Every step

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Step 1: A job fails and asks for a triage

The failing job calls `triageFailure()` from `post { failure }`. That starts the triage job and moves on.

- **Sends:** job name, build number, repo and commit
- **Files:** `vars/triageFailure.groovy`
- **If it goes wrong:** the error is logged and the failing build's result does not change. The triage job can't trigger itself

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Step 2: The triage job starts

Jenkins runs the triage job on a node with the `triage` label and installs the one Python package it needs.

- **Holds:** the credentials. Each stage gets only the ones it needs
- **Files:** `Jenkinsfile`, `requirements.txt`
- **If it goes wrong:** it refuses to run on the controller. The number of executors on the node caps how many run at once

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Step 3: Check the request

`triage/run.py` reads the kill switch, then checks every parameter. Quotes, newlines and shell characters in a job name are refused, so they never reach the prompt.

- **Produces:** the build link, made from `JENKINS_URL`. The agent can't change it
- **Files:** `triage/run.py`, `triage/context.py`
- **If it goes wrong:** the channel gets "Triage failed"

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Step 4: Skip repeats

It reads the log, finds the first error and removes whatever changes between runs, such as times and hashes. If the same job reported the same error in the last 24 hours, it stops here. Claude has not started, so a repeat costs nothing.

- **Files:** `triage/dedupe.py`
- **If it goes wrong:** the triage goes ahead, because a duplicate beats a missed failure

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Step 5: Start the agent, locked down

It runs `claude -p "/triage-build ..."` from this repo, never from the failing repo.

| Limit | How |
| - | - |
| Only approved tools | `--permission-mode dontAsk`, `--tools`, `--allowedTools` |
| Only our two MCP servers | `--strict-mcp-config` |
| Turns, cost and time | `--max-turns`, `--max-budget-usd` and a hard timeout |
| Only the environment variables it needs | It never gets a webhook |
| A tested version only | Any other Claude Code version is refused |

- **Files:** `triage/run.py`, `config/triage.json`, `config/claude-settings.json`
- **If it goes wrong:** the agent and everything it started are killed, and the channel gets "Triage failed"

<img src="docs/images/mcp.svg" alt="Layer: MCP" width="100%" height="36">

### Step 6: Connect to Jenkins and GitHub

MCP servers turn Jenkins and GitHub into tools the agent can call, such as `searchBuildLog` and `get_commit`.

| Server | Runs as | Read-only because |
| - | - | - |
| `jenkins` | The MCP Server plugin in Jenkins | Its Jenkins user can only read |
| `github` | A Docker container on the node | Its token can only read, and the server starts with `--read-only` |

- **Files:** `config/mcp.json`
- **If it goes wrong:** a missing variable stops the run. If the agent never managed to read Jenkins, step 13 rejects its answer

<img src="docs/images/hooks.svg" alt="Layer: Hooks" width="100%" height="36">

### Step 7: Check and log every tool call

Claude Code calls these two scripts around every tool call, whichever agent made it.

| Hook | When | What it does |
| - | - | - |
| `.claude/hooks/allowlist.py` | Before | Refuses any tool that is not on that agent's list |
| `.claude/hooks/audit.py` | After | Writes the time, agent, tool and arguments to the audit log, without secrets. Also saves what the tool returned, for step 13 |

- **Files:** the two above, `config/allowed_tools.json`, `config/claude-settings.json`
- **If it goes wrong:** a hook that crashes or hangs **blocks** the call

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Step 8: Follow the playbook

The main agent loads the `triage-build` skill, which says who to ask and in what order. It leaves the heavy reading to the subagents.

- **Can use:** `Read`, `Skill`, `Agent` and Jenkins `getBuild`
- **Files:** `.claude/skills/triage-build/SKILL.md`, `CLAUDE.md`
- **If it goes wrong:** if a subagent fails, it carries on, lowers its confidence and says what was not checked

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Step 9: Find the first real error

**log-analyst** searches the log and reads small pages around each match. It wants the first real error, because later ones are usually fallout.

- **Returns:** the error, its location and a short excerpt
- **Can use:** Jenkins build, log search, log pages and test results
- **Files:** `.claude/agents/log-analyst.md`

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Step 10: Look at changes and history together

Two subagents run at the same time, both starting from the error in step 9.

| Subagent | Question | Can use |
| - | - | - |
| **change-investigator** | Did a change since the last passing build cause this? | Jenkins builds and change sets; GitHub commits, PRs and files |
| **history-checker** | Has this happened before, and on the same commit? | Jenkins builds and their commits, log search, test and flaky results |

- **Files:** `.claude/agents/change-investigator.md`, `.claude/agents/history-checker.md`

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Step 11: Try to prove it wrong

**verifier** gets the conclusion and the evidence, but not how sure the main agent is. It checks that each excerpt exists and looks for a better explanation.

- **Returns:** a verdict, and high, medium or low confidence
- **Can use:** Jenkins builds and their commits, log search and log pages; GitHub commits and PRs
- **Files:** `.claude/agents/verifier.md`

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Step 12: Return the answer as JSON

The main agent returns a category, root cause, confidence, evidence, likely related PRs and a next step. "Unknown" is a valid answer.

- **Files:** `config/output.schema.json`
- **The agent stops here.** It can't post anything, and is never told which chat platform is used

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Step 13: Check the answer

The harness treats the answer as untrusted. It is rejected if:

- it doesn't match the format
- it names a cause without evidence the agent really read
- the audit log shows the agent never read Jenkins

Every excerpt is compared with what Jenkins and GitHub returned during the run. A line that none of them returned is removed, so the agent can't pass off its own words as evidence.

Links outside your Jenkins and your GitHub owner are removed, so a log line can't plant one.

- **Files:** `triage/report.py`, `triage/evidence.py`, `triage/run.py`
- **If it goes wrong:** the channel gets "Triage failed" with the build link

<img src="docs/images/notifier.svg" alt="Layer: Notifier" width="100%" height="36">

### Step 14: Clean and format the message

This is a new process with its own credentials. It checks the answer again, removes secrets and breaks mentions such as `@everyone`. Then it builds the same fields in the same order for each platform.

If a message is too long, evidence is shortened first. The root cause and the build link are never cut.

- **Files:** `triage/notify/__main__.py`, `triage/notify/message.py`, `triage/redact.py`

<img src="docs/images/notifier.svg" alt="Layer: Notifier" width="100%" height="36">

### Step 15: Send it

| Platform | File | Counts as sent |
| - | - | - |
| Teams | `triage/notify/adapters/teams.py` | 200 or 202 |
| Slack | `triage/notify/adapters/slack.py` | 200 with `ok` |
| Discord | `triage/notify/adapters/discord.py` | 200 or 204 |

- **Files:** the three above, and `triage/notify/base.py` for retries
- **If it goes wrong:** temporary failures are retried up to 4 times. One broken platform never stops the others

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Step 16: Keep the records

Jenkins saves `result.json` and `audit.jsonl` with the triage build. If no platform took the message, the failure is forgotten, so the next one is triaged again.

- **Files:** `Jenkinsfile`

## Setup

Do these in order. Each one says which layer it sets up.

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Setup 1: Plugins and node

- Jenkins 2.541.3 or later, with the **MCP Server**, Pipeline, Git and Credentials Binding plugins.
- A node labelled `triage`, never the controller, with Python 3.10+, Docker, and Claude Code 2.1.352 on the `PATH`.
- One executor for each triage you want to run at once.
- Network access from the node to Jenkins, GitHub, the Claude API and your webhooks.

<img src="docs/images/mcp.svg" alt="Layer: MCP" width="100%" height="36">

### Setup 2: Read-only accounts

> [!IMPORTANT]
> This step is what makes a configuration mistake harmless. A Jenkins API token can do everything its user can, and the MCP plugin offers tools that start and cancel builds.

- **Jenkins:** create a separate user with only **Overall/Read**, **Job/Read** and **View/Read**.
- **GitHub:** create a fine-grained token for only the repos in scope, with read-only **Contents**, **Pull requests** and **Metadata**.

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Setup 3: Credentials

| ID | Kind | Value | Used by |
| - | - | - | - |
| `triage-jenkins-reader` | Username with password | The read-only user and its API token | 🟦 Harness, 🟩 MCP |
| `triage-github-reader` | Secret text | The read-only GitHub token | 🟩 MCP |
| `triage-claude` | Secret text | Claude API key or subscription token | 🟪 Agent |
| `triage-teams-webhook` | Secret text | Teams Workflows webhook URL. Needs a work or school account | 🟨 Notifier |
| `triage-slack-webhook` | Secret text | Slack incoming webhook URL | 🟨 Notifier |
| `triage-discord-webhook` | Secret text | Discord webhook URL | 🟨 Notifier |

> [!TIP]
> Use an API key for a shared Jenkins. With a subscription token, triage stops working whenever that person's plan limit runs out, and the channel gets "Triage failed" until it resets.

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Setup 4: Global variables

| Name | Value |
| - | - |
| `GITHUB_MCP_IMAGE` | **Required.** `ghcr.io/github/github-mcp-server@sha256:...`. To get the digest, pull a release and run `docker image inspect --format '{{index .RepoDigests 0}}' <image>` |
| `TRIAGE_ENABLED` | `false` stops all triage. This is the kill switch |
| `TRIAGE_CLAUDE_AUTH` | `CLAUDE_CODE_OAUTH_TOKEN` if you use a subscription. Default `ANTHROPIC_API_KEY` |
| `TRIAGE_JOB_PATH` | Only if the triage job is not called `jenkins-triage` |
| `TRIAGE_AGENT_LABEL` | Only if the node label is not `triage` |
| `TRIAGE_TARGETS` | Only to use fewer platforms on this Jenkins, such as `slack-ci,discord-ci`. Without it, every target in `config/triage.json` is used |
| `TRIAGE_MCP_CONFIG` | Only to use another MCP file than `config/mcp.json` |
| `TRIAGE_STATE_DIR` | Only to move the dedupe file from `~/.jenkins-triage` |
| `GITHUB_HOST` | Only for GitHub Enterprise Server. Also change `github_url` in `config/triage.json` |

<img src="docs/images/notifier.svg" alt="Layer: Notifier" width="100%" height="36">

### Setup 5: Channels

In `config/triage.json`, remove any platform you don't use from both `targets` and `default`. To send some jobs elsewhere, add a route. The first match wins:

```json
"routes": [
  { "jobs": "payments/*", "targets": ["slack-payments"] }
]
```

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Setup 6: What the agent should know

Add your job naming and known flaky tests to `CLAUDE.md`. The agent reads it on every run.

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Setup 7: Jobs

1. Create a Pipeline job called `jenkins-triage` that uses the `Jenkinsfile` in this repo. Press **Build Now** once. That run reports a failure, because it has no build to look at, but it teaches Jenkins the job's parameters. Without it, Jenkins drops them from the first real triage.
2. Add this repo as a shared library called `jenkins-triage`. A folder-level library runs in the Groovy sandbox, which is safer than a global one.
3. Run `jenkins-triage` by hand with `DRY_RUN` ticked, using a build that failed. The messages are saved in `out/payloads`.
4. Add the trigger to a failing job:

```groovy
@Library('jenkins-triage') _

pipeline {
    agent any
    stages { /* ... */ }
    post { failure { triageFailure() } }
}
```

## Try it without Jenkins

<img src="docs/images/evals.svg" alt="Layer: Evals and tests" width="100%" height="36">

**On Windows**, you only need Docker Desktop. In PowerShell, from this folder:

```powershell
powershell -ExecutionPolicy Bypass -File local\setup.ps1
```

`local/setup.ps1` builds a container from `local/Dockerfile`, runs every test, saves your Claude login and triages one recorded failure. The login is kept outside the repo.

| Add this | To |
| - | - |
| `-TestsOnly` | Stop after the free tests |
| `-SkipTests` | Skip the tests, if they already passed |
| `-Cases 01,11` | Triage these recorded failures |
| `-Cases all` | Triage and score all 11 |
| `-NewLogin` | Replace the saved Claude login |

**On Linux or macOS**, you need Python 3.10 or later and Claude Code:

```bash
npm install -g @anthropic-ai/claude-code@2.1.352
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt pytest pyyaml ruff
```

| To do this | Run | Cost |
| - | - | - |
| Run every test | `python3 -m pytest` | Free, no login |
| Triage one recorded failure | `python3 -m evals.run_evals 01` | Uses Claude |
| Triage and score all 11 | `python3 -m evals.run_evals` | Uses Claude |

For the last two, set `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN`, not both. To use a Claude subscription, run `claude setup-token` to get the second one. Runs then count against that person's plan limits.

More in the [evals guide](evals/README.md).

## Try it with a throwaway Jenkins

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

This runs the whole flow on a Windows PC: a real job fails, and a real message arrives. Run `local/setup.ps1` first and commit your changes, because Jenkins only sees commits. Then:

```powershell
powershell -ExecutionPolicy Bypass -File local\jenkins.ps1
```

| Step | What it does |
| - | - |
| 1 | Checks Docker, the GitHub CLI and your commits |
| 2 | Creates a small private repo, `jenkins-triage-demo`, on your GitHub account |
| 3 | Asks for a read-only GitHub token, then which of Slack, Discord and Teams you want, in any mix |
| 4 | Starts Jenkins at `http://127.0.0.1:8090`, for this PC only |
| 5 | Builds the good version, merges a pull request with a bug, and waits for the triage. Uses Claude |

| Add this | To |
| - | - |
| `-NoDemo` | Start Jenkins without running the demo |
| `-NewChannels` | Pick the platforms and enter their webhooks again |
| `-NewSecrets` | The same, and replace the GitHub token too |
| `-Stop` | Stop it and keep its data |
| `-Reset` | Delete it. Your secrets and the demo repo stay |

Any other Jenkins on the PC is left alone. Secrets are saved in `%LOCALAPPDATA%\jenkins-triage\secrets`, outside the repo, and only the Jenkins controller can read them. Links in the messages work only on this PC.

## Changing things

| To change | Layer | Edit |
| - | - | - |
| Model, limits, channels or dedupe time | 🟦 Harness | `config/triage.json`, explained in the [settings guide](config/README.md) |
| What an agent looks for | 🟪 Agent | Its file in `.claude/agents` |
| Which tools an agent may use | 🟧 Hooks | `config/allowed_tools.json` **and** the agent's file |
| The output fields | 🟪 Agent | `config/output.schema.json` and `triage/notify/message.py` |
| Add a chat platform | 🟨 Notifier | Add one file to `triage/notify/adapters/`, then use its name as a target's `type` |
| Claude Code version | 🟦 Harness | `version` in `config/triage.json`, then run the tests. `tests/test_cli.py` proves the hooks still block |

Everything must be documented. `tests/test_docs.py` fails if a class, function, setting or file is not.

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
| `triage/redact.py` | 🟦 Harness | Removes secrets, for the hooks and the notifier |
| `config/triage.json` | 🟦 Harness | Main settings |
| `config/claude-settings.json` | 🟧 Hooks | Turns on the hooks and the refusals |
| `config/allowed_tools.json` | 🟧 Hooks | The tools each agent may use |
| `.claude/hooks/allowlist.py` | 🟧 Hooks | Refuses other tools |
| `.claude/hooks/audit.py` | 🟧 Hooks | Writes the audit log |
| `config/mcp.json` | 🟩 MCP | The two servers |
| `CLAUDE.md` | 🟪 Agent | Rules and background for every run |
| `.claude/skills/triage-build/SKILL.md` | 🟪 Agent | The playbook |
| `.claude/agents/log-analyst.md` | 🟪 Agent | Finds the first real error |
| `.claude/agents/change-investigator.md` | 🟪 Agent | Finds likely related PRs |
| `.claude/agents/history-checker.md` | 🟪 Agent | Spots flaky and infrastructure problems |
| `.claude/agents/verifier.md` | 🟪 Agent | Tries to disprove the conclusion |
| `config/output.schema.json` | 🟪 Agent | The format of the answer |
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
| `local/jenkins/demo.py` | ⬛ Tests | Builds the demo job and shows the triage |
| `local/jenkins/demo-repo/`, `demo-bug/` | ⬛ Tests | The good version of the demo repo, and the bug |
| `tests/` | ⬛ Tests | One file for each part |

## What is not tested yet

- **Accuracy, beyond a first look.** On 2026-12-17 a real model got all 11 recorded failures right, including the prompt injection, at about $0.16 a run. Those cases are synthetic, case 04 was used to improve the instructions, and the recordings have since been made more realistic, so run them again and don't read it as 100%.
- **Your failures.** Replace the 11 synthetic cases with 10 to 20 real ones.
- **More than one live failure.** On 2026-12-17 the [throwaway Jenkins](#try-it-with-a-throwaway-jenkins) ran the demo once. The build failed, the triage named the right PR and cause for about $0.30, and Discord took the message. Large logs, multibranch jobs and busy repos have not been tried.
- **Slack and Teams delivery.** Their messages match the documented limits but have not been posted yet.

Two limits to know about:

- Teams answers "accepted", which does not prove the card was posted. Check the workflow's run history if one is missing.
- The spend cap uses Claude Code's own estimate and can be passed slightly.
