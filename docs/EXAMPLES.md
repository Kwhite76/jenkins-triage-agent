# Examples

[Back to the README](../README.md)

This is one real run, on 2026-12-18, with the [throwaway Jenkins](LOCAL.md#try-it-with-a-throwaway-jenkins). A pull request removed a check for empty carts, so build 12 of `demo/shop` failed. The pictures are drawn from the messages this code builds, so each app will look a little different.

The agents' words are unchanged, also where they are wrong: the fix says it updated the docstring, but its change doesn't. Today that would [stop the merge](STEPS.md#step-20-review-the-fix).

## Example 1: a fix is proposed

Sent as soon as the pull request is open.

<img src="images/example-fix-proposed.png" alt="The Fix proposed message in Discord, Slack and Teams: what happened, why it failed, what changed before it failed, other recent PRs checked, what the fix changes, and the next step" width="100%">

## Example 2: the fix is merged

Sent after the tests and the review. A fix that is not merged gets the same message with an orange title and the reason.

<details>
<summary>Show the message</summary>

<img src="images/example-fix-merged.png" alt="The Fix merged message in Discord, Slack and Teams, with the test result, the review and its notes" width="100%">

</details>

## Example 3: a diagnosis without a fix

This is what the same failure looks like when auto-fix is off.

<details>
<summary>Show the message</summary>

<img src="images/example-build-failed.png" alt="The Build failed message in Discord, Slack and Teams, with the evidence from the log" width="100%">

</details>

## Example 4: the files

Each run saves two files with the Jenkins build. These are the main parts. See the full [result.json](examples/result.json) and [fix.json](examples/fix.json).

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

## Example 5: the Jenkins log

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
