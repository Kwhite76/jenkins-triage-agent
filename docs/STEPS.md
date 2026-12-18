# Every step

[Back to the README](../README.md)

What happens from a failed build to a merged fix, and which layer does it. The [layers](../README.md#the-layers) have the same colors everywhere.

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

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

## Step 1: A job fails and asks for a triage

The failing job calls `triageFailure()` from `post { failure }`. That starts the triage job and moves on.

- **Sends:** job name, build number, repo and commit
- **Files:** `vars/triageFailure.groovy`
- **If it goes wrong:** the error is logged and the failing build's result does not change. The triage job can't trigger itself

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

## Step 2: The triage job starts

Jenkins runs the triage job on a node with the `triage` label and installs the one Python package it needs.

- **Holds:** the credentials. Each stage gets only the ones it needs
- **Files:** `Jenkinsfile`, `requirements.txt`
- **If it goes wrong:** it refuses to run on the controller. The number of executors on the node caps how many run at once

<img src="images/harness.svg" alt="Layer: Harness" width="100%" height="36">

## Step 3: Check the request

`triage/run.py` reads the kill switch, then checks every parameter. Quotes, newlines and shell characters in a job name are refused, so they never reach the prompt.

- **Produces:** the build link, made from `JENKINS_URL`. The agent can't change it
- **Files:** `triage/run.py`, `triage/context.py`
- **If it goes wrong:** the channel gets "Triage failed"

<img src="images/harness.svg" alt="Layer: Harness" width="100%" height="36">

## Step 4: Skip repeats

It reads the log, finds the first error and removes whatever changes between runs, such as times and hashes. If the same job reported the same error in the last 24 hours, it stops here. Claude has not started, so a repeat costs nothing.

- **Files:** `triage/dedupe.py`
- **If it goes wrong:** the triage goes ahead, because a duplicate beats a missed failure

<img src="images/harness.svg" alt="Layer: Harness" width="100%" height="36">

## Step 5: Start the agent, locked down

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

<img src="images/mcp.svg" alt="Layer: MCP" width="100%" height="36">

## Step 6: Connect to Jenkins and GitHub

MCP servers turn Jenkins and GitHub into tools the agent can call, such as `searchBuildLog` and `get_commit`.

| Server | Runs as | Read-only because |
| - | - | - |
| `jenkins` | The MCP Server plugin in Jenkins | Its Jenkins user can only read |
| `github` | A Docker container on the node | Its token can only read, and the server starts with `--read-only` |

- **Files:** `config/mcp.json`
- **If it goes wrong:** a missing variable stops the run. If the agent never managed to read Jenkins, step 13 rejects its answer

<img src="images/hooks.svg" alt="Layer: Hooks" width="100%" height="36">

## Step 7: Check and log every tool call

Claude Code calls these two scripts around every tool call, whichever agent made it.

| Hook | When | What it does |
| - | - | - |
| `.claude/hooks/allowlist.py` | Before | Refuses any tool that is not on that agent's list |
| `.claude/hooks/audit.py` | After | Writes the time, agent, tool and arguments to the audit log, without secrets. Also saves what the tool returned, for step 13 |

- **Files:** the two above, `config/allowed_tools.json`, `config/claude-settings.json`
- **If it goes wrong:** a hook that crashes or hangs **blocks** the call

<img src="images/agent.svg" alt="Layer: Agent" width="100%" height="36">

## Step 8: Follow the playbook

The main agent loads the `triage-build` skill, which says who to ask and in what order. It leaves the heavy reading to the subagents.

- **Can use:** `Read`, `Skill`, `Agent` and Jenkins `getBuild`
- **Files:** `.claude/skills/triage-build/SKILL.md`, `CLAUDE.md`
- **If it goes wrong:** if a subagent fails, it carries on, lowers its confidence and says what was not checked

<img src="images/agent.svg" alt="Layer: Agent" width="100%" height="36">

## Step 9: Find the first real error

**log-analyst** searches the log and reads small pages around each match. It wants the first real error, because later ones are usually fallout.

- **Returns:** the error, its location and a short excerpt
- **Can use:** Jenkins build, log search, log pages and test results
- **Files:** `.claude/agents/log-analyst.md`

<img src="images/agent.svg" alt="Layer: Agent" width="100%" height="36">

## Step 10: Look at changes and history together

Two subagents run at the same time, both starting from the error in step 9.

| Subagent | Question | Can use |
| - | - | - |
| **change-investigator** | Did a recent PR or commit cause this? | Jenkins builds and change sets; GitHub commits, PRs and files |
| **history-checker** | Has this happened before, and on the same commit? | Jenkins builds and their commits, log search, test and flaky results |

change-investigator always lists the repo's 20 most recently updated PRs. It opens those merged since the last passing build, older ones that touch the failing code, and open ones that may already fix it. The message names the likely ones and the ones it ruled out, with the reason for each.

- **Files:** `.claude/agents/change-investigator.md`, `.claude/agents/history-checker.md`

<img src="images/agent.svg" alt="Layer: Agent" width="100%" height="36">

## Step 11: Try to prove it wrong

**verifier** gets the conclusion and the evidence, but not how sure the main agent is. It checks that each excerpt exists and looks for a better explanation.

- **Returns:** a verdict, and high, medium or low confidence
- **Can use:** Jenkins builds and their commits, log search and log pages; GitHub commits and PRs
- **Files:** `.claude/agents/verifier.md`

<img src="images/agent.svg" alt="Layer: Agent" width="100%" height="36">

## Step 12: Return the answer as JSON

The main agent returns a category, root cause, confidence, evidence, likely related PRs and a next step. "Unknown" is a valid answer.

- **Files:** `config/output.schema.json`
- **This agent stops here.** It can't post anything, and is never told which chat platform is used

<img src="images/harness.svg" alt="Layer: Harness" width="100%" height="36">

## Step 13: Check the answer

The harness treats the answer as untrusted. It is rejected if:

- it doesn't match the format
- it names a cause without evidence the agent really read
- the audit log shows the agent never read Jenkins

A PR that no tool returned is removed. If the audit log shows that the recent PRs were never listed, the message says they were not checked.

Every excerpt is compared with what Jenkins and GitHub returned during the run. A line that none of them returned is removed, so the agent can't pass off its own words as evidence.

Links outside your Jenkins and your GitHub owner are removed, so a log line can't plant one.

- **Files:** `triage/report.py`, `triage/evidence.py`, `triage/run.py`
- **If it goes wrong:** the channel gets "Triage failed" with the build link

<img src="images/harness.svg" alt="Layer: Harness" width="100%" height="36">

## Step 14: Decide whether to try a fix

A fix is tried only if all of these are true:

- The repo is listed under `autofix.repos`, and `AUTOFIX_ENABLED` is not `false`
- The cause is in the code, a dependency, a setting or a test. Flaky, infrastructure and unknown failures are only reported
- The confidence is medium or high
- The failed commit is still the newest one on the default branch, and it has had no fix before
- That commit is not itself an automatic fix, so a bad fix never starts another one

Otherwise the message gives the diagnosis and says why there is no fix.

- **Files:** `triage/fix.py`, `config/triage.json`

<img src="images/agent.svg" alt="Layer: Agent" width="100%" height="36">

## Step 15: Propose a fix

A new agent gets the diagnosis, reads the files and returns the smallest change as JSON: in which file, which text to replace, and with what. It can also answer that there is no safe fix.

- **Can use:** GitHub files, commits and PRs; Jenkins log search and log pages. It can't edit, push or start other agents
- **Files:** `.claude/skills/fix-build/SKILL.md`, `config/fix.schema.json`

<img src="images/harness.svg" alt="Layer: Harness" width="100%" height="36">

## Step 16: Check the change and open a pull request

Ordinary code applies the change in memory and refuses it if:

- it touches the `Jenkinsfile`, CI settings, `CODEOWNERS`, `.env` files or agent instructions
- it edits a test, when the failure is not about a wrong test
- the text to replace is not there exactly once
- it changes more than 5 files or 150 lines, or creates, deletes or moves a file
- it seems to add a password, a key or hidden characters

If it passes, a separate process with its own token creates a branch, one commit and the pull request. No step that runs an agent ever gets that token.

- **Files:** `triage/change.py`, `triage/github.py`, `triage/fix.py`
- **If it goes wrong:** nothing is written, and the message gives the diagnosis and the reason

<img src="images/notifier.svg" alt="Layer: Notifier" width="100%" height="36">

## Step 17: Clean and format the message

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

<img src="images/notifier.svg" alt="Layer: Notifier" width="100%" height="36">

## Step 18: Send it

| Platform | File | Counts as sent |
| - | - | - |
| Teams | `triage/notify/adapters/teams.py` | 200 or 202 |
| Slack | `triage/notify/adapters/slack.py` | 200 with `ok` |
| Discord | `triage/notify/adapters/discord.py` | 200 or 204 |

- **Files:** the three above, and `triage/notify/base.py` for retries
- **If it goes wrong:** temporary failures are retried up to 4 times. One broken platform never stops the others

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

## Step 19: Run the repo's tests

The triage job starts the repo's test job on the commit with the fix, and waits up to 15 minutes. Then the harness asks Jenkins two things: did that build end as `SUCCESS`, and did it check out exactly that commit? A pass on another commit does not count.

| If | Then |
| - | - |
| The tests passed | The review starts |
| They failed, or ended in any other way | No review, no merge. The pull request stays open for a person |
| They did not finish, or no test job is set for the repo | The fix is still reviewed, to help the person who has to decide. It is not merged |

A failed test build never starts another triage.

- **Files:** `Jenkinsfile`, `triage/jenkins.py`, `triage/fix.py`, and `autofix.test_jobs` in `config/triage.json`

<img src="images/agent.svg" alt="Layer: Agent" width="100%" height="36">

## Step 20: Review the fix

A second agent gets the failure and the change. It reads the full files, works through the failing test by hand and looks for a reason to reject. Passing tests are not a reason to approve, because they may not cover the change. When in doubt, it must reject.

Last, it compares the fixer's description with the change, because people read that description. If it says something that the change doesn't do, the fix is not merged, even if the code is right.

- **Can use:** the same read-only tools as step 15
- **Files:** `.claude/skills/review-fix/SKILL.md`, `config/review.schema.json`

<img src="images/harness.svg" alt="Layer: Harness" width="100%" height="36">

## Step 21: Merge it or hold it

The test result and the review are added to the pull request as a comment. Then:

| If | Then |
| - | - |
| The tests passed, the reviewer approved and found nothing wrong in the description, and the default branch has not changed | Squash and merge, only if the pull request still ends at the commit that was tested and reviewed |
| Anything else | The pull request stays open for a person |

Steps 17 and 18 then run once more, to say that the fix was merged or why it was not. After a merge the failure is also forgotten, so the same error is reported if it comes back.

> [!CAUTION]
> This is only as safe as your tests. A fix that breaks something they don't cover can still be merged if the reviewer misses it too.

- **Files:** `triage/fix.py`, `triage/github.py`

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

## Step 22: Keep the records

Jenkins saves `result.json`, `fix.json` and the audit log of each agent with the triage build. If no platform took the message, the failure is forgotten, so the next one is triaged again.

- **Files:** `Jenkinsfile`
