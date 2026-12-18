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


def load_schema(name: str = "output") -> dict:
    """Read a schema. The runner also gives it to Claude Code.

    Args:
        name: output for a triage, fix for a proposed fix, or review

    Returns:
        The JSON Schema as a dict.
    """
    return json.loads((ROOT / "config" / f"{name}.schema.json").read_text("utf-8"))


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


def defang(text: str, prefixes: tuple[str, ...]) -> str:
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


def check_format(report, name: str = "output") -> None:
    """Check the report against the schema.

    Args:
        report: the agent's structured output
        name: the schema's name, see load_schema

    Raises:
        InvalidReport: if it breaks the schema
    """
    try:
        jsonschema.validate(report, load_schema(name))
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
    for key in ("suspect_prs", "other_prs"):
        clean[key] = [pr for pr in clean[key] if is_allowed_link(pr["url"], prefixes)]
    # A PR can't be both. The suspicion wins, because hiding one costs more.
    suspects = {pr["number"] for pr in clean["suspect_prs"]}
    clean["other_prs"] = [pr for pr in clean["other_prs"] if pr["number"] not in suspects]
    if clean["category"] != "unknown" and not clean["evidence"]:
        raise InvalidReport("a cause was given with no usable evidence")
    if clean["category"] == "unknown":
        # "Unknown, high confidence" reads like a contradiction in a chat message.
        clean["confidence"] = "low"

    for key in ("summary", "root_cause", "suggested_next_step"):
        clean[key] = defang(clean[key], prefixes)
    for item in clean["evidence"]:
        item["source"] = defang(item["source"], prefixes)
        item["excerpt"] = defang(item["excerpt"], prefixes)
    for pr in clean["suspect_prs"] + clean["other_prs"]:
        for key in {"title", "file", "reason"} & pr.keys():
            pr[key] = defang(pr[key], prefixes)
    return clean
