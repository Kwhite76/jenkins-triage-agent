"""Validate the agent's report. The agent's output is untrusted."""

from __future__ import annotations

import copy
import json
import re
from urllib.parse import unquote

import jsonschema

from .context import ROOT

_URL = re.compile(r"\bhttps?://[^\s<>\"'`)\]}]+", re.IGNORECASE)


class InvalidReport(ValueError):
    pass


def load_schema() -> dict:
    return json.loads((ROOT / "config" / "output.schema.json").read_text("utf-8"))


def is_allowed_link(url: str, prefixes: tuple[str, ...]) -> bool:
    # A browser resolves "..", so it could climb out of an allowed prefix.
    climbs = ".." in unquote(url) or "\\" in url or re.search(r"\s", url)
    return not climbs and url.lower().startswith(prefixes)


def _defang(text: str, prefixes: tuple[str, ...]) -> str:
    """Make links to unknown sites unclickable, so a log line can't plant one."""

    def swap(match: re.Match) -> str:
        url = match.group()
        return url if is_allowed_link(url, prefixes) else "hxxp" + url[4:]

    return _URL.sub(swap, text)


def validate_report(report, prefixes: tuple[str, ...]) -> dict:
    """Return a cleaned copy, or raise InvalidReport."""
    try:
        jsonschema.validate(report, load_schema())
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "report"
        raise InvalidReport(f"schema check failed at {where}") from None

    clean = copy.deepcopy(report)
    clean["evidence"] = [
        e for e in clean["evidence"] if e["excerpt"].strip() and is_allowed_link(e["link"], prefixes)
    ]
    clean["suspect_prs"] = [p for p in clean["suspect_prs"] if is_allowed_link(p["url"], prefixes)]
    if clean["category"] != "unknown" and not clean["evidence"]:
        raise InvalidReport("a cause was given with no usable evidence")

    for key in ("summary", "root_cause", "suggested_next_step"):
        clean[key] = _defang(clean[key], prefixes)
    for item in clean["evidence"]:
        item["source"] = _defang(item["source"], prefixes)
        item["excerpt"] = _defang(item["excerpt"], prefixes)
    for pr in clean["suspect_prs"]:
        for key in ("title", "file", "reason"):
            pr[key] = _defang(pr[key], prefixes)
    return clean
