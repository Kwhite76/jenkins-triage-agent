"""Check a proposed change and work out the new files. Nothing is written here.

The fixing agent only returns text. This file decides whether that text may
become a commit, so every limit is here, in code, and not in a prompt.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatchcase

from .redact import MASK, redact

# A plain path inside the repo, such as src/app/main.py
PATH = re.compile(r"[\w.@+-]+(/[\w.@+ -]+)*", re.ASCII)

# A longer diff is refused, however few lines it has. It must fit in one prompt.
MAX_DIFF_CHARS = 40_000
# Control characters and the ones that make text look different from what it is.
HIDDEN = re.compile(r"[\x00-\x08\x0e-\x1f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


class UnsafeChange(ValueError):
    """The change breaks a limit. The message is safe to show."""


@dataclass(frozen=True)
class FileChange:
    """One file, before and after.

    Attributes:
        path: path inside the repo
        old: the content now
        new: the content after the fix
    """

    path: str
    old: str
    new: str


def matches(path: str, patterns: list[str]) -> bool:
    """Compare a path with a list of patterns, ignoring upper and lower case.

    Args:
        path: path inside the repo
        patterns: such as ".github/*". A star also matches slashes

    Returns:
        True if any pattern fits the path or its file name.
    """
    path = path.lower()
    name = path.rsplit("/", 1)[-1]
    return any(fnmatchcase(path, p.lower()) or fnmatchcase(name, p.lower()) for p in patterns)


def check_path(path: str, category: str, settings: dict) -> None:
    """Refuse files that the agent may never change.

    Args:
        path: path from the agent
        category: the kind of failure, from the triage
        settings: the autofix part of triage.json

    Raises:
        UnsafeChange: if the path is odd, protected, or a test in a failure that is not about tests
    """
    if not PATH.fullmatch(path) or any(part in ("", ".", "..") for part in path.split("/")):
        raise UnsafeChange("the fix names an invalid path")
    if matches(path, settings["protected_files"]):
        raise UnsafeChange(f"the fix would change {path}, which is protected")
    if category != "test" and matches(path, settings["test_files"]):
        raise UnsafeChange(f"the fix would change a test ({path}) for a {category} failure")


def replace_once(content: str, old: str, new: str, path: str) -> str:
    """Apply one edit.

    Args:
        content: the file so far
        old: text to replace
        new: text to put there
        path: file name, for the message

    Returns:
        The new content.

    Raises:
        UnsafeChange: if the old text is not there exactly once
    """
    if "\r\n" in content and "\r\n" not in old:
        # The agent sees plain line breaks, also for a file with Windows ones.
        old, new = old.replace("\n", "\r\n"), new.replace("\r\n", "\n").replace("\n", "\r\n")
    found = content.count(old)
    if found != 1:
        raise UnsafeChange(f"an edit to {path} matches {found} places, and it must match exactly one")
    return content.replace(old, new)


def apply_edits(
    edits: list[dict], category: str, settings: dict, read_file: Callable[[str], str]
) -> list[FileChange]:
    """Work out the new files, and refuse anything outside the limits.

    Args:
        edits: path, old_text and new_text of each edit, in the right format
        category: the kind of failure, from the triage
        settings: the autofix part of triage.json
        read_file: returns a file's content at the failing commit

    Returns:
        Each changed file.

    Raises:
        UnsafeChange: if any limit is broken
    """
    before: dict[str, str] = {}
    after: dict[str, str] = {}
    for edit in edits:
        path = edit["path"]
        if path not in before:
            check_path(path, category, settings)
            before[path] = after[path] = read_file(path)
        after[path] = replace_once(after[path], edit["old_text"], edit["new_text"], path)
    changes = [FileChange(p, before[p], after[p]) for p in before if before[p] != after[p]]
    if not changes:
        raise UnsafeChange("the fix changes nothing")
    if len(changes) > settings["max_files"]:
        raise UnsafeChange(f"the fix changes {len(changes)} files, and the limit is {settings['max_files']}")
    lines = changed_lines(changes)
    if lines > settings["max_changed_lines"]:
        raise UnsafeChange(f"the fix changes {lines} lines, and the limit is {settings['max_changed_lines']}")
    if len(make_diff(changes)) > MAX_DIFF_CHARS:
        raise UnsafeChange("the fix changes very long lines, so it can't be reviewed well")
    for change in changes:
        if redact(change.new).count(MASK) > redact(change.old).count(MASK):
            raise UnsafeChange(f"the fix seems to add a password or key to {change.path}")
        if len(HIDDEN.findall(change.new)) > len(HIDDEN.findall(change.old)):
            raise UnsafeChange(f"the fix adds hidden characters to {change.path}")
    return changes


def split_lines(text: str) -> list[str]:
    """Split text for a diff, and mark a missing line break at the end the way Git does.

    Args:
        text: a file's content

    Returns:
        Its lines.
    """
    *lines, last = text.split("\n")
    return [*lines, f"{last}\n\\ No newline at end of file"] if last else lines


def diff_lines(change: FileChange) -> list[str]:
    """Compare one file before and after.

    Lines are split only at a plain line break, so a change to any other kind shows up too.

    Args:
        change: the changed file

    Returns:
        The lines of a unified diff. The first two name the file.
    """
    old, new = split_lines(change.old), split_lines(change.new)
    return list(difflib.unified_diff(old, new, f"a/{change.path}", f"b/{change.path}", lineterm=""))


def make_diff(changes: list[FileChange]) -> str:
    """Show the changes the way Git does.

    Args:
        changes: the changed files

    Returns:
        A unified diff.
    """
    return "\n".join(line for change in changes for line in diff_lines(change))


def changed_lines(changes: list[FileChange]) -> int:
    """Count added and removed lines.

    Args:
        changes: the changed files

    Returns:
        The number of lines.
    """
    return sum(line[:1] in ("+", "-") for change in changes for line in diff_lines(change)[2:])
