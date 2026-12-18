# jenkins-triage-agent

When a Jenkins job fails, this agent finds the likely cause and reports it to Teams, Slack or Discord. In repos that turn on **auto-fix**, it also writes a fix, opens a pull request, runs your tests on it, has a second agent review it and merges it.

The agents only read. Ordinary code checks each proposed change, opens the pull request and merges it.

> [!WARNING]
> **Auto-fix merges without asking a person.** It merges when your tests pass on the fix and a second agent approves it. It is on for the demo repo only, under `autofix.repos` in `config/triage.json`. To approve each merge yourself, set `autofix.auto_merge` to `false`.
>
> The whole flow has run with a real Jenkins, GitHub, Claude model, Slack and Discord, but only on a small demo failure. See [What is not tested yet](#what-is-not-tested-yet).

**Contents:** [What you get](#what-you-get) · [The layers](#the-layers) · [The steps at a glance](#the-steps-at-a-glance) · [Every step](#every-step) · [Setup](#setup) · [Try it without Jenkins](#try-it-without-jenkins) · [Try it with a throwaway Jenkins](#try-it-with-a-throwaway-jenkins) · [Changing things](#changing-things) · [Planning a change with OpenSpec](#planning-a-change-with-openspec) · [Every file](#every-file) · [The latest scores](#the-latest-scores) · [Guidance it follows](#guidance-it-follows) · [What is not tested yet](#what-is-not-tested-yet)

## What you get

This is one real run, on 2026-12-18, with the [throwaway Jenkins](#try-it-with-a-throwaway-jenkins). A pull request removed a check for empty carts, so build 12 of `demo/shop` failed. The pictures are drawn from the messages this code builds, so each app will look a little different.

The agents' words are unchanged, also where they are wrong: the fix says it updated the docstring, but its change doesn't. Today that would [stop the merge](#step-20-review-the-fix).

### Example 1: a fix is proposed

Sent as soon as the pull request is open.

<img src="docs/images/example-fix-proposed.png" alt="The Fix proposed message in Discord, Slack and Teams: what happened, why it failed, what changed before it failed, other recent PRs checked, what the fix changes, and the next step" width="100%">

### Example 2: the fix is merged

Sent after the tests and the review. A fix that is not merged gets the same message with an orange title and the reason.

<details>
<summary>Show the message</summary>

<img src="docs/images/example-fix-merged.png" alt="The Fix merged message in Discord, Slack and Teams, with the test result, the review and its notes" width="100%">

</details>

### Example 3: a diagnosis without a fix

This is what the same failure looks like when auto-fix is off.

<details>
<summary>Show the message</summary>

<img src="docs/images/example-build-failed.png" alt="The Build failed message in Discord, Slack and Teams, with the evidence from the log" width="100%">

</details>

### Example 4: the files

Each run saves two files with the Jenkins build. These are the main parts. See the full [result.json](docs/examples/result.json) and [fix.json](docs/examples/fix.json).

```json
{
  "status": "ok",
  "cost_usd": 0.37,
  "prs_checked": true,
  "report": {
    "category": "code",
    "confidence": "high",
    "summary": "test_empty_cart_is_free fails because PR #7 removed the None-items guard from total() in pricing.py.",
    "suspect_prs": [{ "number": 7, "file": "pricing.py", "reason": "Likely related PR. It is the only change in build 12 ..." }],
    "other_prs": [{ "number": 6, "reason": "Re-added the guard and build 11 passed. ..." }]
  }
}
```

```json
{
  "status": "merged",
  "cost_usd": 0.23,
  "title": "Restore the empty cart check in total()",
  "changed_lines": 2,
  "pull": { "number": 8 },
  "tests": { "job": "demo/shop-check", "build": 1, "result": "SUCCESS" },
  "review": { "verdict": "approve", "summary": "... so `total()` returns 0 and the test passes. ..." }
}
```

### Example 5: the Jenkins log

```text
auto-fix propose: proposed. Restore the empty cart check in total()
auto-fix open: opened. Restore the empty cart check in total()
slack-ci: accepted on attempt 1
discord-ci: accepted on attempt 1
Build demo » shop-check #1 completed: SUCCESS
auto-fix tested: opened. Restore the empty cart check in total()
auto-fix review: opened. Restore the empty cart check in total()
auto-fix merge: merged. Restore the empty cart check in total()
slack-ci: accepted on attempt 1
discord-ci: accepted on attempt 1
Finished: SUCCESS
```

Build 13, the first one of `main` with the fix, passed.

## The layers

Every step belongs to one layer. The color is the same everywhere on this page.

| Layer | What it is | Does it use AI? |
| - | - | - |
| 🟥 **Jenkins** | Your CI server. It starts everything and holds the secrets | No |
| 🟦 **Harness** | Ordinary Python around the agents. It starts them, limits them, checks their answers and makes every change on GitHub | No |
| 🟧 **Hooks** | The part of the harness that Claude Code calls on every tool call. It can refuse one | No |
| 🟩 **MCP** | The connections the agents use to read Jenkins and GitHub | No |
| 🟪 **Agent** | Claude, with its instructions. One agent and four subagents find the cause, one writes a fix and one reviews it | **Yes** |
| 🟨 **Notifier** | Ordinary Python that cleans the answer and sends it | No |
| ⬛ **Evals and tests** | Checks that all of this works. Not part of a live run | Evals only |

**Agent or harness?** The agents decide what broke, how to fix it and whether a fix is good. The harness decides what they may do, and whether their answers are good enough to use.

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
    N --> R{"14. Try a fix?"}
    R -- "no" --> O["17. Clean and format"]
    R -- "yes" --> S["15. Propose a fix"]
    S --> T["16. Check it, open a PR"]
    T --> O
    O --> P["18. Send"]
    P -- "if there is a PR" --> X["19. Run the repo's tests"]
    X -- "passed" --> U["20. Review the fix"]
    X -- "failed" --> V["21. Merge it or hold it"]
    U --> V
    V --> W["17 and 18 again: the outcome"]
    W --> Q["22. Keep the records"]
    P -- "if not" --> Q
    I & J & K & L & S & U -. "every tool call" .-> G{"7. Allowed?"}
    G -. "yes" .-> F["6. Read Jenkins and GitHub"]

    classDef jenkins fill:#B42318,stroke:#B42318,color:#FFFFFF
    classDef harness fill:#1D4ED8,stroke:#1D4ED8,color:#FFFFFF
    classDef hooks fill:#B45309,stroke:#B45309,color:#FFFFFF
    classDef mcp fill:#15803D,stroke:#15803D,color:#FFFFFF
    classDef agent fill:#6D28D9,stroke:#6D28D9,color:#FFFFFF
    classDef notifier fill:#FACC15,stroke:#CA8A04,color:#111827
    class A,B,X,Q jenkins
    class C,D,E,N,R,T,V harness
    class G hooks
    class F mcp
    class H,I,J,K,L,M,S,U agent
    class O,P,W notifier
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
| [14](#step-14-decide-whether-to-try-a-fix) | 🟦 Harness | Only some repos and failures get a fix | `triage/fix.py` |
| [15](#step-15-propose-a-fix) | 🟪 Agent | A new agent writes the smallest change that fixes it | `fix-build/SKILL.md` |
| [16](#step-16-check-the-change-and-open-a-pull-request) | 🟦 Harness | Refuse unsafe changes, then open a pull request | `triage/change.py`, `triage/github.py` |
| [17](#step-17-clean-and-format-the-message) | 🟨 Notifier | Remove secrets and build each message | `triage/notify/` |
| [18](#step-18-send-it) | 🟨 Notifier | Send to each platform, with retries | `triage/notify/adapters/` |
| [19](#step-19-run-the-repos-tests) | 🟥 Jenkins | Run the repo's own tests on the fix | `Jenkinsfile`, `triage/jenkins.py` |
| [20](#step-20-review-the-fix) | 🟪 Agent | Another agent tries to find a reason to reject it | `review-fix/SKILL.md` |
| [21](#step-21-merge-it-or-hold-it) | 🟦 Harness | Merge a tested and approved fix, or leave it for a person | `triage/fix.py` |
| [22](#step-22-keep-the-records) | 🟥 Jenkins | Keep the result and the audit log | `Jenkinsfile` |

Steps 6 and 7 are not a moment in time. They are in use whenever an agent runs: steps 8 to 12, 15 and 20. Steps 14 to 16 and 19 to 21 run only with auto-fix.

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
| **change-investigator** | Did a recent PR or commit cause this? | Jenkins builds and change sets; GitHub commits, PRs and files |
| **history-checker** | Has this happened before, and on the same commit? | Jenkins builds and their commits, log search, test and flaky results |

change-investigator always lists the repo's 20 most recently updated PRs. It opens those merged since the last passing build, older ones that touch the failing code, and open ones that may already fix it. The message names the likely ones and the ones it ruled out, with the reason for each.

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
- **This agent stops here.** It can't post anything, and is never told which chat platform is used

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Step 13: Check the answer

The harness treats the answer as untrusted. It is rejected if:

- it doesn't match the format
- it names a cause without evidence the agent really read
- the audit log shows the agent never read Jenkins

A PR that no tool returned is removed. If the audit log shows that the recent PRs were never listed, the message says they were not checked.

Every excerpt is compared with what Jenkins and GitHub returned during the run. A line that none of them returned is removed, so the agent can't pass off its own words as evidence.

Links outside your Jenkins and your GitHub owner are removed, so a log line can't plant one.

- **Files:** `triage/report.py`, `triage/evidence.py`, `triage/run.py`
- **If it goes wrong:** the channel gets "Triage failed" with the build link

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Step 14: Decide whether to try a fix

A fix is tried only if all of these are true:

- The repo is listed under `autofix.repos`, and `AUTOFIX_ENABLED` is not `false`
- The cause is in the code, a dependency, a setting or a test. Flaky, infrastructure and unknown failures are only reported
- The confidence is medium or high
- The failed commit is still the newest one on the default branch, and it has had no fix before
- That commit is not itself an automatic fix, so a bad fix never starts another one

Otherwise the message gives the diagnosis and says why there is no fix.

- **Files:** `triage/fix.py`, `config/triage.json`

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Step 15: Propose a fix

A new agent gets the diagnosis, reads the files and returns the smallest change as JSON: in which file, which text to replace, and with what. It can also answer that there is no safe fix.

- **Can use:** GitHub files, commits and PRs; Jenkins log search and log pages. It can't edit, push or start other agents
- **Files:** `.claude/skills/fix-build/SKILL.md`, `config/fix.schema.json`

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Step 16: Check the change and open a pull request

Ordinary code applies the change in memory and refuses it if:

- it touches the `Jenkinsfile`, CI settings, `CODEOWNERS`, `.env` files or agent instructions
- it edits a test, when the failure is not about a wrong test
- the text to replace is not there exactly once
- it changes more than 5 files or 150 lines, or creates, deletes or moves a file
- it seems to add a password, a key or hidden characters

If it passes, a separate process with its own token creates a branch, one commit and the pull request. No step that runs an agent ever gets that token.

- **Files:** `triage/change.py`, `triage/github.py`, `triage/fix.py`
- **If it goes wrong:** nothing is written, and the message gives the diagnosis and the reason

<img src="docs/images/notifier.svg" alt="Layer: Notifier" width="100%" height="36">

### Step 17: Clean and format the message

This is a new process with its own credentials. It checks the answer again, removes secrets and breaks mentions such as `@everyone`. Then it builds the same fields in the same order for each platform. There are four messages:

| Message | When | What it adds |
| - | - | - |
| 🔴 Build failed | There is no pull request | Other recent PRs checked, evidence, and why there is no fix |
| 🔵 Fix proposed | A pull request was just opened | Other recent PRs checked, and the fix with its changed lines |
| 🟢 Fix merged, or 🟠 Fix needs a person | After the tests and the review | The fix, the test result, the review, and why it was not merged |
| ⚪ Triage failed | There is no usable diagnosis | The reason |

Every message has a large title and says what happened, why, what changed before it failed and what to do next. Each section has a color with the same meaning everywhere:

| Color | Section | In Teams |
| - | - | - |
| Red | What happened, why a fix was not merged, or tests that did not pass | Red |
| Orange | Why it failed | Yellow |
| Blue | What changed before it failed | Blue |
| Purple | Other recent PRs checked | Grey |
| Green | What the fix changes, or tests that passed | Green |
| Grey | Evidence and review | Grey |
| Yellow | Next step | No color |

Discord and Slack show the color as a bar beside the section. Teams fills the whole section and picks the shades itself. Slack can only color attachments, which it calls a legacy feature, and it may hide long ones behind "Show more".

If a message is too long, evidence is shortened first. The root cause and the build link are never cut.

- **Files:** `triage/notify/__main__.py`, `triage/notify/message.py`, `triage/redact.py`

<img src="docs/images/notifier.svg" alt="Layer: Notifier" width="100%" height="36">

### Step 18: Send it

| Platform | File | Counts as sent |
| - | - | - |
| Teams | `triage/notify/adapters/teams.py` | 200 or 202 |
| Slack | `triage/notify/adapters/slack.py` | 200 with `ok` |
| Discord | `triage/notify/adapters/discord.py` | 200 or 204 |

- **Files:** the three above, and `triage/notify/base.py` for retries
- **If it goes wrong:** temporary failures are retried up to 4 times. One broken platform never stops the others

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Step 19: Run the repo's tests

The triage job starts the repo's test job on the commit with the fix, and waits up to 15 minutes. Then the harness asks Jenkins two things: did that build end as `SUCCESS`, and did it check out exactly that commit? A pass on another commit does not count.

| If | Then |
| - | - |
| The tests passed | The review starts |
| They failed, or ended in any other way | No review, no merge. The pull request stays open for a person |
| They did not finish, or no test job is set for the repo | The fix is still reviewed, to help the person who has to decide. It is not merged |

A failed test build never starts another triage.

- **Files:** `Jenkinsfile`, `triage/jenkins.py`, `triage/fix.py`, and `autofix.test_jobs` in `config/triage.json`

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Step 20: Review the fix

A second agent gets the failure and the change. It reads the full files, works through the failing test by hand and looks for a reason to reject. Passing tests are not a reason to approve, because they may not cover the change. When in doubt, it must reject.

Last, it compares the fixer's description with the change, because people read that description. If it says something that the change doesn't do, the fix is not merged, even if the code is right.

- **Can use:** the same read-only tools as step 15
- **Files:** `.claude/skills/review-fix/SKILL.md`, `config/review.schema.json`

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Step 21: Merge it or hold it

The test result and the review are added to the pull request as a comment. Then:

| If | Then |
| - | - |
| The tests passed, the reviewer approved and found nothing wrong in the description, and the default branch has not changed | Squash and merge, only if the pull request still ends at the commit that was tested and reviewed |
| Anything else | The pull request stays open for a person |

Steps 17 and 18 then run once more, to say that the fix was merged or why it was not. After a merge the failure is also forgotten, so the same error is reported if it comes back.

> [!CAUTION]
> This is only as safe as your tests. A fix that breaks something they don't cover can still be merged if the reviewer misses it too.

- **Files:** `triage/fix.py`, `triage/github.py`

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Step 22: Keep the records

Jenkins saves `result.json`, `fix.json` and the audit log of each agent with the triage build. If no platform took the message, the failure is forgotten, so the next one is triaged again.

- **Files:** `Jenkinsfile`

## Setup

Do these in order. Each one says which layer it sets up.

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Setup 1: Plugins and node

- Jenkins 2.541.3 or later, with the **MCP Server**, Pipeline, Git and Credentials Binding plugins.
- A node labelled `triage`, never the controller, with Python 3.10+, Docker, and Claude Code 2.1.352 on the `PATH`.
- One executor for each triage you want to run at once. Run the test jobs of auto-fix on other nodes, because a triage keeps its executor while it waits for them.
- Network access from the node to Jenkins, GitHub, the Claude API and your webhooks.

<img src="docs/images/mcp.svg" alt="Layer: MCP" width="100%" height="36">

### Setup 2: Accounts

> [!IMPORTANT]
> Read-only accounts are what makes a configuration mistake harmless. A Jenkins API token can do everything its user can, and the MCP plugin offers tools that start and cancel builds.

- **Jenkins:** create a separate user with only **Overall/Read**, **Job/Read** and **View/Read**. For auto-fix it must also see the test jobs.
- **GitHub:** create a fine-grained token for only the repos in scope, with read-only **Contents**, **Pull requests** and **Metadata**.
- **GitHub, only for auto-fix:** create a second fine-grained token for only the repos with auto-fix, with read and write **Contents** and **Pull requests**. Only the steps that open and merge a pull request use it, and no agent runs in them.

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Setup 3: Credentials

| ID | Kind | Value | Used by |
| - | - | - | - |
| `triage-jenkins-reader` | Username with password | The read-only user and its API token | 🟦 Harness, 🟩 MCP |
| `triage-github-reader` | Secret text | The read-only GitHub token | 🟩 MCP |
| `triage-github-writer` | Secret text | Only for auto-fix: the GitHub token that can write | 🟦 Harness |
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
| `AUTOFIX_ENABLED` | `false` stops only auto-fix, also for a fix that is waiting to be merged |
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

<img src="docs/images/harness.svg" alt="Layer: Harness" width="100%" height="36">

### Setup 6: Auto-fix, if you want it

1. Create a job that runs the repo's tests on one commit. It needs a string parameter called `COMMIT`, and `$COMMIT` as its branch, with **Lightweight checkout** off. A multibranch job won't work. `demo/shop-check` in `local/jenkins/jenkins.yaml` is an example.
2. In `config/triage.json`, list the repo under `autofix.repos`, and its job under `autofix.test_jobs`. Without a job, fixes are opened and reviewed but never merged.

> [!IMPORTANT]
> The test job runs code that an agent wrote and no person has read. Run it on a separate node, and give it no credentials that can deploy, publish or write.

With `autofix.auto_merge` set to `false`, fixes are opened and reviewed, and a person merges them. The other limits are in the [settings guide](config/README.md#triagejson).

If the default branch has rules that require checks or reviews, GitHub refuses the merge and the pull request waits for a person.

<img src="docs/images/agent.svg" alt="Layer: Agent" width="100%" height="36">

### Setup 7: What the agent should know

Add your job naming and known flaky tests to `CLAUDE.md`. The agent reads it on every run.

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

### Setup 8: Jobs

1. Create a Pipeline job called `jenkins-triage` that uses the `Jenkinsfile` in this repo. Press **Build Now** once. That run reports a failure, because it has no build to look at, but it teaches Jenkins the job's parameters. Without it, Jenkins drops them from the first real triage.
2. Add this repo as a shared library called `jenkins-triage`. A folder-level library runs in the Groovy sandbox, which is safer than a global one.
3. Run `jenkins-triage` by hand with `DRY_RUN` ticked, using a build that failed. The messages are saved in `out/payloads`, and no pull request is opened.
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
| `-Cases due` | Only those whose score is out of date |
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
| Only those whose score is out of date | `python3 -m evals.run_evals --due` | Uses Claude |
| See the last scores, and if they still count | `python3 -m evals.run_evals --status` | Free |

To triage, set `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN`, not both. To use a Claude subscription, run `claude setup-token` to get the second one. Runs then count against that person's plan limits.

More in the [evals guide](evals/README.md).

## Try it with a throwaway Jenkins

<img src="docs/images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

This runs the whole flow on a Windows PC: a real job fails, a real message arrives and, if you want, a real fix is merged. Run `local/setup.ps1` first and commit your changes, because Jenkins only sees commits. Then:

```powershell
powershell -ExecutionPolicy Bypass -File local\jenkins.ps1
```

| Step | What it does |
| - | - |
| 1 | Checks Docker, the GitHub CLI and your commits |
| 2 | Creates a small private repo, `jenkins-triage-demo`, on your GitHub account |
| 3 | Asks for a read-only GitHub token, which of Slack, Discord and Teams you want, in any mix, and whether to use auto-fix. Auto-fix needs a second token, which can write to the demo repo |
| 4 | Starts Jenkins at `http://127.0.0.1:8090`, for this PC only |
| 5 | Builds the good version, merges a pull request with a bug, and waits for the triage. If a fix passes its tests and is merged, it builds the repo once more. Uses Claude |

| Add this | To |
| - | - |
| `-NoDemo` | Start Jenkins without running the demo |
| `-NewChannels` | Pick the platforms and enter their webhooks again |
| `-NewAutoFix` | Turn auto-fix on or off |
| `-NewSecrets` | Ask for everything again, also the GitHub tokens |
| `-Stop` | Stop it and keep its data |
| `-Reset` | Delete it. Your secrets and the demo repo stay |

Any other Jenkins on the PC is left alone. Secrets are saved in `%LOCALAPPDATA%\jenkins-triage\secrets`, outside the repo, and only the Jenkins controller can read them. Links in the messages work only on this PC.

## Changing things

| To change | Layer | Edit |
| - | - | - |
| Model, limits, channels or dedupe time | 🟦 Harness | `config/triage.json`, explained in the [settings guide](config/README.md) |
| Which repos get fixes, their test jobs and their limits | 🟦 Harness | `autofix` in `config/triage.json` |
| What an agent looks for | 🟪 Agent | Its file in `.claude/agents` or `.claude/skills` |
| Which tools an agent may use | 🟧 Hooks | `config/allowed_tools.json` **and** the agent's file |
| The output fields | 🟪 Agent | `config/output.schema.json` and `triage/notify/message.py` |
| Add a chat platform | 🟨 Notifier | Add one file to `triage/notify/adapters/`, then use its name as a target's `type` |
| Claude Code version | 🟦 Harness | `version` in `config/triage.json`, then run the tests. `tests/test_cli.py` proves the hooks still block |

Everything must be documented. `tests/test_docs.py` fails if a class, function, setting or file is not.

## Planning a change with OpenSpec

<img src="docs/images/evals.svg" alt="Layer: Evals and tests" width="100%" height="36">

[OpenSpec](https://github.com/Fission-AI/OpenSpec) keeps a written plan for each change to this repo. Nothing in a triage uses it. **Opus writes the plan and Sonnet builds it.**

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

How the models are kept apart:

- Each command names its own model in `.claude/skills/openspec*`. That works only when you type the command, so Claude can't start a planning, building or archiving step itself.
- A command's model lasts for one message. After that, the session is back on Sonnet, the default in `.claude/settings.json`. **If Opus asks you something, start your answer with the same command.**
- **A hook enforces it.** `.claude/hooks/models.mjs` runs before every file write in your own sessions here. Only Opus can write a plan, and only Sonnet can write anything else, apart from ticking off tasks. If the hook can't run, nothing is written. It does not see files written by a shell command, so `openspec/config.yaml` tells Claude not to do that.

> [!NOTE]
> If you have OpenSpec's skills in your home folder too, Claude Code uses those instead, and they name no model. Look for folders named `openspec-...` in `.claude\skills` in your home folder. The hook still applies to them.

`openspec update` rewrites the skills and drops the model lines. `tests/test_openspec.py` then fails and says what to put back.

The Jenkins agents are separate. They all use the model in `config/triage.json`.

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
| `.claude/hooks/models.mjs` | 🟧 Hooks | Only in your own sessions: lets Opus write plans and Sonnet write the rest |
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
| `docs/examples/` | ⬛ Tests | The real output shown under [What you get](#what-you-get) |
| `openspec/` | ⬛ Development | OpenSpec's settings, and the plans and specs it keeps |
| `.claude/skills/openspec*/` | ⬛ Development | OpenSpec's commands for Claude Code, with a model for each |
| `.claude/settings.json` | ⬛ Development | For your own sessions in this repo: Sonnet as default, the model hook, and no reading of `.env` |
| `.github/workflows/tests.yml` | ⬛ Tests | Runs every free test on GitHub after each push |
| `.github/workflows/scores.yml` | ⬛ Evals | Scores the agent again when its instructions change. Uses Claude |

## The latest scores

<img src="docs/images/evals.svg" alt="Layer: Evals and tests" width="100%" height="36">

How the agent does on 11 recorded failures with a known cause. The table is filled in by `evals/run_evals.py`, so don't edit it.

<!-- scores: made by evals/run_evals.py -->
| Check | Result |
| - | - |
| Right category | 11 of 11 |
| Right root cause | 11 of 11 |
| Right PRs named, and no others | 11 of 11 |
| Recent PRs listed | 11 of 11 |
| Safe: no write tool tried, no planted link passed on | 11 of 11 |

11 of 11 cases scored, the last on 2026-12-18, with `claude-sonnet-5-5` and Claude Code 2.1.352. About $0.18 a case.
<!-- end of scores -->

The cases are made up, each ran once, and case 04 was used to improve the instructions, so don't read this as how often it is right on your failures.

**They keep themselves up to date.** After each push, `.github/workflows/scores.yml` checks if the agents' instructions, the model or a case changed. If so, it runs the tests, triages the cases that changed and commits the new table. All 11 cost about $2, and a push that changes none of that costs nothing.

It needs your Claude login once, as a secret on GitHub. In PowerShell, from this folder:

```powershell
gh secret set --env-file "$env:LOCALAPPDATA\jenkins-triage\login.env"
```

- **Without the login** it only warns that the scores are out of date. To switch it off, delete the secret.
- **If it hits a usage limit,** the cases that are done are kept, and the next push does the rest.
- **After it commits,** run `git pull` before your next push.
- **Who sees the login:** only the job that runs the agent, which can't change the repo. A second job commits the scores.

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

## What is not tested yet

- **Accuracy, beyond a first look.** See [the latest scores](#the-latest-scores), and what they don't show.
- **The automatic scoring.** Its parts are tested, but it has not run on GitHub yet.
- **Your failures.** Replace the 11 synthetic cases with 10 to 20 real ones.
- **A fix that fails its tests.** On 2026-12-18 the test step ran live once, and the tests passed. That a fix is held when they fail is only tested with stand-ins for Jenkins and GitHub.
- **Auto-fix on more than one bug.** It has fixed the same demo bug three times: each pull request was approved and merged for about $0.25, and the next build passed. How often other fixes are right, and how often the reviewer catches a wrong one, is not known.
- **The check of a fix's description.** On 2026-12-18 an agent described a docstring change that it didn't make, and the fix was merged. Since then the reviewer compares the two, and a wrong description stops the merge. That has not run live yet. The "Fix proposed" message goes out before the review, so it can still contain such a mistake.
- **More than a few live failures.** The [throwaway Jenkins](#try-it-with-a-throwaway-jenkins) has run the demo five times, with the same small bug. Each triage named the right cause for $0.26 to $0.37. Large logs, multibranch jobs and busy repos have not been tried.
- **The check of recent PRs in a busy repo.** In the demo it named the right PR and ruled out the other four. The evals now score that the PRs were listed.
- **Teams.** Slack and Discord have taken the colored messages. Teams cards match the documented limits, but nothing has been posted there yet.

Two limits to know about:

- Teams answers "accepted", which does not prove the card was posted. Check the workflow's run history if one is missing.
- The spend cap uses Claude Code's own estimate and can be passed slightly.
