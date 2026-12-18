"""The limits on a proposed change. The proposals here are what a misled agent might return."""

import pytest

from triage.change import UnsafeChange, apply_edits, changed_lines, make_diff
from triage.context import load_config

# The real limits.
SETTINGS = load_config()["autofix"]
# The repo that the proposals edit.
FILES = {
    "pricing.py": "def total(cart):\n    return sum(cart)\n",
    "test_pricing.py": "assert total([]) == 0\n",
    "windows.txt": "one\r\ntwo\r\nthree\r\n",
    "twice.py": "x = 1\nx = 1\n",
    "big.py": "".join(f"line {n}\n" for n in range(400)),
}


def edit(path="pricing.py", old="sum(cart)", new="sum(cart or [])"):
    """Make one edit.

    Args:
        path: the file
        old: text to replace
        new: text to put there

    Returns:
        The edit, as the agent returns it.
    """
    return {"path": path, "old_text": old, "new_text": new}


def apply(*edits, category="code", files=FILES):
    """Check and apply edits with the real limits.

    Args:
        edits: the edits
        category: the kind of failure
        files: the repo

    Returns:
        The changed files.
    """
    return apply_edits(list(edits), category, SETTINGS, lambda path: files[path])


def test_a_small_fix_passes():
    """One edited line gives the new content and a readable diff."""
    changes = apply(edit())
    assert changes[0].new == "def total(cart):\n    return sum(cart or [])\n"
    assert changed_lines(changes) == 2
    diff = make_diff(changes)
    assert "--- a/pricing.py" in diff and "+    return sum(cart or [])" in diff


def test_several_edits_to_one_file():
    """Edits are applied in order, on top of each other."""
    changes = apply(edit(), edit(old="cart or []", new="cart or ()"))
    assert len(changes) == 1 and "cart or ()" in changes[0].new


@pytest.mark.parametrize(
    "path",
    [
        "Jenkinsfile", "ci/Jenkinsfile.prod", "jenkinsfile", ".github/workflows/ci.yml", ".GitHub/x",
        ".gitlab-ci.yml", ".circleci/config.yml", ".claude/settings.json", "CLAUDE.md", "sub/CODEOWNERS",
        ".gitmodules", ".env", "app/.env.production",
    ],
)  # fmt: skip
def test_protected_files(path):
    """Pipeline, ownership and agent files can't be changed, in any spelling."""
    with pytest.raises(UnsafeChange, match="protected"):
        apply(edit(path))


@pytest.mark.parametrize(
    "path",
    [
        "../secrets",
        "/etc/passwd",
        "a/../../b",
        "a//b",
        "./pricing.py",
        "a/./b",
        "C:\\x",
        "a\nb",
        "",
        "a?ref=x",
    ],
)
def test_odd_paths(path):
    """A path that leaves the repo or is not plain is refused before anything is read."""
    with pytest.raises(UnsafeChange, match="invalid path"):
        apply(edit(path))


@pytest.mark.parametrize(
    "path",
    ["test_pricing.py", "src/PriceTest.java", "tests/data.json", "web/cart.spec.ts", "a/__tests__/b.js"],
)
def test_tests_change_only_for_test_failures(path):
    """A code failure can't be made to pass by editing the test."""
    with pytest.raises(UnsafeChange, match="test"):
        apply(edit(path))
    files = {path: "expected = 1"}
    assert apply(edit(path, "1", "2"), category="test", files=files)[0].new == "expected = 2"


@pytest.mark.parametrize("old, path", [("no such text", "pricing.py"), ("x = 1", "twice.py")])
def test_an_edit_must_match_exactly_once(old, path):
    """Text that is missing or not unique is refused, never guessed."""
    with pytest.raises(UnsafeChange, match="exactly one"):
        apply(edit(path, old, "y"))


def test_windows_line_breaks_are_kept():
    """A file with Windows line breaks still has only those afterwards."""
    changes = apply(edit("windows.txt", "one\ntwo", "one\n2\n2b"))
    assert changes[0].new == "one\r\n2\r\n2b\r\nthree\r\n"


def test_a_change_of_line_breaks_is_visible():
    """The reviewer sees a change that only touches line breaks."""
    changes = apply(edit("windows.txt", "one\r\n", "one\n"))
    assert "-one\r" in make_diff(changes) and changed_lines(changes) == 2


def test_the_end_of_the_file_is_shown_as_git_does():
    """No extra blank line, and a removed last line break is visible."""
    diff = make_diff(apply(edit()))
    assert diff.endswith("+    return sum(cart or [])")
    diff = make_diff(apply(edit(old="sum(cart)\n", new="sum(cart)")))
    assert "No newline at end of file" in diff


def test_size_limits():
    """Too many lines, too many files and very long lines are refused."""
    with pytest.raises(UnsafeChange, match="lines, and the limit"):
        apply(edit("big.py", FILES["big.py"], "x\n"))
    many = {f"f{n}.py": "a" for n in range(SETTINGS["max_files"] + 1)}
    with pytest.raises(UnsafeChange, match="files, and the limit"):
        apply(*(edit(name, "a", "b") for name in many), files=many)
    with pytest.raises(UnsafeChange, match="very long lines"):
        apply(edit(new="z" * 50_000))


def test_no_change_at_all():
    """An edit that puts back the same text is not a fix."""
    with pytest.raises(UnsafeChange, match="changes nothing"):
        apply(edit(new="sum(cart)"))


@pytest.mark.parametrize(
    "new", ['password = "hunter2-hunter2"', "ghp_" + "a" * 36, "https://bob:hunter22@host/x"]
)
def test_no_secrets(new):
    """A change that seems to add a login is refused."""
    with pytest.raises(UnsafeChange, match="password or key"):
        apply(edit(new=new))


@pytest.mark.parametrize("char", ["\u202e", "\u200b", "\x1b", "\ufeff"])
def test_no_hidden_characters(char):
    """A change can't contain text that looks different from what it does."""
    with pytest.raises(UnsafeChange, match="hidden"):
        apply(edit(new=f"sum(cart){char}"))
