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


# What a section is about, and its color. Every platform uses the same meaning:
# red is the problem, orange the cause, blue a change, purple pull requests,
# grey proof, green good news and yellow what to do now.
COLORS = {
    "problem": "#D13438",
    "cause": "#F7630C",
    "change": "#0F6CBD",
    "pulls": "#8764B8",
    "proof": "#8A8886",
    "good": "#107C10",
    "next": "#FFB900",
}
# A dot in the title's color, because not every platform can color a title.
DOTS = {"problem": "🔴", "cause": "🟠", "change": "🔵", "proof": "⚪", "good": "🟢"}


@dataclass(frozen=True)
class Text:
    """A line of prose."""

    value: str


@dataclass(frozen=True)
class Code:
    """Log or diff lines, shown as is.

    Attributes:
        value: the lines
        diff: True if they are from a diff, so that a platform may color them
    """

    value: str
    diff: bool = False


@dataclass(frozen=True)
class Link:
    """A link, with text after it.

    Attributes:
        label: always our own wording, never text from the agent
        url: where it goes
        note: shown after the link, may come from the agent
    """

    label: str
    url: str
    note: str = ""


@dataclass(frozen=True)
class Section:
    """One labelled and colored part of the message. The first one is the title.

    Attributes:
        label: the heading, always our own wording
        parts: the Text, Code and Link items under it, in order
        tone: what it is about, a key of COLORS
    """

    label: str
    parts: tuple
    tone: str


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


def _title(ctx: Context, label: str, tone: str) -> Section:
    """Make the title that starts every message, with the job name and build link.

    Args:
        ctx: the failed build
        label: what happened, in two or three words
        tone: a key of COLORS and DOTS

    Returns:
        The section.
    """
    name = Text(f"{prose(ctx.job)} #{ctx.build}")
    return Section(label, (name, Link("Open build", safe_url(ctx.build_url))), tone)


def _pull(pr: dict, note: str, length: int) -> Link:
    """Make the line for one pull request.

    Args:
        pr: its number, title and url
        note: what to say about it
        length: longest text after the link

    Returns:
        The link, with the title and note after it.
    """
    text = f"{pr['title']}: {note}" if note else pr["title"]
    return Link(f"PR #{pr['number']}", safe_url(pr["url"]), cut(prose(text), length))


def _change_before(report: dict, count: int, length: int) -> Section:
    """Show the changes that probably caused the failure.

    Args:
        report: the checked report
        count: most pull requests to show
        length: longest text for each

    Returns:
        The section.
    """
    found = [_pull(pr, f"{pr['reason']} ({pr['file']})", length) for pr in report["suspect_prs"][:count]]
    none = Text("No change was found that explains this failure.")
    return Section("What changed before it failed", tuple(found) or (none,), "change")


def _recent_pulls(report: dict, count: int, length: int) -> Section:
    """Show which other pull requests were looked at, and why they were ruled out.

    Args:
        report: the checked report, with prs_checked from the harness
        count: most pull requests to show
        length: longest text for each

    Returns:
        The section.
    """
    label = "Other recent PRs checked"
    if not report.get("prs_checked"):
        return Section(label, (Text("The repo's pull requests were not checked."),), "pulls")
    others = report["other_prs"]
    parts = [_pull(pr, pr["reason"], length) for pr in others[:count]]
    if len(others) > count:
        parts.append(Text(f"{len(others) - count} more were ruled out."))
    return Section(label, tuple(parts) or (Text("No others needed a closer look."),), "pulls")


# Each step removes a little more until the message fits: first the evidence,
# then the PR details, then the next step. Never the root cause or build link.
# (evidence items, excerpt length, PRs, PR text length, other PRs, next step length)
SIZES = [
    (3, 1000, 5, 600, 5, 600),
    (3, 500, 5, 600, 5, 600),
    (2, 200, 5, 600, 3, 600),
    (1, 120, 5, 400, 3, 600),
    (1, 0, 3, 300, 1, 600),
    (0, 0, 2, 200, 0, 600),
    (0, 0, 1, 80, 0, 200),
]


def failed(ctx: Context, reason: str) -> list[Section]:
    """Make the short message for a triage that did not work.

    Args:
        ctx: the failed build
        reason: what went wrong, without secrets

    Returns:
        The sections to show.
    """
    return [
        _title(ctx, "Triage failed", "proof"),
        Section("What happened", (Text("The build failed, and its cause could not be found."),), "problem"),
        Section("Why the triage failed", (Text(cut(prose(reason), 300)),), "cause"),
        Section("What changed before it failed", (Text("Not known."),), "change"),
        Section("Next step", (Text("Check the build log by hand."),), "next"),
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
    for items, length, prs, pr_length, others, step_length in SIZES:
        evidence = []
        for item in report["evidence"][:items]:
            evidence.append(Text(cut(prose(item["source"]), 150)))
            if length:
                evidence.append(Code(excerpt(item["excerpt"], length)))
            evidence.append(Link("Open evidence", safe_url(item["link"])))
        if not evidence:
            gone = "Too long to show here. See the build log." if report["evidence"] else "None."
            evidence = [Text(gone)]
        fix = Section("Auto-fix", (Text(cut(prose(no_fix), step_length // 2)),), "change")
        rating = Text(f"Category: {report['category']}. Confidence: {report['confidence']}.")
        yield [
            _title(ctx, "Build failed", "problem"),
            Section("What happened", (Text(cut(prose(report["summary"]), step_length)), rating), "problem"),
            Section("Why it failed", (Text(prose(report["root_cause"])),), "cause"),
            _change_before(report, prs, pr_length),
            _recent_pulls(report, others, pr_length // 2),
            Section("Evidence", tuple(evidence), "proof"),
            *([fix] if no_fix else []),
            Section("Next step", (Text(cut(prose(report["suggested_next_step"]), step_length)),), "next"),
        ]


# How long the parts of an auto-fix message may be, longest first. The root
# cause and the links are never cut.
# (explanation or review length, summary length, diff length, files or concerns, other PRs)
FIX_SIZES = [
    (1000, 300, 1000, 8, 5),
    (1000, 300, 400, 5, 3),
    (600, 300, 200, 5, 1),
    (300, 200, 0, 3, 0),
    (120, 100, 0, 1, 0),
    (60, 60, 0, 0, 0),
]


def _what_the_fix_changes(fix: dict, length: int, title: int, diff: int, count: int) -> Section:
    """Show the pull request, what it changes and the changed lines.

    Args:
        fix: the checked contents of fix.json
        length: longest explanation
        title: longest title
        diff: longest diff, or 0 to leave it out
        count: most file names to show

    Returns:
        The section.
    """
    files = [cut(prose(path), 100) for path in list(fix["files"])[:count]]
    more = len(fix["files"]) - len(files)
    if more and files:
        files.append(f"{more} more")
    changed = ", ".join(files) or f"{more} file{'s' if more != 1 else ''}"
    parts = [_pull(fix["pull"] | {"title": fix["title"]}, "", title)]
    parts += [Text(cut(prose(fix["explanation"]), length)), Text(f"Changed: {changed}")]
    lines = [x for x in str(fix.get("diff", "")).split("\n") if not x.startswith(("--- a/", "+++ b/", "@@ "))]
    if diff and any(lines):
        parts.append(Code(excerpt("\n".join(lines), diff), diff=True))
    return Section("What the fix changes", tuple(parts), "good")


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
    if fix.get("test_job"):
        step = f"The tests run on it now. If they pass, a second agent reviews it. {then}"
    else:
        step = "A second agent reviews it now. No test job is set for this repo, so a person has to merge it."
    for length, summary, diff, count, others in FIX_SIZES:
        yield [
            _title(ctx, "Fix proposed", "change"),
            Section("What happened", (Text(cut(prose(report["summary"]), summary)),), "problem"),
            Section("Why it failed", (Text(prose(report["root_cause"])),), "cause"),
            _change_before(report, max(count, 1), summary),
            _recent_pulls(report, others, summary),
            _what_the_fix_changes(fix, length, summary, diff, count),
            Section("Next step", (Text(step),), "next"),
        ]


def _tests(fix: dict) -> Section:
    """Show how the tests of the fix ended.

    Args:
        fix: the checked contents of fix.json

    Returns:
        The section.
    """
    tests = fix.get("tests")
    if not tests:
        why = "The tests did not finish." if fix.get("test_job") else "No test job is set for this repo."
        return Section("Tests", (Text(why),), "problem")
    passed = tests["result"] == "SUCCESS"
    note = "Passed on this fix." if passed else f"Ended as {prose(tests['result'])} on this fix."
    link = Link(f"Test build #{tests['build']}", safe_url(tests["url"]), cut(note, 100))
    return Section("Tests", (link,), "good" if passed else "problem")


def fix_finished(ctx: Context, report: dict, fix: dict) -> Iterator[list[Section]]:
    """Make the message for the end of an auto-fix: merged, or waiting for a person.

    Args:
        ctx: the failed build
        report: the checked report
        fix: the checked contents of fix.json

    Yields:
        The sections of each version, following FIX_SIZES.
    """
    merged = fix["status"] == "merged"
    review = fix.get("review") or {"summary": "There was no finished review.", "concerns": []}
    if merged:
        step = f"Nothing to do. The next build of {fix['base']} should pass."
    else:
        step = "Look at the pull request, then merge or close it."
    for length, summary, diff, count, _ in FIX_SIZES:
        notes = [f"Wrong in the description: {text}" for text in review.get("false_claims", [])]
        notes += [f"Note: {text}" for text in review["concerns"]]
        concerns = [Text(cut(prose(note), 300)) for note in notes[:count]]
        held = Section(
            "Why it was not merged", (Text(cut(prose(fix.get("reason", "")), summary)),), "problem"
        )
        verdict = (Text(cut(prose(review["summary"]), length)), *concerns)
        yield [
            _title(ctx, "Fix merged" if merged else "Fix needs a person", "good" if merged else "cause"),
            Section("What happened", (Text(cut(prose(report["summary"]), summary)),), "problem"),
            Section("Why it failed", (Text(prose(report["root_cause"])),), "cause"),
            _change_before(report, max(count, 1), summary),
            _what_the_fix_changes(fix, length, summary, diff, count),
            *([] if merged else [held]),
            _tests(fix),
            Section("Review", verdict, "proof"),
            Section("Next step", (Text(prose(step)),), "next"),
        ]
