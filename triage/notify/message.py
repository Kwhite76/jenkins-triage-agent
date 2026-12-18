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


def versions(ctx: Context, report: dict, no_fix: str = "") -> Iterator[list[Section]]:
    """Make the full message first, then shorter and shorter ones.

    Args:
        ctx: the failed build
        report: the checked report
        no_fix: why auto-fix made no pull request, or empty to leave it out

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

        no_pull = [Section("Auto-fix", (Text(cut(prose(no_fix), step_length // 2)),))] if no_fix else []
        yield [
            Section("Build failed", _build_link(ctx)),
            Section("Category", (Text(report["category"]),)),
            Section("Confidence", (Text(report["confidence"]),)),
            Section("Root cause", (Text(prose(report["root_cause"])),)),
            Section("Top evidence", tuple(evidence)),
            Section("Likely related PRs", tuple(suspects) or (Text("None found."),)),
            *no_pull,
            Section("Next step", (Text(cut(prose(report["suggested_next_step"]), step_length)),)),
        ]


# How long the parts of an auto-fix message may be, longest first. The root
# cause and the links are never cut.
# (explanation or review length, summary length, files or concerns)
FIX_SIZES = [(1000, 300, 8), (600, 300, 5), (300, 200, 3), (120, 100, 1), (60, 60, 0)]


def _pull_link(fix: dict, length: int) -> tuple:
    """Make the link to the pull request and its title.

    Args:
        fix: the checked contents of fix.json
        length: longest title

    Returns:
        The two parts.
    """
    pull = fix["pull"]
    return Link(f"PR #{pull['number']}", safe_url(pull["url"])), Text(cut(prose(fix["title"]), length))


def fix_opened(ctx: Context, report: dict, fix: dict, auto_merge: bool) -> Iterator[list[Section]]:
    """Make the message for a new pull request: what happened, why, and how it is fixed.

    Args:
        ctx: the failed build
        report: the checked report
        fix: the checked contents of fix.json
        auto_merge: whether an approved fix is merged

    Yields:
        The sections of each version, following FIX_SIZES.
    """
    then = "If it approves, the fix is merged at once." if auto_merge else "Then a person can merge it."
    for length, summary, count in FIX_SIZES:
        files = [cut(prose(path), 100) for path in list(fix["files"])[:count]]
        more = len(fix["files"]) - len(files)
        changed = ", ".join([*files, *([f"{more} more"] if more and files else [])])
        where = changed or f"{more} file{'s' if more != 1 else ''}"
        suspects = [
            Link(f"PR #{pr['number']}", safe_url(pr["url"])) for pr in report["suspect_prs"][: max(count, 1)]
        ]
        yield [
            Section("Fix proposed", _build_link(ctx)),
            Section("What happened", (Text(cut(prose(report["summary"]), summary)),)),
            Section("Why it failed", (Text(prose(report["root_cause"])),)),
            Section(
                "How it is fixed", (Text(cut(prose(fix["explanation"]), length)), Text(f"Changes: {where}"))
            ),
            Section("Pull request", _pull_link(fix, summary)),
            Section("Likely related PRs", tuple(suspects) or (Text("None found."),)),
            Section("Next step", (Text(f"A second agent reviews it now. {then} No tests have run on it."),)),
        ]


def fix_finished(ctx: Context, fix: dict) -> Iterator[list[Section]]:
    """Make the message for the end of an auto-fix: merged, or waiting for a person.

    Args:
        ctx: the failed build
        fix: the checked contents of fix.json

    Yields:
        The sections of each version, following FIX_SIZES.
    """
    merged = fix["status"] == "merged"
    review = fix.get("review") or {"summary": "There was no finished review.", "concerns": []}
    if merged:
        step = f"No tests ran before the merge. Check the next build of {fix['base']}."
    else:
        step = "Look at the pull request, then merge or close it."
    for length, reason, count in FIX_SIZES:
        concerns = [Text(cut(prose(f"Note: {text}"), 300)) for text in review["concerns"][:count]]
        why = [] if merged else [Section("Reason", (Text(cut(prose(fix["reason"]), reason)),))]
        yield [
            Section("Fix merged" if merged else "Fix needs a person", _build_link(ctx)),
            Section("Pull request", _pull_link(fix, reason)),
            *why,
            Section("Review", (Text(cut(prose(review["summary"]), length)), *concerns)),
            Section("Next step", (Text(prose(step)),)),
        ]
