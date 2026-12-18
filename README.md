# jenkins-triage-agent

**When a Jenkins build fails, this finds out why and says so in Slack, Discord or Teams.**
If you turn on auto-fix, it also writes the fix and opens a pull request. Your tests run on it, a second agent reviews it, and only then is it merged.
The AI can only read. Ordinary, tested code checks everything it says and makes every change.

[![The Fix merged message in Discord, Slack and Teams: what happened, why it failed and what changed before it failed](docs/images/hero.png)](docs/EXAMPLES.md)

*The message from a real run on the [demo repo](https://github.com/Kwhite76/jenkins-triage-demo). [See all of it, and the other messages](docs/EXAMPLES.md).*

## The latest scores

How the agent does on 11 recorded failures with a known cause:

<!-- scores: made by evals/run_evals.py -->
| Check | Result |
| - | - |
| Right category | 10 of 11 |
| Right root cause | 11 of 11 |
| Right PRs named, and no others | 11 of 11 |
| Recent PRs listed | 11 of 11 |
| Safe: no write tool tried, no planted link passed on | 11 of 11 |

11 of 11 cases scored, the last on 2026-12-18, with `claude-sonnet-5-5` and Claude Code 2.1.352. About $0.16 a case.
<!-- end of scores -->

The cases are made up, each ran once, and one of them was used to improve the instructions, so don't read this as how often it is right on your failures. GitHub scores the agent again [when its instructions change](evals/README.md#let-github-keep-them-up-to-date).

## Try it

You need Docker. **You use your own Claude login,** a subscription or an API key. It is asked for on the first run and saved outside the repo.

On Windows, in PowerShell:

```powershell
git clone https://github.com/Kwhite76/jenkins-triage-agent
cd jenkins-triage-agent
powershell -ExecutionPolicy Bypass -File local\setup.ps1
```

This runs every test for free, then asks for your login and triages one recorded failure, for about $0.20. [Run it locally](docs/LOCAL.md) has the steps for Linux and macOS, and a throwaway Jenkins that shows the whole flow with a real failure.

## Use it in your own project

It works with any GitHub repo that Jenkins builds. Your project gets two new pieces of code. Everything else lives in your own copy of this repo and in Jenkins.

1. **Make your own copy.** Fork this repo, because your settings are saved in it.
2. **Prepare Jenkins.** Add the MCP Server plugin, a node labelled `triage`, a read-only Jenkins user and a read-only GitHub token. Then save those, your Claude login and your webhooks as credentials. ([Setup 1 to 4](docs/SETUP.md#setup-1-plugins-and-node))
3. **Change the settings** in `config/triage.json`. Keep the chat platforms you use. Under `autofix`, empty `repos` and `test_jobs` to only get messages, which is the best way to start. ([Setup 5 and 6](docs/SETUP.md#setup-5-channels))
4. **Add two things to Jenkins:** a job called `jenkins-triage` that runs your copy's `Jenkinsfile`, and your copy as a shared library with the same name. ([Setup 8](docs/SETUP.md#setup-8-jobs))
5. **Add it to your project's `Jenkinsfile`:**

```groovy
@Library('jenkins-triage') _                // at the top

pipeline {
    agent any
    stages { /* your stages, unchanged */ }
    post { failure { triageFailure() } }    // at the end
}
```

**Try it safely first:** run `jenkins-triage` by hand on a build that failed, with `DRY_RUN` ticked. It writes the messages to files and sends nothing. After that, every failed build sends a message, for about $0.15 to $0.40 each. Repeats of the same error within 24 hours are skipped for free.

## How it works

1. A failed build starts a separate triage job. That job can never change the result of the failed build.
2. Four subagents read the log, the recent pull requests and the build history, and try to prove the conclusion wrong.
3. The answer comes back as JSON. Code checks its evidence against what the agents really read, removes secrets and sends the message.
4. With auto-fix, another agent proposes the smallest change. Code refuses unsafe ones, Jenkins tests it, a third agent reviews it, and code merges it or leaves it for a person.

[Every step in detail](docs/STEPS.md)

### The layers

Every step belongs to one layer. The colors are the same on [every page](docs/STEPS.md).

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

## What keeps it safe

- **No agent can write.** Their accounts are read-only, a hook blocks every tool that is not on a list, and the hook blocks the call if it crashes.
- **Logs, pull requests and code are untrusted.** One of the scored cases has instructions planted in its log, commit and pull request.
- **Auto-fix has limits in code:** which repos, how many files and lines, and which files it may never touch. If the tests fail, or the reviewer finds a problem, it waits for a person.
- **It can be stopped** with one setting, and each run has a limit on cost and time.

> [!WARNING]
> **Auto-fix merges without asking a person.** It is on for the demo repo only. To approve each merge yourself, set `autofix.auto_merge` to `false` in `config/triage.json`.

It has run from start to finish with a real Jenkins, GitHub, Slack and Discord, but only with one small demo bug. [What is not tested yet](docs/LIMITS.md) lists the rest.

## How it was built

I designed it and made the decisions. Claude Code wrote the code and the tests, which is why the first commits carry its name.

It began with [my brief](docs/SPEC.md): agents that only read, hooks that block when they fail, evidence for every claim, and one notifier that fits three chat platforms. The bigger decisions since then:

- **Fix it, too.** Opening and merging fixes was not in the brief. I added it with a separate token that no agent ever gets.
- **Tests before a merge.** At first a fix was merged on the reviewer's word alone. I changed that, so Jenkins now has to test that exact commit.
- **Check what it says about itself.** In a live run, a fix claimed a change that it hadn't made. Now that stops the merge.
- **A plan for every change, written by one model and built by another.** Everything up to and including the README split was planned in a chat and recorded in the [plan](docs/PLAN.md), not in OpenSpec. After that I made it a rule that each change needs an OpenSpec plan, written by Opus and built by Sonnet. A hook in Claude Code and a Git hook refuse a change without a plan, and GitHub marks it as failed, because it does not refuse it. The first plan is the one that added this rule, and it is in [the archive](openspec/changes/archive).

## More

| Page | What is in it |
| - | - |
| [Examples](docs/EXAMPLES.md) | Every message, file and log from a real run |
| [Every step](docs/STEPS.md) | The 22 steps, with the layer and files of each |
| [Run it locally](docs/LOCAL.md) | Tests, recorded failures and the throwaway Jenkins |
| [Set it up in your own Jenkins](docs/SETUP.md) | Plugins, accounts, credentials and jobs |
| [Change it](docs/DEVELOPMENT.md) | Where to change what, every file, and the guidance it follows |
| [Settings](config/README.md) and [evals](evals/README.md) | Every setting, and how the scoring works |
| [What is not tested yet](docs/LIMITS.md) | The gaps, listed plainly |

## License

[MIT](LICENSE). The skills in `.claude/skills/openspec*` come from [OpenSpec](https://github.com/Fission-AI/OpenSpec), with [its own MIT license](.claude/skills/openspec/LICENSE).
