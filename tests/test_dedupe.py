"""Dedupe: the same failure is reported once, and nothing is ever lost by mistake."""

import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from evals.replay_mcp import Replay, serve
from triage import dedupe, run
from triage.dedupe import Seen, fingerprint, first_error, normalize

# A log with one clear error, in the middle.
LOG = ["12:01:07 [INFO] ok", "12:01:09 [ERROR] boom in /var/workspace/shop_PR-7@2/a.py:88 (3f2a9c1d)", "end"]
# Build 42 has the error. Build 43 has none.
CASE = {"job": "shop/api", "build": 42, "builds": {"42": {"log": LOG}, "43": {"log": ["all fine"]}}}


def test_same_failure_in_another_run_matches():
    """A new time, branch folder and hash still count as the same failure."""
    later = LOG[1].replace("12:01:09", "18:44:31").replace("PR-7@2", "PR-9").replace("3f2a9c1d", "99ab01cd")
    assert normalize(later) == normalize(LOG[1])


def test_different_failures_do_not_match():
    """Errors about different services stay different."""
    assert normalize("ERROR: timeout calling payments") != normalize("ERROR: timeout calling users")


def test_first_error_not_last():
    """The first error in the log is the one that counts."""
    assert "first" in first_error(["fine", "ERROR: first", "ERROR: second"])
    assert first_error(["fine"]) is None


def test_seen(tmp_path):
    """A failure can be claimed once, until it is released."""
    seen = Seen(tmp_path / "state", 24)
    assert seen.claim("k", "url-1") is None
    assert seen.claim("k", "url-2") == "url-1"
    assert seen.claim("other", "url-3") is None
    seen.release("k")
    assert seen.claim("k", "url-4") is None


def test_seen_expires(tmp_path):
    """An entry older than the window is forgotten."""
    seen = Seen(tmp_path, 1)
    seen.path.write_text(json.dumps({"k": {"time": time.time() - 3700, "build_url": "old"}}))
    assert seen.claim("k", "new") is None


@pytest.mark.parametrize("content", ["", "{broken", "[]", '{"k": 1}'])
def test_damaged_file_is_ignored(tmp_path, content):
    """A broken state file never stops a triage."""
    seen = Seen(tmp_path, 1)
    seen.path.write_text(content)
    assert seen.claim("k", "new") is None


def test_only_one_of_many_parallel_runs_wins(tmp_path):
    """Of 40 runs at the same moment, exactly one claims the failure."""
    with ThreadPoolExecutor(16) as pool:
        answers = list(pool.map(lambda i: Seen(tmp_path, 24).claim("k", f"url-{i}"), range(40)))
    assert answers.count(None) == 1


@pytest.fixture
def jenkins(jenkins_env, monkeypatch, tmp_path):
    """Serve recorded logs and turn dedupe on.

    Args:
        jenkins_env: the base environment
        monkeypatch: undoes the changes after the test
        tmp_path: folder for the state file

    Yields:
        The replay behind the server.
    """
    replay = Replay(CASE)
    server = serve(replay)
    monkeypatch.setenv("JENKINS_URL", replay.base_url)
    monkeypatch.setenv("TRIAGE_STATE_DIR", str(tmp_path / "state"))
    yield replay
    server.shutdown()


def go(tmp_path, monkeypatch, status, build=42):
    """Run the command line with a stand-in for the agent.

    Args:
        tmp_path: folder for the output
        monkeypatch: undoes the changes after the test
        status: the status the stand-in returns
        build: build number

    Returns:
        (whether the agent ran, the contents of result.json).
    """
    ran = []
    monkeypatch.setattr(
        run, "triage", lambda *a: ran.append(1) or {"status": status, "reason": "r", "report": {}}
    )
    run.main(["--job", "shop/api", "--build", str(build), "--out", str(tmp_path / "out")])
    return bool(ran), json.loads((tmp_path / "out" / "result.json").read_text())


def test_repeat_is_skipped_before_claude_runs(jenkins, tmp_path, monkeypatch):
    """The second run of the same failure never starts the agent."""
    assert go(tmp_path, monkeypatch, "ok")[0]
    ran, result = go(tmp_path, monkeypatch, "ok")
    assert not ran
    assert result["status"] == "skipped" and "/42/" in result["reason"]


def test_failed_triage_is_tried_again(jenkins, tmp_path, monkeypatch):
    """A triage that failed does not count as reported."""
    assert go(tmp_path, monkeypatch, "failed")[0]
    assert go(tmp_path, monkeypatch, "ok")[0]


def test_no_clear_error_means_no_dedupe(jenkins, tmp_path, monkeypatch):
    """A log without a clear error is always triaged."""
    assert go(tmp_path, monkeypatch, "ok", 43)[0]
    assert go(tmp_path, monkeypatch, "ok", 43)[0]


def test_unreadable_log_means_no_dedupe(jenkins, tmp_path, monkeypatch):
    """If Jenkins can't be read, dedupe steps aside."""
    ctx = run.make_context(jenkins.base_url, "shop/api", 999)
    assert fingerprint(ctx) is None
    assert dedupe.store({"dedupe": {"window_hours": 1}})
