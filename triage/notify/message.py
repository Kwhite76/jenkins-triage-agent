"""The message every platform shows: the same fields in the same order."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import quote

from ..context import Context

ZERO_WIDTH = "\u200b"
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
    label: str
    parts: tuple


def neutralize(text: str) -> str:
    """Break mentions with an invisible character, and drop control characters."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", text)
    text = re.sub(r"@(?=everyone|here|channel)", "@" + ZERO_WIDTH, text, flags=re.IGNORECASE)
    return re.sub(r"<(?=[@!#]|/?at\b)", "<" + ZERO_WIDTH, text, flags=re.IGNORECASE)


def safe_url(url: str) -> str:
    """Encode characters that could end a link early on any platform."""
    return quote(url, safe="%/:?#@!$&'*+,;=~-._")


def prose(text: str) -> str:
    return neutralize(" ".join(text.split()))


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + CUT


def excerpt(text: str, limit: int) -> str:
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
    return Text(f"{prose(ctx.job)} #{ctx.build}"), Link("Open build", safe_url(ctx.build_url))


def failed(ctx: Context, reason: str) -> list[Section]:
    return [
        Section("Triage failed", _build_link(ctx)),
        Section("Reason", (Text(cut(prose(reason), 300)),)),
        Section("Next step", (Text("Check the build log by hand."),)),
    ]


def versions(ctx: Context, report: dict) -> Iterator[list[Section]]:
    """The full message first, then shorter and shorter ones."""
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
