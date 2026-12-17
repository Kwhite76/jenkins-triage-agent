"""Skip a failure that was already reported: same job, same first error.

This runs before Claude, so a repeat costs nothing. If anything here goes
wrong the triage goes ahead, because a duplicate beats a missed failure.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path

from .context import Context

# Stop reading a log after this much.
MAX_LOG_BYTES = 50_000_000
# What an error line looks like.
ERROR = re.compile(
    r"\bERROR\b|\bFATAL\b|\bFAILED\b|\bFAILURE\b|\w(?:Exception|Error)\b|\bfatal:|\berror:|"
    r"No space left|Killed\b|command not found|exit code [1-9]"
)


def normalize(line: str) -> str:
    """Remove what differs between two runs of the same failure, such as times and hashes.

    Args:
        line: one log line

    Returns:
        The line with numbers, hashes and workspace paths replaced by #.
    """
    line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line)
    line = re.sub(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,}\b", "#", line, flags=re.IGNORECASE)
    line = re.sub(r"workspace/\S*?(?=[/\s:]|$)", "workspace/#", line)
    line = re.sub(r"\d+", "#", line)
    return " ".join(line.split())[:500]


def first_error(lines: Iterable[str]) -> str | None:
    """Find the first line that looks like an error.

    Args:
        lines: log lines in order

    Returns:
        That line, normalized, or None if there is no clear error.
    """
    return next((normalize(line) for line in lines if ERROR.search(line)), None)


def read_log(ctx: Context) -> Iterable[str]:
    """Stream the build's console log from Jenkins, up to MAX_LOG_BYTES.

    Args:
        ctx: the failed build

    Yields:
        One log line at a time.
    """
    # Imported here because the notifier package also uses this one.
    from .notify.base import NoRedirect

    login = f"{os.environ['JENKINS_USER']}:{os.environ['JENKINS_API_TOKEN']}"
    headers = {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()}
    request = urllib.request.Request(ctx.build_url + "consoleText", headers=headers)
    seen = 0
    with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as answer:
        while seen < MAX_LOG_BYTES and (line := answer.readline(100_000)):
            seen += len(line)
            yield line.decode("utf-8", "replace")


def fingerprint(ctx: Context) -> str | None:
    """Make a short ID for this job and its first error.

    Args:
        ctx: the failed build

    Returns:
        The ID, or None if the log can't be read or shows no clear error.
    """
    try:
        error = first_error(read_log(ctx))
    except (OSError, KeyError, ValueError) as exc:
        print(f"dedupe skipped: {type(exc).__name__}", file=sys.stderr)
        return None
    return hashlib.sha256(f"{ctx.job}\n{error}".encode()).hexdigest()[:32] if error else None


class Seen:
    """Which failures were reported, in one small file shared by runs on this node.

    Attributes:
        path: the JSON file
        window: how long an entry counts, in seconds
    """

    def __init__(self, folder: Path, window_hours: float):
        """Set up the store. Nothing is written yet.

        Args:
            folder: folder for the file, created when first used
            window_hours: how long a failure counts as a repeat
        """
        self.path = Path(folder) / "seen.json"
        self.window = window_hours * 3600

    @contextmanager
    def _open(self):
        """Lock the file, load it without expired entries, and save it on the way out.

        A damaged file is treated as empty.

        Yields:
            The entries, which the caller may change.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                entries = json.loads(self.path.read_text("utf-8"))
                now = time.time()
                entries = {k: v for k, v in entries.items() if now - v["time"] < self.window}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                entries = {}
            yield entries
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(entries), "utf-8")
            temporary.replace(self.path)

    def claim(self, key: str, build_url: str) -> str | None:
        """Record this failure, unless it is already there.

        Args:
            key: the ID from fingerprint
            build_url: link to this build

        Returns:
            None if it is new, or the link of the build that was reported first.
        """
        with self._open() as entries:
            if key in entries:
                return entries[key]["build_url"]
            entries[key] = {"time": time.time(), "build_url": build_url}
            return None

    def release(self, key: str) -> None:
        """Forget a failure that was never reported, so the next one is triaged.

        Args:
            key: the ID from fingerprint
        """
        with self._open() as entries:
            entries.pop(key, None)


def store(config: dict) -> Seen | None:
    """Open the store in the folder named by TRIAGE_STATE_DIR.

    Args:
        config: the settings from load_config

    Returns:
        The store, or None if the variable is not set, which turns dedupe off.
    """
    folder = os.environ.get("TRIAGE_STATE_DIR")
    return Seen(Path(folder), config["dedupe"]["window_hours"]) if folder else None


if __name__ == "__main__":
    # python3 -m triage.dedupe out/result.json: release it, because nobody was told.
    from .context import load_config

    dedupe_key = json.loads(Path(sys.argv[1]).read_text("utf-8")).get("dedupe_key")
    seen = store(load_config())
    if dedupe_key and seen:
        seen.release(dedupe_key)
        print("released, the next failure will be triaged")
