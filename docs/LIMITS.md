# What is not tested yet

[Back to the README](../README.md)

- **Accuracy, beyond a first look.** See [the latest scores](../README.md#the-latest-scores), and what they don't show. The same case can go either way: on 2026-12-18, case 09 was right in one run. In the next, the agent found the right cause but filed it as "unknown", because the log couldn't prove it.
- **Your failures.** Replace the 11 synthetic cases with 10 to 20 real ones.
- **A fix that fails its tests.** On 2026-12-18 the test step ran live once, and the tests passed. That a fix is held when they fail is only tested with stand-ins for Jenkins and GitHub.
- **Auto-fix on more than one bug.** It has fixed the same demo bug three times: each pull request was approved and merged for about $0.25, and the next build passed. How often other fixes are right, and how often the reviewer catches a wrong one, is not known.
- **The check of a fix's description.** On 2026-12-18 an agent described a docstring change that it didn't make, and the fix was merged. Since then the reviewer compares the two, and a wrong description stops the merge. That has not run live yet. The "Fix proposed" message goes out before the review, so it can still contain such a mistake.
- **More than a few live failures.** The [throwaway Jenkins](LOCAL.md#try-it-with-a-throwaway-jenkins) has run the demo five times, with the same small bug. Each triage named the right cause for $0.26 to $0.37. Large logs, multibranch jobs and busy repos have not been tried.
- **The check of recent PRs in a busy repo.** In the demo it named the right PR and ruled out the other four. The evals now score that the PRs were listed.
- **Teams.** Slack and Discord have taken the colored messages. Teams cards match the documented limits, but nothing has been posted there yet.

Two limits to know about:

- Teams answers "accepted", which does not prove the card was posted. Check the workflow's run history if one is missing.
- The spend cap uses Claude Code's own estimate and can be passed slightly.
