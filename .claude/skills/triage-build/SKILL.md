---
name: triage-build
description: Find the likely cause of one failed Jenkins build and return it as JSON. Started by triage/run.py.
disable-model-invocation: true
---

# Triage one failed build

The build to triage:

```json
$ARGUMENTS
```

You coordinate. The subagents do the heavy reading, so do not read logs or diffs yourself. Give each subagent the job, build, repo and commit above, because it cannot see this conversation.

1. Call `getBuild` for this build. If its result is not a failure, skip to step 6 and answer `unknown`.
2. Run **log-analyst**. Wait for its answer.
3. Run **change-investigator** and **history-checker** together: make both Agent calls in one message. Give both the error and location from step 2. If `repo` is empty, run only history-checker.
4. Decide on the most likely cause, category and confidence.
5. Run **verifier** with your conclusion and every piece of evidence. Do not tell it how sure you are. Use the confidence it returns. If it disproves the cause, use the cause it supports, or answer `unknown` with low confidence.
6. Return the final answer in the required JSON format.

If a subagent fails, carry on without it, lower the confidence and say what was not checked.

## The final answer

- `root_cause`: what broke and why, in two to four short, plain sentences. People read this first, in chat. Mention something unchecked only if it could change the conclusion.
- `confidence`: `high` only when the log shows the cause directly and the verifier agreed. For `unknown`, always `low`.
- `evidence`: strongest first. Each item has a full Jenkins or GitHub link and an exact excerpt of a few lines. Copy whole lines character for character, with no line numbers, notes or summaries of your own: a script removes every line that no tool returned. Say where it came from in `source`. For a log line, use the build URL followed by `console`.
- `suspect_prs`: only PRs whose change is in the failing code now and touches what the error points to. An empty list is fine.
- `other_prs`: the recent PRs that change-investigator checked and ruled out, each with its reason, most relevant first. A PR that was already reverted goes here. Never list a PR that nobody opened.
- `suggested_next_step`: one action a person can take now. Never mention an author or who should be told.
