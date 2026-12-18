# Settings

JSON can't hold comments, so every setting is described here. No file in this folder holds a secret.

## `triage.json`

The main settings. Read by the harness and the notifier.

| Setting | What it does |
| - | - |
| `claude` | How the agent runs |
| `claude.version` | The Claude Code version that was tested. Any other version is refused |
| `claude.model` | The model for every agent in a triage or a fix. Your own Claude Code sessions here use `.claude/settings.json` instead |
| `claude.max_turns` | Most turns the main agent may take |
| `claude.max_budget_usd` | Stop at about this cost per run. It uses Claude Code's own estimate and can be passed slightly |
| `claude.timeout_seconds` | Kill the run after this long |
| `links` | Where reported links may point, besides this Jenkins |
| `links.github_url` | Your GitHub address. Change it for GitHub Enterprise Server |
| `dedupe` | When a failure counts as a repeat |
| `dedupe.window_hours` | Report the same job and error only once in this time |
| `autofix` | Which failures get a fix, and its limits |
| `autofix.repos` | The repos, as `owner/name`, that may get automatic fixes. An empty list turns auto-fix off |
| `autofix.test_jobs` | For each repo, the Jenkins job that tests one commit. It must have a `COMMIT` parameter and check out that commit. **Without a job, a fix is never merged automatically** |
| `autofix.categories` | The kinds of failure that may be fixed |
| `autofix.min_confidence` | `medium` or `high`. Below this, a failure is only reported |
| `autofix.auto_merge` | `true` merges a fix once its tests pass and the reviewer approves. `false` leaves the merge to a person |
| `autofix.max_files` | Refuse a fix that changes more files |
| `autofix.max_changed_lines` | Refuse a fix with more added and removed lines together |
| `autofix.max_turns` | Most turns for the fixing agent, and for the reviewer |
| `autofix.max_budget_usd` | Stop each of them at about this cost |
| `autofix.timeout_seconds` | Kill each of them after this long |
| `autofix.protected_files` | Files that a fix may never change. `*` matches anything, including slashes. A pattern is compared with the whole path and with the file name |
| `autofix.test_files` | What counts as a test. A fix may change these only when the category is `test` |
| `notify` | Where results go |
| `notify.targets` | Every place a message can go, by a name you choose |
| `notify.targets.<name>` | One channel |
| `notify.targets.<name>.type` | The platform: a file name in `triage/notify/adapters` |
| `notify.targets.<name>.credential_id` | The Jenkins credential that holds the webhook |
| `notify.default` | Targets for jobs that no route matches. One Jenkins can use fewer with the `TRIAGE_TARGETS` variable |
| `notify.routes` | Optional rules, checked in order. The first match wins |

A route looks like this. `*` matches anything, including slashes:

```json
{ "jobs": "payments/*", "targets": ["slack-payments"] }
```

## `allowed_tools.json`

The only list of tools each agent may use. `main` is the main agent, `fixer` and `reviewer` work on a fix, and the other names are subagents of `main`. The runner passes it to Claude Code, and the hook checks every call against it. Each file in `.claude/agents` must list the same tools, and a test checks that.

## `mcp.json`

How the agent reaches Jenkins and GitHub. `${NAME}` is filled in from an environment variable when the agent starts.

| Server | How it connects | What keeps it read-only |
| - | - | - |
| `jenkins` | HTTP, to the MCP Server plugin in your Jenkins | The Jenkins user's permissions |
| `github` | A Docker container on the triage node | The token, `--read-only` and a short tool list |

## `claude-settings.json`

Safety settings for every run that this project starts. They do not affect your own Claude Code sessions in this repo.

| Setting | What it does |
| - | - |
| `disableSkillShellExecution` | Skills can't run shell commands |
| `permissions.blockReadsOutsideWorkingDirectories` | File reads stay inside this repo |
| `permissions.deny` | Tools and folders that are always refused. `evals` is there so the agent can't read the answers |
| `hooks.PreToolUse` | Runs `allowlist.py` before every tool call. `onFailure: block` makes a broken hook block the call |
| `hooks.PostToolUse` | Runs `audit.py` after a call that worked |
| `hooks.PostToolUseFailure` | Runs `audit.py` after a call that failed |

## `output.schema.json`

The diagnosis that the triage agent must return. Each field has its own description in the file, which the agent also reads.

## `fix.schema.json`

The change that the fixing agent must return: which text to replace in which files, and why.

## `review.schema.json`

The reviewer's answer. Only `approve` leads to a merge.
