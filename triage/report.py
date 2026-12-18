"""Validate the agent's report. The agent's output is untrusted."""

from __future__ import annotations

import copy
import json
import re
from urllib.parse import unquote

import jsonschema

from .context import ROOT

# A link anywhere in text.
_URL = re.compile(r"\bhttps?://[^\s<>\"'`)\]}]+", re.IGNORECASE)


class InvalidReport(ValueError):
    """The agent's report can't be used. The message is safe to show."""


def load_schema() -> dict:
    """Read the output schema. The runner also gives it to Claude Code.

    Returns:
        The JSON Schema as a dict.
    """
    return json.loads((ROOT / "config" / "output.schema.json").read_text("utf-8"))


def is_allowed_link(url: str, prefixes: tuple[str, ...]) -> bool:
    """Check that a link stays within the allowed places.

    Args:
        url: the link from the agent
        prefixes: allowed places, from link_prefixes

    Returns:
        True if the link may be shown.
    """
    # A browser resolves "..", so it could climb out of an allowed prefix.
    climbs = ".." in unquote(url) or "\\" in url or re.search(r"\s", url)
    return not climbs and url.lower().startswith(prefixes)


def _defang(text: str, prefixes: tuple[str, ...]) -> str:
    """Make links to unknown sites unclickable, so a log line can't plant one.

    Args:
        text: text from the agent
        prefixes: allowed places, from link_prefixes

    Returns:
        The text, with http changed to hxxp in unknown links.
    """

    def swap(match: re.Match) -> str:
        """Rewrite one link if it is not allowed.

        Args:
            match: the link that was found

        Returns:
            The link, changed if needed.
        """
        url = match.group()
        return url if is_allowed_link(url, prefixes) else "hxxp" + url[4:]

    return _URL.sub(swap, text)


def check_format(report) -> None:
    """Check the report against the schema.

    Args:
        report: the agent's structured output

    Raises:
        InvalidReport: if it breaks the schema
    """
    try:
        jsonschema.validate(report, load_schema())
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "report"
        raise InvalidReport(f"schema check failed at {where}") from None


def validate_report(report, prefixes: tuple[str, ...]) -> dict:
    """Check the report and drop anything that points outside the allowed places.

    Args:
        report: the agent's structured output
        prefixes: allowed places, from link_prefixes

    Returns:
        A cleaned copy.

    Raises:
        InvalidReport: if it breaks the schema, or names a cause with no usable evidence
    """
    check_format(report)
    clean = copy.deepcopy(report)
    clean["evidence"] = [
        e for e in clean["evidence"] if e["excerpt"].strip() and is_allowed_link(e["link"], prefixes)
    ]
    clean["suspect_prs"] = [p for p in clean["suspect_prs"] if is_allowed_link(p["url"], prefixes)]
    if clean["category"] != "unknown" and not clean["evidence"]:
        raise InvalidReport("a cause was given with no usable evidence")
    if clean["category"] == "unknown":
        # "Unknown, high confidence" reads like a contradiction in a chat message.
        clean["confidence"] = "low"

    for key in ("summary", "root_cause", "suggested_next_step"):
        clean[key] = _defang(clean[key], prefixes)
    for item in clean["evidence"]:
        item["source"] = _defang(item["source"], prefixes)
        item["excerpt"] = _defang(item["excerpt"], prefixes)
    for pr in clean["suspect_prs"]:
        for key in ("title", "file", "reason"):
            pr[key] = _defang(pr[key], prefixes)
    return clean
