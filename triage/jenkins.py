"""The one thing the harness asks Jenkins itself: how a test build ended, and what it tested."""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from urllib.parse import quote

from .notify.base import NoRedirect

# Only these fields are asked for.
FIELDS = "building,result,actions[lastBuiltRevision[SHA1]]"


class JenkinsError(Exception):
    """Jenkins gave no useful answer. The message is safe to show."""


def read_build(build_url: str) -> dict:
    """Read a finished or running build, with the account that can only read.

    Args:
        build_url: address of the build, ending in a slash

    Returns:
        building, result, and commits: every commit that the build checked out.

    Raises:
        JenkinsError: if Jenkins refuses or does not answer
    """
    login = f"{os.environ.get('JENKINS_USER', '')}:{os.environ.get('JENKINS_API_TOKEN', '')}"
    headers = {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()}
    request = urllib.request.Request(f"{build_url}api/json?tree={quote(FIELDS)}", headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as answer:
            page = json.loads(answer.read())
    except urllib.error.HTTPError as exc:
        raise JenkinsError(f"Jenkins answered {exc.code} for the test build") from None
    except (OSError, ValueError) as exc:
        raise JenkinsError(f"Jenkins gave no answer about the test build ({type(exc).__name__})") from None
    checkouts = [(action or {}).get("lastBuiltRevision") or {} for action in page.get("actions") or []]
    return {
        "building": bool(page.get("building")),
        "result": page.get("result"),
        "commits": {checkout["SHA1"] for checkout in checkouts if checkout.get("SHA1")},
    }
