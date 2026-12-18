"""PreToolUse hook: deny any tool that is not on the allowlist.

config/claude-settings.json sets onFailure to "block", so a crash or a timeout
here also blocks the call. Staying silent means "no objection": the permission
rules still have to allow the call.
"""

import json
import os
import sys
from pathlib import Path

# The repo.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".claude" / "hooks"))

from audit import record  # noqa: E402

# The agents that a run starts with. Every other name in the allowlist is a subagent.
ROLES = {"main", "fixer", "reviewer"}


def objection(call: dict, allowed: dict, role: str = "main") -> str | None:
    """Decide whether a tool call breaks the allowlist.

    Args:
        call: the PreToolUse event that Claude Code sent
        allowed: tool names for each agent, from config/allowed_tools.json
        role: which kind of run this is, set by the runner

    Returns:
        Why the call must not run, or None if there is no objection.
    """
    # agent_id is only present inside a subagent.
    inside = bool(call.get("agent_id"))
    agent = call.get("agent_type") if inside else role
    tool, args = call["tool_name"], call.get("tool_input") or {}
    if agent not in allowed or inside == (agent in ROLES):
        return f"unknown agent {agent}"
    if tool not in allowed[agent]:
        return f"{tool} is not on the allowlist for {agent}"
    if tool == "Agent" and args.get("subagent_type") not in set(allowed) - ROLES:
        return "only the triage subagents may be started"
    if tool == "Skill" and args.get("skill") != "triage-build":
        return "only the triage-build skill may be used"
    return None


def main() -> int:
    """Read one PreToolUse event from stdin and deny it if it is not on the allowlist.

    A denial is printed as JSON and written to the audit log. An allowed call prints nothing.

    Returns:
        Exit code 0. Any error is raised, and the caller turns it into exit code 2, which blocks.
    """
    call = json.load(sys.stdin)
    allowed = json.loads((ROOT / "config" / "allowed_tools.json").read_text("utf-8"))
    reason = objection(call, allowed, os.environ.get("TRIAGE_ROLE", "main"))
    if reason:
        record("denied", call)
        decision = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Blocked: {reason}. Do not try another way to do this.",
        }
        print(json.dumps({"hookSpecificOutput": decision}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - any error at all must block the call
        print(f"Blocked: the allowlist check failed ({type(exc).__name__})", file=sys.stderr)
        sys.exit(2)
