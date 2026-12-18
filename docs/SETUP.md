# Set it up in your own Jenkins

[Back to the README](../README.md)

To try it on one PC first, see [Run it locally](LOCAL.md).

Start with **your own copy** of this repo, such as a fork. Your settings are saved in it, and Jenkins runs it from there. A fork of a public repo is public too, so use a private copy if your repo or job names are private.

Do these in order. Each one says which layer it sets up.

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

## Setup 1: Plugins and node

- Jenkins 2.541.3 or later, with the **MCP Server**, Pipeline, Git and Credentials Binding plugins.
- A node labelled `triage`, never the controller, with Python 3.10+, Docker, and Claude Code 2.1.352 on the `PATH`.
- One executor for each triage you want to run at once. Run the test jobs of auto-fix on other nodes, because a triage keeps its executor while it waits for them.
- Network access from the node to Jenkins, GitHub, the Claude API and your webhooks.

<img src="images/mcp.svg" alt="Layer: MCP" width="100%" height="36">

## Setup 2: Accounts

> [!IMPORTANT]
> Read-only accounts are what makes a configuration mistake harmless. A Jenkins API token can do everything its user can, and the MCP plugin offers tools that start and cancel builds.

- **Jenkins:** create a separate user with only **Overall/Read**, **Job/Read** and **View/Read**. For auto-fix it must also see the test jobs.
- **GitHub:** create a fine-grained token for only the repos in scope, with read-only **Contents**, **Pull requests** and **Metadata**.
- **GitHub, only for auto-fix:** create a second fine-grained token for only the repos with auto-fix, with read and write **Contents** and **Pull requests**. Only the steps that open and merge a pull request use it, and no agent runs in them.

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

## Setup 3: Credentials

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

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

## Setup 4: Global variables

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

<img src="images/notifier.svg" alt="Layer: Notifier" width="100%" height="36">

## Setup 5: Channels

In `config/triage.json`, remove any platform you don't use from both `targets` and `default`. To send some jobs elsewhere, add a route. The first match wins:

```json
"routes": [
  { "jobs": "payments/*", "targets": ["slack-payments"] }
]
```

<img src="images/harness.svg" alt="Layer: Harness" width="100%" height="36">

## Setup 6: Auto-fix, if you want it

If you don't, empty `autofix.repos` and `autofix.test_jobs` in `config/triage.json`. Otherwise:

1. Create a job that runs the repo's tests on one commit. It needs a string parameter called `COMMIT`, and `$COMMIT` as its branch, with **Lightweight checkout** off. A multibranch job won't work. `demo/shop-check` in `local/jenkins/jenkins.yaml` is an example.
2. In `config/triage.json`, replace the demo repo under `autofix.repos` with yours, and its job under `autofix.test_jobs`. Without a job, fixes are opened and reviewed but never merged.

> [!IMPORTANT]
> The test job runs code that an agent wrote and no person has read. Run it on a separate node, and give it no credentials that can deploy, publish or write.

With `autofix.auto_merge` set to `false`, fixes are opened and reviewed, and a person merges them. The other limits are in the [settings guide](../config/README.md#triagejson).

If the default branch has rules that require checks or reviews, GitHub refuses the merge and the pull request waits for a person.

<img src="images/agent.svg" alt="Layer: Agent" width="100%" height="36">

## Setup 7: What the agent should know

Add your job naming and known flaky tests to `CLAUDE.md`. The agent reads it on every run.

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

## Setup 8: Jobs

1. Create a Pipeline job called `jenkins-triage` that uses the `Jenkinsfile` in your copy of this repo. Press **Build Now** once. That run reports a failure, because it has no build to look at, but it teaches Jenkins the job's parameters. Without it, Jenkins drops them from the first real triage.
2. Add your copy as a shared library called `jenkins-triage`. A folder-level library runs in the Groovy sandbox, which is safer than a global one.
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
