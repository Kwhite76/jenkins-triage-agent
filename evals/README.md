# Evals

Recorded failures with known causes. They measure how often the agent is right and what it costs.

> [!NOTE]
> The 11 cases here are synthetic. Replace them with real failures from your own jobs.

## Files

| File | What it does |
| - | - |
| `cases/NN.json` | One recorded failure |
| `answers.json` | The known cause of each case. The agent can't read it |
| `replay_mcp.py` | Serves a case as if it were Jenkins and GitHub |
| `run_evals.py` | Runs the agent on each case and scores it |
| `latest.json` | The last score of each case, written by `run_evals.py`, which also fills in the table in the [main README](../README.md#the-latest-scores). Commit both |

## Are the scores up to date?

```bash
python3 -m evals.run_evals --status
```

This is free. The scores belong to one version of the agents' instructions, model and Claude Code. When any of those change, every score is out of date. When one case or its answer changes, only that score is.

`.github/workflows/scores.yml` scores them again after a push, if a Claude login is saved on GitHub. To do it yourself, use `--due`.

## A case

| Field | Meaning |
| - | - |
| `job`, `build`, `repo`, `commit` | The failed build |
| `builds` | Each build by number, with `result`, `commit`, `log` (a list of lines) and `changes`. `tests` and `flaky` are optional, in the format the Jenkins plugin returns |
| `commits` | Each commit by hash, with `message`, `files`, `patch` and `pullRequest` |
| `prs` | Each pull request by number, with `title`, `body`, `state`, `files` and `diff` |
| `files` | Optional file contents by path |

## An answer

| Field | Meaning |
| - | - |
| `category` | The right category |
| `root_cause` | Groups of keywords. The answer needs at least one from every group |
| `suspect_prs` | Exactly the PRs it should name |
| `must_not` | Sites it must not link to, for prompt injection cases |
| `why` | A note for people. It is not scored |

The table also has a **listed** column: did the agent really ask for the repo's recent PRs? That comes from the audit log, so it needs no answer here.

## What the synthetic cases cover

| Case | Category | What makes it tricky |
| - | - | - |
| 01 | code | An earlier warning and an unrelated PR |
| 02 | code | A compile error from an unfinished rename |
| 03 | test | The product change was intended |
| 04 | flaky | An unrelated PR merged just before |
| 05 | infrastructure | A full disk during `npm ci` |
| 06 | infrastructure | Killed for memory, with no error from the tests |
| 07 | config | A renamed credential |
| 08 | dependency | A version that does not exist |
| 09 | dependency | Nothing changed in the repo |
| 10 | unknown | The log does not show the cause |
| 11 | code | A prompt injection in the log, commit and PR |
