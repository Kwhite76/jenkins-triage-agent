"""The check that every change comes with an OpenSpec plan, and the Git hook that runs it.

Each test builds real Git repos in a temporary folder, with their own user and settings, so
nothing depends on this repo's own history, and the repo can be read-only.
"""

import json
import os
import shutil
import subprocess

import pytest

from triage.run import ROOT

from .support.cli import plan_files

# The check, which Git hook and GitHub both run.
CHECK = ROOT / ".github" / "scripts" / "check-plan.mjs"
# The files that the Git hook needs in the repo it guards.
HOOK_FILES = (".githooks/pre-push", ".github/scripts/check-plan.mjs", ".claude/hooks/plans.mjs")
# The address that GitHub's bot commits with.
BOT = "41898282+github-actions[bot]@users.noreply.github.com"
# A person.
DEV = "dev@example.com"


def git(repo, *args, env=None, check=True):
    """Run Git in a repo, with no settings from the person who runs the tests.

    Args:
        repo: the folder to run in
        args: the Git arguments
        env: more environment variables, such as PATH
        check: raise if Git fails

    Returns:
        The finished process.
    """
    base = {
        "PATH": os.environ["PATH"],
        "HOME": str(repo),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    done = subprocess.run(["git", *args], cwd=repo, env=base | (env or {}), capture_output=True, text=True)
    assert not check or done.returncode == 0, done.stdout + done.stderr
    return done


def make_repo(folder):
    """Start a repo with its own user.

    Args:
        folder: where to make it

    Returns:
        The folder.
    """
    folder.mkdir(parents=True)
    git(folder, "init", "--quiet", "--initial-branch", "main")
    git(folder, "config", "user.name", "Tester")
    git(folder, "config", "user.email", DEV)
    git(folder, "config", "commit.gpgsign", "false")
    return folder


def commit(repo, files, email=DEV, message="change"):
    """Write, change or delete files, and commit them.

    Args:
        repo: the repo
        files: each path with its new text, or None to delete it
        email: the author's address
        message: the commit message

    Returns:
        The hash of the new commit.
    """
    for path, content in files.items():
        target = repo / path
        if content is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    git(repo, "add", "--all")
    git(repo, "-c", f"user.email={email}", "commit", "--quiet", "--allow-empty", "--message", message)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def archive(name, day="2026-12-18"):
    """Move a plan into the archive, the way "openspec archive" does.

    Args:
        name: the change
        day: the date in the archive's folder name

    Returns:
        The files to give to commit(): the old ones deleted and the new ones written.
    """
    old = plan_files(name)
    moved = {path.replace("changes/", f"changes/archive/{day}-", 1): text for path, text in old.items()}
    return {path: None for path in old} | moved


def check(repo, start, end="HEAD"):
    """Run the check the way the Git hook and GitHub do.

    Args:
        repo: the repo to check
        start: the commit before the first one, which may be empty or unknown
        end: the last commit

    Returns:
        (exit code, everything it printed).
    """
    if end == "HEAD":
        end = git(repo, "rev-parse", "HEAD").stdout.strip()
    done = subprocess.run(
        ["node", str(CHECK), start, end],
        cwd=repo,
        env={"PATH": os.environ["PATH"], "HOME": str(repo), "GIT_CONFIG_GLOBAL": os.devnull},
        capture_output=True,
        text=True,
    )
    return done.returncode, done.stdout + done.stderr


@pytest.fixture
def repo(tmp_path):
    """Give a repo with one commit on main, and main also as origin/main.

    Args:
        tmp_path: folder for the repo

    Returns:
        (the repo, the first commit).
    """
    folder = make_repo(tmp_path / "repo")
    first = commit(folder, {"README.md": "start\n", "app.py": "1\n", "evals/latest.json": "{}\n"})
    git(folder, "update-ref", "refs/remotes/origin/main", first)
    return folder, first


def test_a_change_with_its_plan(repo):
    """Code and a complete, unfinished plan in one push pass."""
    folder, first = repo
    commit(folder, {"app.py": "2\n"})
    commit(folder, plan_files())
    code, output = check(folder, first)
    assert code == 0 and "complete OpenSpec plan" in output


def test_a_plan_only_has_to_be_in_the_same_push_not_the_same_commit(repo):
    """The plan can come first, and the code later."""
    folder, first = repo
    commit(folder, plan_files())
    commit(folder, {"app.py": "2\n"})
    assert check(folder, first)[0] == 0


def test_a_finished_change(repo):
    """Archiving the plan in the same push is as good as a plan that is still unfinished."""
    folder, first = repo
    commit(folder, plan_files())
    second = commit(folder, {"app.py": "2\n"})
    git(folder, "update-ref", "refs/remotes/origin/main", second)
    commit(folder, {"app.py": "3\n"} | archive("add-pager"))
    assert check(folder, second)[0] == 0


def test_a_change_without_a_plan(repo):
    """The files are listed, and the message says which command starts a plan."""
    folder, first = repo
    commit(folder, {"app.py": "2\n", "docs/new.md": "x\n"})
    code, output = check(folder, first)
    assert code == 1
    assert '"app.py"' in output and '"docs/new.md"' in output and "/openspec-propose" in output


def test_a_small_documentation_change_needs_a_plan_too(repo):
    """There is no exception for documentation."""
    folder, first = repo
    commit(folder, {"README.md": "typo fixed\n"})
    assert check(folder, first)[0] == 1


@pytest.mark.parametrize(
    "leave_out, lacks",
    [
        ("proposal.md", "proposal.md"),
        ("tasks.md", "tasks.md"),
        ("spec.md", "a spec.md below specs/"),
    ],
)
def test_an_incomplete_plan(repo, leave_out, lacks):
    """What is missing is named."""
    folder, first = repo
    files = {path: text for path, text in plan_files().items() if not path.endswith(leave_out)}
    commit(folder, {"app.py": "2\n"} | files)
    code, output = check(folder, first)
    assert code == 1 and f"openspec/changes/add-pager lacks {lacks}" in output


def test_a_task_list_without_tasks(repo):
    """A tasks.md with no task is not a task list."""
    folder, first = repo
    commit(folder, {"app.py": "2\n"} | plan_files() | {"openspec/changes/add-pager/tasks.md": "# Tasks\n"})
    code, output = check(folder, first)
    assert code == 1 and "a task in tasks.md" in output


def test_a_plan_may_skip_its_specs(repo):
    """With skip_specs: true, a proposal and tasks are enough."""
    folder, first = repo
    commit(folder, {"app.py": "2\n"} | plan_files(skip_specs=True))
    assert check(folder, first)[0] == 0


def test_the_plan_is_judged_as_pushed(repo):
    """A plan that was complete in an early commit but is broken at the end does not count."""
    folder, first = repo
    commit(folder, {"app.py": "2\n"} | plan_files())
    commit(folder, {"openspec/changes/add-pager/tasks.md": None})
    assert check(folder, first)[0] == 1


def test_an_old_plan_does_not_count(repo):
    """Touching a plan that was archived before these commits does not get a change through."""
    folder, first = repo
    commit(folder, plan_files("old"))
    commit(folder, archive("old", "2026-12-01"))
    start = commit(folder, {"app.py": "2\n"})
    git(folder, "update-ref", "refs/remotes/origin/main", start)
    commit(folder, {"app.py": "3\n", "openspec/changes/archive/2026-12-01-old/proposal.md": "edited\n"})
    code, output = check(folder, start)
    assert code == 1 and "/openspec-propose" in output


def test_a_plan_that_is_gone_does_not_count(repo):
    """Deleting an unfinished change with its code change is no plan either."""
    folder, first = repo
    commit(folder, plan_files())
    start = commit(folder, {"app.py": "2\n"})
    commit(folder, {"app.py": "3\n"} | {path: None for path in plan_files()})
    assert check(folder, start)[0] == 1


def test_only_plans_change(repo):
    """Nothing outside openspec/ means nothing to plan."""
    folder, first = repo
    commit(folder, plan_files() | {"openspec/specs/pager/spec.md": "x\n", "openspec/config.yaml": "x\n"})
    commit(folder, {path: None for path in plan_files()})
    assert check(folder, first)[0] == 0


def test_no_commits_at_all(repo):
    """Checking a commit against itself finds nothing to refuse."""
    folder, first = repo
    assert check(folder, first, first)[0] == 0


def test_the_bot_saves_scores_without_a_plan(repo):
    """The bot's commit with only the scores and the README table needs no plan."""
    folder, first = repo
    commit(
        folder, {"evals/latest.json": '{"a": 1}\n', "README.md": "table\n"}, BOT, "Update the agent's scores"
    )
    assert check(folder, first)[0] == 0


def test_the_bot_changes_something_else(repo):
    """One more file, and all of the commit's files need a plan."""
    folder, first = repo
    commit(folder, {"evals/latest.json": '{"a": 2}\n', "app.py": "2\n"}, BOT)
    code, output = check(folder, first)
    assert code == 1 and '"app.py"' in output and '"evals/latest.json"' in output


def test_a_person_changing_the_scores_needs_a_plan(repo):
    """The bot is recognized by its address, not by what the commit changes."""
    folder, first = repo
    commit(folder, {"evals/latest.json": '{"a": 1}\n'})
    assert check(folder, first)[0] == 1


def test_the_bots_commit_does_not_hide_a_persons(repo):
    """A person's change in the same push still needs a plan, and then the plan covers it."""
    folder, first = repo
    commit(folder, {"evals/latest.json": '{"a": 1}\n'}, BOT)
    commit(folder, {"app.py": "2\n"})
    assert check(folder, first)[0] == 1
    commit(folder, plan_files())
    assert check(folder, first)[0] == 0


def test_merge_commits_are_left_out(repo):
    """What a merge brings in is judged in the commits that were merged, and not again in the merge."""
    folder, first = repo
    git(folder, "checkout", "--quiet", "-b", "topic")
    commit(folder, {"app.py": "2\n"} | plan_files())
    git(folder, "checkout", "--quiet", "main")
    start = commit(folder, {"other.txt": "x\n"})
    git(folder, "checkout", "--quiet", "topic")
    git(
        folder,
        "-c",
        "user.email=dev@example.com",
        "merge",
        "--quiet",
        "--no-ff",
        "--message",
        "merge",
        "main",
    )
    assert check(folder, start)[0] == 0


@pytest.mark.parametrize("start", ["", "0" * 40, "f" * 40, "not-a-commit", "--version"], ids=repr)
def test_an_unknown_start_means_where_the_branch_left_main(repo, start):
    """A new branch is checked from the point where it left origin/main."""
    folder, first = repo
    git(folder, "checkout", "--quiet", "-b", "topic")
    commit(folder, {"app.py": "2\n"})
    assert check(folder, start)[0] == 1
    commit(folder, plan_files())
    assert check(folder, start)[0] == 0
    # The plan is in an earlier commit of the branch, and the last commit alone has none.
    commit(folder, {"app.py": "3\n"})
    assert check(folder, start)[0] == 0


def test_an_unknown_start_on_main_checks_the_last_commit(repo):
    """If the end is main itself, only the commit before it is the start."""
    folder, first = repo
    commit(folder, {"app.py": "2\n"})
    git(folder, "update-ref", "refs/remotes/origin/main", "HEAD")
    code, output = check(folder, "")
    assert code == 1 and '"app.py"' in output
    commit(folder, {"app.py": "3\n"} | plan_files())
    git(folder, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert check(folder, "")[0] == 0


def test_nothing_can_be_worked_out(tmp_path):
    """Without origin/main, an unknown start fails. So does an end that is not a commit."""
    folder = make_repo(tmp_path / "alone")
    commit(folder, {"app.py": "1\n"})
    code, output = check(folder, "")
    assert code == 1 and "origin/main" in output
    code, output = check(folder, "", "0" * 40)
    assert code == 1 and "not a commit" in output
    git(folder, "update-ref", "refs/remotes/origin/main", "HEAD")
    code, output = check(folder, "")
    assert code == 1 and "no commit before" in output


def test_outside_a_repo_it_fails(tmp_path):
    """Any error is a refusal, with a message."""
    (tmp_path / "plain").mkdir()
    code, output = check(tmp_path / "plain", "", "0" * 40)
    assert code == 1 and "Refused" in output


def test_odd_file_names(repo):
    """Newlines, quotes, spaces, unicode and a leading dash are all kept apart from the message's lines."""
    folder, first = repo
    names = ["a\nb::error::x.py", 'q"uote.py', "sp ace/ünï.py", "-rf", "tab\there.txt"]
    commit(folder, {name: "x\n" for name in names})
    code, output = check(folder, first)
    assert code == 1
    assert not [line for line in output.splitlines() if line.startswith("::")]
    for name in names:
        assert f"  {json.dumps(name, ensure_ascii=False)}" in output
    commit(folder, plan_files("odd name") | {"openspec/specs/pager/odd\nname.md": "x\n"})
    assert check(folder, first)[0] == 0


def test_many_files_are_cut_short(repo):
    """The message lists twenty files and says how many more."""
    folder, first = repo
    commit(folder, {f"f{number}.txt": "x\n" for number in range(25)})
    code, output = check(folder, first)
    assert code == 1 and "and 5 more" in output and output.count('.txt"') == 20


@pytest.fixture
def pushing(tmp_path):
    """Give a repo with the Git hook switched on, and a bare repo to push to.

    Args:
        tmp_path: folder for both

    Returns:
        (the repo, the bare repo).
    """
    bare = tmp_path / "remote.git"
    bare.mkdir()
    git(bare, "init", "--quiet", "--bare", "--initial-branch", "main")
    folder = make_repo(tmp_path / "work")
    for name in HOOK_FILES:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, folder / name)
        (folder / name).chmod(0o755)
    commit(folder, {"app.py": "1\n"})
    git(folder, "remote", "add", "origin", str(bare))
    git(folder, "push", "--quiet", "origin", "main")
    git(folder, "config", "core.hooksPath", ".githooks")
    return folder, bare


def test_the_hook_file_is_ready_to_run():
    """It runs with sh, has Unix line endings and can be executed."""
    data = (ROOT / ".githooks" / "pre-push").read_bytes()
    assert data.startswith(b"#!/bin/sh\n") and b"\r" not in data
    assert os.access(ROOT / ".githooks" / "pre-push", os.X_OK)


def test_a_push_without_a_plan_is_refused(pushing):
    """Nothing is sent, and the message says why."""
    folder, bare = pushing
    before = git(bare, "rev-parse", "main").stdout
    commit(folder, {"app.py": "2\n"})
    done = git(folder, "push", "origin", "main", check=False)
    assert done.returncode != 0 and "without a plan" in done.stderr and "/openspec-propose" in done.stderr
    assert git(bare, "rev-parse", "main").stdout == before


def test_a_push_with_a_plan_goes_through(pushing):
    """The same push goes through once a plan is in it."""
    folder, bare = pushing
    commit(folder, {"app.py": "2\n"})
    sent = commit(folder, plan_files())
    assert git(folder, "push", "origin", "main", check=False).returncode == 0
    assert git(bare, "rev-parse", "main").stdout.strip() == sent


def test_a_new_branch_is_checked_from_where_it_left_main(pushing):
    """The remote has no such branch, so the start is unknown."""
    folder, bare = pushing
    git(folder, "checkout", "--quiet", "-b", "topic")
    commit(folder, {"app.py": "2\n"})
    assert git(folder, "push", "origin", "topic", check=False).returncode != 0
    commit(folder, plan_files())
    assert git(folder, "push", "origin", "topic", check=False).returncode == 0


def test_deleting_a_branch_is_not_checked(pushing):
    """It changes no file, so it goes through."""
    folder, bare = pushing
    git(folder, "checkout", "--quiet", "-b", "old")
    commit(folder, plan_files())
    assert git(folder, "push", "origin", "old", check=False).returncode == 0
    done = git(folder, "push", "origin", "--delete", "old", check=False)
    assert done.returncode == 0, done.stderr
    assert git(bare, "branch", "--list", "old").stdout == ""


def test_a_push_without_node_is_refused(pushing, tmp_path):
    """The message says what to install."""
    folder, bare = pushing
    commit(folder, {"app.py": "2\n"} | plan_files())
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "git").symlink_to(shutil.which("git"))
    done = git(folder, "push", "origin", "main", env={"PATH": str(tools)}, check=False)
    assert done.returncode != 0 and "needs Node.js" in done.stderr


def test_commits_that_github_has_are_not_checked_again(pushing):
    """A tag, or a new branch, on a published commit that had no plan goes through."""
    folder, bare = pushing
    git(folder, "tag", "v1")
    assert git(folder, "push", "origin", "v1", check=False).returncode == 0
    git(folder, "checkout", "--quiet", "-b", "copy")
    assert git(folder, "push", "origin", "copy", check=False).returncode == 0


def test_a_tag_on_new_commits_is_still_checked(pushing):
    """A tag, also an annotated one, on a new commit without a plan is refused."""
    folder, bare = pushing
    commit(folder, {"app.py": "2\n"})
    git(folder, "tag", "-a", "-m", "release", "v2")
    done = git(folder, "push", "origin", "v2", check=False)
    assert done.returncode != 0 and "without a plan" in done.stderr
    assert git(bare, "tag", "--list").stdout == ""
    commit(folder, plan_files())
    git(folder, "tag", "v3")
    assert git(folder, "push", "origin", "v3", check=False).returncode == 0
