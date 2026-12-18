"""Check that each excerpt really came from something the agent read.

The audit hook saves what Jenkins and GitHub returned during the run. An
excerpt line that appears in none of it is removed, so the agent can't pass off
its own words as evidence. The saved text is deleted when the run ends.
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from collections.abc import Iterator
from pathlib import Path

# Where an agent may leave something out: a removed secret, or a cut.
GAP = re.compile(r"\[REDACTED\]|\.\.\.|…")
# A line number that the agent put in front of a line.
LINE_NUMBER = re.compile(r"^\s*\d+\s*[:|]\s?")


def squeeze(text: str) -> str:
    """Make spacing uniform, so only the words have to match.

    Args:
        text: one line

    Returns:
        The line with single spaces and none at the ends.
    """
    return " ".join(text.split())


def strings(value) -> Iterator[str]:
    """Find all text in a tool's answer, including JSON packed inside a string.

    Args:
        value: any JSON value

    Yields:
        Each piece of text, both packed and unpacked.
    """
    if isinstance(value, str):
        yield value
        if value.lstrip()[:1] in ("{", "["):
            try:
                yield from strings(json.loads(value))
            except ValueError:
                pass
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def save_seen(folder: Path, answer) -> None:
    """Save what a tool returned. The audit hook calls this.

    Args:
        folder: folder for this run
        answer: the tool's answer
    """
    folder.mkdir(parents=True, exist_ok=True)
    lines = (squeeze(line) for text in strings(answer) for line in text.splitlines())
    text = "\n".join(line for line in lines if line)
    (folder / f"{uuid.uuid4().hex}.txt").write_text(text, "utf-8", errors="replace")


def load_seen(folder: Path) -> str:
    """Read everything the agent was shown in this run.

    Args:
        folder: folder for this run

    Returns:
        All of it as one text.
    """
    return "\n".join(p.read_text("utf-8") for p in sorted(folder.glob("*.txt")))


def confirm_line(line: str, seen: str) -> str | None:
    """Look for one excerpt line in what the agent was shown.

    Args:
        line: the line from the report
        seen: the text from load_seen

    Returns:
        The line, without a line number the agent added, or None if it was never shown.
    """
    for candidate in (line, LINE_NUMBER.sub("", line, count=1)):
        parts = [squeeze(part) for part in GAP.split(candidate)]
        parts = [part for part in parts if part]
        if parts and all(part in seen for part in parts):
            return candidate
    return None


def confirm_evidence(report: dict, seen: str) -> tuple[dict, int]:
    """Keep only the excerpt lines that the agent was really shown.

    Args:
        report: the agent's report, already in the right format
        seen: the text from load_seen

    Returns:
        A cleaned copy, and how many lines were removed. Evidence with no lines left is dropped.
    """
    clean, removed = copy.deepcopy(report), 0
    for item in clean["evidence"]:
        lines = [line for line in item["excerpt"].splitlines() if line.strip()]
        kept = [found for line in lines if (found := confirm_line(line, seen)) is not None]
        removed += len(lines) - len(kept)
        item["excerpt"] = "\n".join(kept)
    clean["evidence"] = [item for item in clean["evidence"] if item["excerpt"]]
    return clean, removed


def confirm_pulls(report: dict, seen: str) -> dict:
    """Keep only the pull requests that a tool really returned.

    Args:
        report: the agent's report, already in the right format
        seen: the text from load_seen

    Returns:
        A cleaned copy.
    """
    clean = copy.deepcopy(report)
    for key in ("suspect_prs", "other_prs"):
        clean[key] = [
            pr for pr in clean[key] if re.search(rf"(?:number\W{{1,4}}|/pull/|#){pr['number']}\b", seen)
        ]
    return clean
