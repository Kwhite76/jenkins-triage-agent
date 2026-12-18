# Tasks

Each task includes its docstrings or JSDoc, its tests and its row in the file table of `docs/DEVELOPMENT.md`, because `tests/test_docs.py` fails without them.

## 1. The rule

- [x] 1.1 Add `.claude/hooks/plans.mjs` as in decision 1. It must work on a list of paths with a way to read one, so that the hook can use the folder and the commit check can use Git. Verify with tests in `tests/test_openspec.py` for a complete change, for each missing part, for a task list without tasks, and for `skip_specs: true`
- [x] 1.2 Extend `.claude/hooks/models.mjs`: Sonnet may write outside `openspec/` only while a complete, unfinished change exists. Writes below `openspec/specs/` and `openspec/changes/archive/` need none. The reason names `/openspec-propose`. Any error still blocks. Verify with tests for each scenario of "Nothing is built before it is planned", and keep the existing model tests passing by giving them a repo copy with a plan. Add one test with the real Claude Code, like `test_the_hook_works_in_claude_code`

## 2. The commit check

- [x] 2.1 Add `.github/scripts/check-plan.mjs <start> <end>` as in decisions 2 to 4. An empty, all-zero or unknown start means the point where the end left `origin/main`, or the commit before it if that is the end itself. If nothing can be worked out, fail. Exit code 0 or 1, with a short message. Verify in a new `tests/test_plan_check.py`, with real Git repos in a temporary folder, for every scenario of "Every change has a plan" and "Automatic score commits need no plan", for the unknown start, and for odd file names
- [x] 2.2 Add `.githooks/pre-push`, executable and with LF line endings, which reads the refs that Git passes on and runs the check for each. It lets deletions through, and stops with a clear message if Node.js is missing. Verify with real `git push` runs to a bare repo: refused, accepted, deletion, and no `node` on the PATH
- [x] 2.3 Switch the Git hook on in `local/setup.ps1` with one command. ASCII only. Verify with a text check in `tests/test_local.py`

## 3. GitHub

- [x] 3.1 Add `.github/workflows/openspec.yml` as in decision 6: on push and pull_request, `contents: read`, no secret, actions pinned to a commit like in `tests.yml`, `fetch-depth: 0`, values passed through `env` and never put into a command. Verify with a test in `tests/test_docs.py` like the ones for the other two workflows

## 4. The docs

- [x] 4.1 Correct "How it was built" in `README.md`: the changes up to and including the README split were planned in a chat and recorded in `docs/PLAN.md`, not in OpenSpec. Since then each change needs an OpenSpec plan, written by Opus and built by Sonnet, and the first is this one. Link to `openspec/changes/archive`. Verify that the README test for links and length passes
- [x] 4.2 Update `docs/DEVELOPMENT.md` (required for all changes, the three places, the one-time command, what to do when refused, how to keep the plan for a small change short, and that a direct push can still get past with a failed mark), `.claude/rules/development.md`, the context in `openspec/config.yaml`, and `docs/PLAN.md` (a note with the reason, and each new file). Verify with `tests/test_docs.py` and `tests/test_openspec.py`

## 5. The whole

- [x] 5.1 Run `python3 -m pytest`, `ruff check .`, `ruff format --check .` and `openspec validate --all --strict`. Then break each new rule on purpose, one at a time, and confirm that a test fails. Verify that `python3 -m evals.run_evals --status` still says UP TO DATE

## 6. Found in review

- [x] 6.1 Take `concurrency` out of `.github/workflows/openspec.yml`, with a comment that says why, and run on push only for branches. Verify with the workflow test
- [x] 6.2 In `.githooks/pre-push`, skip a ref whose commit a remote branch already contains, as in decision 7. Verify with real pushes of a tag and of a new branch on a published commit that had no plan, and of a tag on a new commit without a plan, which must still be refused
- [x] 6.3 In "How it was built" in `README.md`, merge the bullet "One model plans, another builds" with the paragraph below the list, so that nothing reads as if earlier changes were made that way. Say that a hook and a Git hook refuse a change without a plan, and that GitHub marks it as failed, because GitHub does not refuse it. Verify that the README tests pass
- [x] 6.4 Run all tests and `openspec validate --all --strict` again, and break 6.1 and 6.2 on purpose to see a test fail

## Workflow follow-up

- Archive this change in the same push, so that the first plan in the archive is this one.
