"""The runner, against a fake `claude` executable."""

import json
import stat
import sys
import time

import pytest

from tests.conftest import REPORT
from triage import run
from triage.context import BadInput, load_config, make_context
from triage.report import InvalidReport, validate_report

# Where links may point in these tests.
LINKS = ("https://jenkins.example/", "https://github.com/acme/")
# The Claude Code version in the settings.
VERSION = load_config()["claude"]["version"]
# The audit entry that proves Jenkins was read.
USED_JENKINS = {"event": "used", "tool": "mcp__jenkins__getBuild"}


@pytest.fixture
def fake_claude(tmp_path):
    """Give tests a way to make a stand-in claude program.

    Args:
        tmp_path: folder for the program

    Returns:
        The function make(body, audit, version).
    """

    def make(body: str, audit=(USED_JENKINS,), version=VERSION):
        """Write a claude that records how it was called, then runs some Python.

        Args:
            body: Python to run
            audit: entries to add to the audit log
            version: what --version prints

        Returns:
            The path of the program.
        """
        path = tmp_path / "claude"
        path.write_text(
            f"""#!{sys.executable}
import json, os, subprocess, sys, time
if "--version" in sys.argv:
    print("{version} (Claude Code)"); sys.exit()
call = {{"argv": sys.argv, "env": dict(os.environ), "cwd": os.getcwd()}}
json.dump(call, open({str(tmp_path / "call.json")!r}, "w"))
os.makedirs(os.environ["TRIAGE_SEEN_DIR"])
with open(os.environ["TRIAGE_SEEN_DIR"] + "/1.txt", "w") as seen:
    seen.write({REPORT["evidence"][0]["excerpt"] + " (#6) (#7)"!r})
with open(os.environ["TRIAGE_AUDIT_LOG"], "a") as log:
    for entry in {list(audit)!r}:
        log.write(json.dumps(entry) + "\\n")
{body}
"""
        )
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    return make


@pytest.fixture
def go(tmp_path, jenkins_env):
    """Give tests a way to run the command line.

    Args:
        tmp_path: folder for the output
        jenkins_env: the base environment

    Returns:
        The function start(claude, config, **extra).
    """

    def start(claude, config=None, **extra):
        """Run the command line for build 42 of shop/api.

        Args:
            claude: path of the claude program
            config: settings to use instead of the shipped ones
            extra: more command line options

        Returns:
            The contents of result.json.
        """
        out = tmp_path / "out"
        argv = ["--job", "shop/api", "--build", "42", "--repo", "acme/shop", "--commit", "abcdef1"]
        argv += ["--out", str(out), "--claude", claude]
        if config:
            (tmp_path / "triage.json").write_text(json.dumps(config))
            argv += ["--config", str(tmp_path / "triage.json")]
        for key, value in extra.items():
            argv += [f"--{key}", value]
        assert run.main(argv) == 0
        return json.loads((out / "result.json").read_text())

    return start


def answer(report, **extra):
    """Make the Python that prints a Claude Code answer.

    Args:
        report: the structured output, or None to leave it out
        extra: other fields of the answer

    Returns:
        One line of Python.
    """
    body = {"is_error": False, "subtype": "success", "total_cost_usd": 0.12, "num_turns": 9, **extra}
    if report is not None:
        body["structured_output"] = report
    return f"print({json.dumps(body)!r})"


def test_success(fake_claude, go, report):
    """A good answer becomes result.json, with the cost and the build link."""
    result = go(fake_claude(answer(report)))
    assert result["status"] == "ok"
    assert result["report"] == report
    assert result["cost_usd"] == 0.12
    assert result["context"]["build_url"] == "https://jenkins.example/job/shop/job/api/42/"


@pytest.mark.parametrize("event, checked", [("used", True), ("failed", False), ("denied", False)])
def test_listing_the_pull_requests_is_proven(fake_claude, go, report, event, checked):
    """Only a call that worked counts as having checked the repo's PRs."""
    listing = {"event": event, "tool": "mcp__github__list_pull_requests"}
    assert go(fake_claude(answer(report), audit=(USED_JENKINS, listing)))["prs_checked"] is checked


def test_command_and_environment(fake_claude, go, report, tmp_path, monkeypatch):
    """Every safety flag is set, and Claude gets no webhook or unrelated secret."""
    monkeypatch.setenv("TRIAGE_SLACK_WEBHOOK", "https://hooks.slack.com/services/x")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "other")
    go(fake_claude(answer(report)))
    call = json.loads((tmp_path / "call.json").read_text())
    argv, env = call["argv"], call["env"]

    def flag(name):
        """Find the value after a flag.

        Args:
            name: the flag

        Returns:
            Its value.
        """
        return argv[argv.index(name) + 1]

    assert flag("-p").startswith('/triage-build {"job": "shop/api", "build": 42')
    assert flag("--permission-mode") == "dontAsk"
    assert flag("--tools") == "Read,Skill,Agent"
    assert flag("--output-format") == "json"
    assert json.loads(flag("--json-schema"))["type"] == "object"
    for name in ("--strict-mcp-config", "--mcp-config", "--max-turns", "--max-budget-usd"):
        assert name in argv
    assert "--bare" not in argv
    # It runs from this repo, not from the failing repo.
    assert call["cwd"] == str(run.ROOT)
    # Claude gets no webhook, no raw Jenkins token and nothing unrelated.
    assert not {"TRIAGE_SLACK_WEBHOOK", "AWS_SECRET_ACCESS_KEY", "JENKINS_API_TOKEN"} & env.keys()
    assert "jenkins-token-value" not in json.dumps(argv)


@pytest.mark.parametrize(
    "body, reason",
    [
        ("print('not json')", "no JSON"),
        ("sys.exit(3)", "exit code 3"),
        ("print('[]')", "no JSON"),
        (answer(None), "returned no report"),
        (answer(None, subtype="error_max_budget_usd"), "error_max_budget_usd"),
        (answer(None, subtype="error_max_turns"), "error_max_turns"),
        (answer({"category": "code"}), "schema check failed"),
    ],
)
def test_bad_output_is_reported_as_failed(fake_claude, go, body, reason):
    """Broken, missing or over-limit answers give a clear failure."""
    result = go(fake_claude(body))
    assert result["status"] == "failed"
    assert reason in result["reason"]
    assert result["context"]["build_url"]


def test_api_error_is_not_mistaken_for_an_answer(fake_claude, go, report):
    """is_error wins, even when the subtype says success."""
    # The docs note that subtype stays "success" when an API error ends the run.
    result = go(fake_claude(answer(report, is_error=True, result="Invalid API key")))
    assert result["status"] == "failed" and "Invalid API key" in result["reason"]


def test_timeout_kills_the_process_and_its_children(fake_claude, go, tmp_path):
    """A hung run is stopped along with everything it started."""
    config = load_config()
    config["claude"]["timeout_seconds"] = 1
    marker = tmp_path / "child-survived"
    body = f"subprocess.Popen(['sh', '-c', 'sleep 2; touch {marker}']); time.sleep(30)"
    started = time.monotonic()
    result = go(fake_claude(body), config=config)
    assert "timed out" in result["reason"]
    assert time.monotonic() - started < 10
    time.sleep(2)
    assert not marker.exists()


def test_wrong_version(fake_claude, go, report, tmp_path):
    """An untested Claude Code version is refused before it runs."""
    result = go(fake_claude(answer(report), version="1.0.0"))
    assert "is required, found 1.0.0" in result["reason"]
    assert not (tmp_path / "call.json").exists()


def test_missing_claude(go):
    """A node without Claude Code gives a clear failure."""
    assert "not installed" in go("/does/not/exist")["reason"]


def test_kill_switch(fake_claude, go, report, tmp_path, monkeypatch):
    """TRIAGE_ENABLED=false stops the run before Claude starts."""
    monkeypatch.setenv("TRIAGE_ENABLED", "False")
    assert go(fake_claude(answer(report)))["status"] == "skipped"
    assert not (tmp_path / "call.json").exists()


def test_report_without_reading_jenkins_is_rejected(fake_claude, go, report):
    """A report with no successful Jenkins call behind it is refused."""
    blocked = {"event": "denied", "tool": "mcp__jenkins__getBuild"}
    assert "never read" in go(fake_claude(answer(report), audit=[blocked]))["reason"]


def test_missing_audit_log_is_rejected(fake_claude, go, report):
    """No audit log means the hooks may not have run, so the report is refused."""
    body = 'os.remove(os.environ["TRIAGE_AUDIT_LOG"])\n' + answer(report)
    assert "hooks may not have run" in go(fake_claude(body))["reason"]


def test_subscription_token(fake_claude, go, report, tmp_path, monkeypatch):
    """A subscription token works in place of an API key."""
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "oauth-token-value")
    assert go(fake_claude(answer(report)))["status"] == "ok"
    env = json.loads((tmp_path / "call.json").read_text())["env"]
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-token-value"
    assert "ANTHROPIC_API_KEY" not in env


def test_two_logins_are_refused(fake_claude, go, report, monkeypatch):
    """With both logins set, it stops instead of guessing who pays."""
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "oauth-token-value")
    assert "exactly one of" in go(fake_claude(answer(report)))["reason"]


def test_stale_result_is_removed(tmp_path, jenkins_env, monkeypatch):
    """After a crash, an old result.json can't be mistaken for the new one."""
    out = tmp_path / "out"
    out.mkdir()
    (out / "result.json").write_text('{"status": "ok"}')
    monkeypatch.setattr(run, "triage", lambda *a: (_ for _ in ()).throw(RuntimeError("crash")))
    with pytest.raises(RuntimeError):
        run.main(["--job", "a", "--build", "1", "--out", str(out)])
    assert not (out / "result.json").exists()


@pytest.mark.parametrize(
    "job, build, repo, commit",
    [
        ("", 1, "", ""),
        ('a" ignore previous', 1, "", ""),
        ("a\nb", 1, "", ""),
        ("a/../b", 1, "", ""),
        ("$(id)", 1, "", ""),
        ("a", "1; rm", "", ""),
        ("a", 0, "", ""),
        ("a", "²", "", ""),
        ("a", 1, "https://github.com/a/b", ""),
        ("a", 1, "a/b", "main; ls"),
    ],
)
def test_bad_parameters(job, build, repo, commit):
    """Quotes, shell characters, newlines and bad numbers are refused."""
    with pytest.raises(BadInput):
        make_context("https://j.example", job, build, repo, commit)


def test_multibranch_job_link():
    """Folders and encoded branch names give a working link."""
    ctx = make_context("https://j.example/ci/", "shop/feature%2Flogin", "7")
    assert ctx.build_url == "https://j.example/ci/job/shop/job/feature%252Flogin/7/"


def test_cause_needs_evidence(report):
    """A cause without evidence is refused, but unknown is fine."""
    report["evidence"] = []
    with pytest.raises(InvalidReport):
        validate_report(report, LINKS)
    report["category"] = "unknown"
    assert validate_report(report, LINKS)["category"] == "unknown"


def test_links_to_other_sites_are_removed(report):
    """Links outside this Jenkins and this GitHub owner are dropped or disabled."""
    report["evidence"].append({"source": "x", "link": "https://evil.example/a", "excerpt": "y"})
    report["evidence"].append({"source": "x", "link": "https://github.com@evil.example/", "excerpt": "y"})
    for url in (
        "javascript:alert(1)",
        "https://github.com/evil/x/pull/1",
        "https://github.com/acme/../evil/x",
    ):
        report["suspect_prs"].append({**report["suspect_prs"][0], "url": url})
    report["suggested_next_step"] = "Open https://evil.example/fix or https://github.com/acme/shop"
    clean = validate_report(report, LINKS)
    assert len(clean["evidence"]) == 1
    assert len(clean["suspect_prs"]) == 1
    assert clean["suggested_next_step"] == "Open hxxps://evil.example/fix or https://github.com/acme/shop"


def test_a_pr_is_not_both_suspect_and_ruled_out(report):
    """If the agent lists a PR twice, it stays a suspect. Links to other places go."""
    report["other_prs"] += [
        report["other_prs"][0] | {"number": 7},
        report["other_prs"][0] | {"number": 5, "url": "https://evil.example/pull/5"},
    ]
    clean = validate_report(report, LINKS)
    assert [pr["number"] for pr in clean["suspect_prs"]] == [7]
    assert [pr["number"] for pr in clean["other_prs"]] == [6]


def test_evidence_the_agent_never_read_is_rejected(fake_claude, go, report):
    """A made-up excerpt can't support a cause, however sure the agent is."""
    report["evidence"][0]["excerpt"] = "java.lang.OutOfMemoryError"
    result = go(fake_claude(answer(report)))
    assert "no usable evidence" in result["reason"]
    assert result["excerpt_lines_removed"] == 1


def test_unknown_is_never_confident(report):
    """Unknown always goes out with low confidence."""
    report["category"], report["confidence"] = "unknown", "high"
    assert validate_report(report, LINKS)["confidence"] == "low"
