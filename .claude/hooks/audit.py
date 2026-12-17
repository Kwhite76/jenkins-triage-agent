"""PostToolUse hook: append each tool call to the audit log, with secrets removed.

One JSON object per line: time, event (used, failed or denied), agent, tool, args.
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from triage.redact import redact_all  # noqa: E402

# Longest argument to keep in the log.
MAX_TEXT = 500


def shorten(value):
    """Cut long strings, including those inside lists and dicts.

    Args:
        value: any JSON value

    Returns:
        The same value with each string cut to MAX_TEXT characters.
    """
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return f"{value[:MAX_TEXT]}... ({len(value)} characters)"
    if isinstance(value, list):
        return [shorten(v) for v in value]
    if isinstance(value, dict):
        return {k: shorten(v) for k, v in value.items()}
    return value


def record(event: str, call: dict) -> None:
    """Append one line to the audit log named by TRIAGE_AUDIT_LOG.

    Args:
        event: used, failed or denied
        call: the hook event from Claude Code
    """
    entry = {
        "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "event": event,
        "agent": call.get("agent_type") if call.get("agent_id") else "main",
        "tool": call["tool_name"],
        # Redact before shortening, so a cut can't hide half a secret.
        "args": shorten(redact_all(call.get("tool_input") or {})),
    }
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    # One append-mode write per line keeps parallel subagents from mixing lines.
    fd = os.open(os.environ["TRIAGE_AUDIT_LOG"], os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, line.encode("utf-8", "replace"))
    finally:
        os.close(fd)


if __name__ == "__main__":
    data = json.load(sys.stdin)
    record("failed" if data["hook_event_name"] == "PostToolUseFailure" else "used", data)
