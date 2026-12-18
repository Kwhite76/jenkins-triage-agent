# jenkins-triage-demo

**This repo gets broken on purpose.** It is the test subject of [jenkins-triage-agent](https://github.com/Kwhite76/jenkins-triage-agent), which finds out why a Jenkins build failed and opens a pull request with a fix.

It holds a tiny shop with one function and two tests. Each demo goes like this:

1. A pull request called "Simplify total" removes a check for empty carts and is merged.
2. Jenkins runs the tests, and one fails.
3. The agent finds the pull request that caused it and opens another one that puts the check back.
4. Jenkins tests that fix, a second agent reviews it, and it is merged.

The [closed pull requests](../../pulls?q=is%3Apr+is%3Aclosed) are the record of these runs. The ones called "Restore the empty cart check in total()" were written, reviewed and merged by the agent, without a person.

Please don't open pull requests here.
