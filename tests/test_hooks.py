"""The hooks as plain programs. tests/test_cli.py runs them inside Claude Code."""

import json
import os
import subprocess
import sys

import pytest

from triage.redact import MASK, redact, redact_all
from triage.run import ROOT

# The folder with the hooks.
HOOKS = ROOT / ".claude" / "hooks"


@pytest.fixture
def hook(tmp_path):
    """Give tests a way to run a hook as its own process.

    Args:
        tmp_path: folder for the audit log

    Returns:
        The function call(name, payload, **env).
    """
    log = tmp_path / "audit.jsonl"

    def call(name, payload, **env):
        """Run one hook.

        Args:
            name: hook file name
            payload: the event, or raw text for stdin
            env: extra environment variables

        Returns:
            (the finished process, the audit log entries).
        """
        env = {"PATH": os.environ["PATH"], "TRIAGE_AUDIT_LOG": str(log), **env}
        body = payload if isinstance(payload, str) else json.dumps(payload)
        done = subprocess.run(
            [sys.executable, str(HOOKS / name)],
            input=body,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        entries = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        return done, entries

    return call


def event(tool, agent=None, **args):
    """Make a hook event.

    Args:
        tool: tool name
        agent: subagent name, or None for the main agent
        args: the tool's arguments

    Returns:
        The event as a dict.
    """
    data = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": args}
    return data | ({"agent_id": "a1", "agent_type": agent} if agent else {})


@pytest.mark.parametrize(
    "call",
    [
        event("mcp__jenkins__getBuild"),
        event("StructuredOutput"),
        event("Agent", subagent_type="verifier"),
        event("Skill", skill="triage-build"),
        event("mcp__jenkins__searchBuildLog", agent="log-analyst"),
        event("mcp__github__get_commit", agent="change-investigator"),
    ],
    ids=lambda c: c["tool_name"],
)
def test_allowed_calls_pass_silently(hook, call):
    """An allowed call gets no output and no denial in the log."""
    done, entries = hook("allowlist.py", call)
    assert (done.returncode, done.stdout, entries) == (0, "", [])


@pytest.mark.parametrize(
    "call",
    [
        event("Bash", command="ls"),
        event("mcp__jenkins__triggerBuild"),
        event("mcp__jenkins__getBuild2"),
        event("MCP__JENKINS__GETBUILD"),
        event("mcp__jenkins__searchBuildLog"),
        event("mcp__github__get_commit", agent="log-analyst"),
        event("mcp__jenkins__getBuild", agent="main"),
        event("mcp__jenkins__getBuild", agent="general-purpose"),
        event("Read", agent="verifier", file_path="CLAUDE.md"),
        event("Agent", subagent_type="Explore"),
        event("Agent"),
        event("Skill", skill="other"),
    ],
    ids=lambda c: f"{c.get('agent_type', 'main')}-{c['tool_name']}",
)
def test_other_calls_are_denied_and_logged(hook, call):
    """Anything else is denied and written to the audit log."""
    done, entries = hook("allowlist.py", call)
    assert done.returncode == 0
    assert json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert entries[0]["event"] == "denied"


@pytest.mark.parametrize("role", ["fixer", "reviewer"])
def test_fix_agents_have_their_own_list(hook, role):
    """The role set by the runner picks the list, and a subagent can't claim it."""
    read = "mcp__github__get_file_contents"
    assert hook("allowlist.py", event(read), TRIAGE_ROLE=role)[0].stdout == ""
    denied = [
        event("Agent", subagent_type="verifier"),
        event("Skill", skill="triage-build"),
        event("Read", file_path="CLAUDE.md"),
        event("mcp__github__merge_pull_request"),
        event(read, agent=role),
    ]
    for call in denied:
        assert "deny" in hook("allowlist.py", call, TRIAGE_ROLE=role)[0].stdout
    assert "deny" in hook("allowlist.py", event(read))[0].stdout, "the main agent can't read files"
    _, entries = hook("allowlist.py", event("Agent", subagent_type=role))
    assert entries[-1]["tool"] == "Agent", "nobody can start it as a subagent"


def test_an_unknown_role_gets_nothing(hook):
    """A wrong role blocks every call."""
    assert "deny" in hook("allowlist.py", event("StructuredOutput"), TRIAGE_ROLE="admin")[0].stdout


@pytest.mark.parametrize("payload", ["", "not json", "[]", "{}"])
def test_bad_input_blocks(hook, payload):
    """Input the hook can't read blocks the call."""
    done, _ = hook("allowlist.py", payload)
    assert done.returncode == 2


def test_denial_that_cannot_be_logged_still_blocks(hook):
    """If the audit log can't be written, the call is still blocked."""
    done, _ = hook("allowlist.py", event("Bash"), TRIAGE_AUDIT_LOG="/nope/audit")
    assert done.returncode == 2


def test_audit_entry(hook):
    """An entry holds the time, agent, tool and arguments, with secrets removed."""
    call = event("mcp__jenkins__searchBuildLog", agent="log-analyst", pattern="password=hunter2 in log")
    done, entries = hook("audit.py", call | {"hook_event_name": "PostToolUse"})
    assert done.returncode == 0
    entry = entries[0]
    assert entry["event"] == "used" and entry["agent"] == "log-analyst"
    assert entry["tool"] == "mcp__jenkins__searchBuildLog"
    assert entry["args"] == {"pattern": f"password={MASK} in log"}
    assert entry["time"].endswith("+00:00")


def test_audit_removes_secrets_it_holds_and_shortens(hook):
    """Secrets from the environment are removed and long arguments are cut."""
    call = event("Read", a="x my-odd-value y", b="z" * 9000) | {"hook_event_name": "PostToolUseFailure"}
    _, entries = hook("audit.py", call, JENKINS_MCP_AUTH="my-odd-value")
    assert entries[0]["event"] == "failed"
    assert entries[0]["args"]["a"] == f"x {MASK} y"
    assert len(entries[0]["args"]["b"]) < 600


# Made-up secrets, one for each known format.
SAMPLES = [
    "ghp_" + "a" * 36,
    "github_pat_" + "A1" * 20,
    "sk-ant-api03-" + "b" * 20,
    "AKIA" + "ABCDEFGH12345678",
    "xoxb-" + "1" * 12 + "-abcdef",
    "eyJhbGciOiJI.eyJzdWIiOiIx.c2lnbmF0dXJl",
    "https://hooks.slack.com/services/T0/B0/xyz",
    "https://discord.com/api/webhooks/123/abc",
    "https://prod-1.westus.logic.azure.com:443/workflows/x?sig=abc",
    "https://default1.2.environment.api.powerplatform.com:443/powerautomate/x?sig=abc",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIE\nxyz\n-----END RSA PRIVATE KEY-----",
]


@pytest.mark.parametrize("secret", SAMPLES, ids=lambda s: s[:14])
def test_known_secret_shapes(secret):
    """Keys and webhooks in common formats are removed whole."""
    assert redact(f"before {secret} after", []) == f"before {MASK} after"


@pytest.mark.parametrize(
    "line, hidden",
    [
        ("DB_PASSWORD=s3cr3t!", "s3cr3t!"),
        ('"api_key": "abc def"', "abc def"),
        ('{\\"token\\": \\"abc123\\"}', "abc123"),
        ("Authorization: Bearer abcdef123456", "abcdef123456"),
        ("git clone https://bob:pa55w0rd@github.com/a/b", "pa55w0rd"),
        ("export AWS_SECRET_ACCESS_KEY=abcd/efgh+1", "abcd/efgh"),
    ],
)
def test_secrets_in_context(line, hidden):
    """Values after words like password or token are removed."""
    assert hidden not in redact(line, [])
    assert MASK in redact(line, [])


@pytest.mark.parametrize(
    "line",
    [
        "java.lang.NullPointerException at Foo.java:88",
        "https://jenkins.example/job/a/42/console",
        "expected token but found EOF",
        "commit 3f2a9c1d4e5f60718293a4b5c6d7e8f901234567",
    ],
)
def test_ordinary_lines_survive(line):
    """Normal log lines, links and commit hashes are left alone."""
    assert redact(line, []) == line


def test_nested_values():
    """Redaction reaches into lists and dicts."""
    assert redact_all({"a": ["password=x1", 3, None]}, []) == {"a": [f"password={MASK}", 3, None]}
