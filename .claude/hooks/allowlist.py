"""PreToolUse hook: deny any tool that is not on the allowlist.

config/claude-settings.json sets onFailure to "block", so a crash or a timeout
here also blocks the call. Staying silent means "no objection": the permission
rules still have to allow the call.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".claude" / "hooks"))

from audit import record  # noqa: E402


def objection(call: dict, allowed: dict) -> str | None:
    """Why this call must not run, or None."""
    # agent_id is only present inside a subagent.
    inside = bool(call.get("agent_id"))
    agent = call.get("agent_type") if inside else "main"
    tool, args = call["tool_name"], call.get("tool_input") or {}
    if agent not in allowed or (inside and agent == "main"):
        return f"unknown agent {agent}"
    if tool not in allowed[agent]:
        return f"{tool} is not on the allowlist for {agent}"
    if tool == "Agent" and args.get("subagent_type") not in set(allowed) - {"main"}:
        return "only the triage subagents may be started"
    if tool == "Skill" and args.get("skill") != "triage-build":
        return "only the triage-build skill may be used"
    return None


def main() -> int:
    call = json.load(sys.stdin)
    allowed = json.loads((ROOT / "config" / "allowed_tools.json").read_text("utf-8"))
    reason = objection(call, allowed)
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
