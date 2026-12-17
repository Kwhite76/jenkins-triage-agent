"""The message every platform shows: the same fields in the same order."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import quote

from ..context import Context

# An invisible character that breaks up a mention.
ZERO_WIDTH = "\u200b"
# Added where text was shortened.
CUT = " [shortened]"


@dataclass(frozen=True)
class Text:
    """A line of prose."""

    value: str


@dataclass(frozen=True)
class Code:
    """Log or diff lines, shown as is."""

    value: str


@dataclass(frozen=True)
class Link:
    """`label` is always our own wording, never text from the agent."""

    label: str
    url: str


@dataclass(frozen=True)
class Section:
    """One labelled field of the message.

    Attributes:
        label: the field name, always our own wording
        parts: the Text, Code and Link items under it, in order
    """

    label: str
    parts: tuple


def neutralize(text: str) -> str:
    """Break mentions with an invisible character, and drop control characters.

    Args:
        text: untrusted text

    Returns:
        Text that can't notify anyone.
    """
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", text)
    text = re.sub(r"@(?=everyone|here|channel)", "@" + ZERO_WIDTH, text, flags=re.IGNORECASE)
    return re.sub(r"<(?=[@!#]|/?at\b)", "<" + ZERO_WIDTH, text, flags=re.IGNORECASE)


def safe_url(url: str) -> str:
    """Encode characters that could end a link early on any platform.

    Args:
        url: a link that was already checked

    Returns:
        The encoded link.
    """
    return quote(url, safe="%/:?#@!$&'*+,;=~-._")


def prose(text: str) -> str:
    """Prepare a sentence or paragraph from the agent.

    Args:
        text: untrusted text

    Returns:
        The text on one line, with mentions broken.
    """
    return neutralize(" ".join(text.split()))


def cut(text: str, limit: int) -> str:
    """Shorten text and say so.

    Args:
        text: the text
        limit: longest length to keep

    Returns:
        The text, with CUT at the end if it was shortened.
    """
    return text if len(text) <= limit else text[:limit].rstrip() + CUT


def excerpt(text: str, limit: int) -> str:
    """Prepare log or diff lines: at most 12 lines, without blank ones.

    Args:
        text: untrusted text
        limit: longest length to keep

    Returns:
        The lines, with CUT at the end if any were removed.
    """
    lines = [line.rstrip() for line in neutralize(text).splitlines() if line.strip()]
    kept = "\n".join(lines[:12])
    return cut(kept, limit) if len(lines) <= 12 else cut(kept, limit).removesuffix(CUT) + CUT


# Each step removes a little more until the message fits: first the evidence,
# then the PR details, then the next step. Never the root cause or build link.
# (evidence items, excerpt length, PRs, PR text length, next step length)
SIZES = [
    (3, 1000, 5, 500, 600),
    (3, 500, 5, 500, 600),
    (3, 200, 5, 500, 600),
    (2, 120, 5, 500, 600),
    (1, 120, 5, 500, 600),
    (1, 0, 5, 300, 600),
    (0, 0, 3, 200, 600),
    (0, 0, 1, 80, 200),
]


def _build_link(ctx: Context) -> tuple:
    """Make the job name and build link that start every message.

    Args:
        ctx: the failed build

    Returns:
        The two parts.
    """
    return Text(f"{prose(ctx.job)} #{ctx.build}"), Link("Open build", safe_url(ctx.build_url))


def failed(ctx: Context, reason: str) -> list[Section]:
    """Make the short message for a triage that did not work.

    Args:
        ctx: the failed build
        reason: what went wrong, without secrets

    Returns:
        The sections to show.
    """
    return [
        Section("Triage failed", _build_link(ctx)),
        Section("Reason", (Text(cut(prose(reason), 300)),)),
        Section("Next step", (Text("Check the build log by hand."),)),
    ]


def versions(ctx: Context, report: dict) -> Iterator[list[Section]]:
    """Make the full message first, then shorter and shorter ones.

    Args:
        ctx: the failed build
        report: the checked report

    Yields:
        The sections of each version, following SIZES.
    """
    for items, length, prs, pr_length, step_length in SIZES:
        evidence = []
        for item in report["evidence"][:items]:
            evidence.append(Text(cut(prose(item["source"]), 150)))
            if length:
                evidence.append(Code(excerpt(item["excerpt"], length)))
            evidence.append(Link("Open evidence", safe_url(item["link"])))
        if not evidence:
            gone = "Too long to show here. See the build log." if report["evidence"] else "None."
            evidence = [Text(gone)]

        suspects = []
        for pr in report["suspect_prs"][:prs]:
            suspects.append(Link(f"PR #{pr['number']}", safe_url(pr["url"])))
            detail = f"{pr['title']} ({pr['file']}): {pr['reason']}"
            suspects.append(Text(cut(prose(detail), pr_length)))

        yield [
            Section("Build failed", _build_link(ctx)),
            Section("Category", (Text(report["category"]),)),
            Section("Confidence", (Text(report["confidence"]),)),
            Section("Root cause", (Text(prose(report["root_cause"])),)),
            Section("Top evidence", tuple(evidence)),
            Section("Likely related PRs", tuple(suspects) or (Text("None found."),)),
            Section("Next step", (Text(cut(prose(report["suggested_next_step"]), step_length)),)),
        ]
