# Run it locally

[Back to the README](../README.md)

## Try it without Jenkins

<img src="images/evals.svg" alt="Layer: Evals and tests" width="100%" height="36">

**On Windows**, you only need Docker Desktop. In PowerShell, from this folder:

```powershell
powershell -ExecutionPolicy Bypass -File local\setup.ps1
```

`local/setup.ps1` builds a container from `local/Dockerfile` and runs every test. Then it asks for **your own Claude login**, a subscription or an API key, and triages one recorded failure with it. The login is saved outside the repo, so it can't be committed.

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

The first triage asks for **your own Claude login** and saves it in `~/.config/jenkins-triage/login.env`, readable only by you. To replace it, run `python3 -m local.login`. If `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` is set, that is used instead. Set only one.

With a subscription, runs count against your plan limits.

More in the [evals guide](../evals/README.md).

## Try it with a throwaway Jenkins

<img src="images/jenkins.svg" alt="Layer: Jenkins" width="100%" height="36">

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

**For auto-fix in your own copy,** put `<your GitHub name>/jenkins-triage-demo` in `config/triage.json`, in place of the name under `autofix.repos` and under `autofix.test_jobs`. Commit that before you start.
