"""The MCP config and the allowlist."""

import json
import re

import pytest

from evals.replay_mcp import TOOLS
from triage import run

# The shipped MCP servers.
SERVERS = json.loads((run.CONFIG / "mcp.json").read_text())["mcpServers"]

# Every write tool the Jenkins plugin listed on 2026-12-17, plus the tool that
# returns pipeline scripts, which can hold secrets.
JENKINS_OFF_LIMITS = {
    "createPipeline", "triggerBuild", "cancelBuild", "updateBuild",
    "rebuildBuild", "replayBuild", "getReplayScripts", "getSystemLog",
}  # fmt: skip
# How the names of read tools start.
READ_PREFIXES = ("get", "search", "list_", "pull_request_read")


def test_only_read_tools_are_allowed():
    """Every allowed MCP tool is a known read tool."""
    for tool in run.allowed_tools():
        if tool.startswith("mcp__"):
            _, server, name = tool.split("__")
            assert server in SERVERS
            assert name.startswith(READ_PREFIXES), name
            assert name not in JENKINS_OFF_LIMITS
            assert name in TOOLS[server], "the replay server should offer every allowed tool"


def test_no_wildcards():
    """Tools are allowed one by one, never a whole server."""
    assert not [t for t in run.allowed_tools() if "*" in t or t in ("mcp__jenkins", "mcp__github")]


def test_github_server_is_read_only_and_matches_the_allowlist():
    """GitHub's server runs read-only and offers only the allowed tools."""
    args = SERVERS["github"]["args"]
    assert "--read-only" in args and "GITHUB_READ_ONLY=1" in args
    named = next(a for a in args if a.startswith("GITHUB_TOOLS=")).split("=")[1].split(",")
    allowed = {t.split("__")[2] for t in run.allowed_tools() if t.startswith("mcp__github__")}
    assert set(named) == allowed


def test_config_holds_no_secrets():
    """No key, token or webhook is stored in config."""
    for path in run.CONFIG.glob("*.json"):
        assert not re.search(r"ghp_|sk-ant|hooks\.slack|webhooks/\d|Basic [A-Za-z0-9]", path.read_text())


@pytest.mark.parametrize("name", ["GITHUB_PERSONAL_ACCESS_TOKEN", "GITHUB_MCP_IMAGE"])
def test_missing_variable_is_caught(name, jenkins_env, monkeypatch, tmp_path):
    """A variable that is not set stops the run with its name."""
    monkeypatch.delenv(name)
    env = run.build_env(str(tmp_path), tmp_path / "audit")
    with pytest.raises(run.TriageFailed, match=name):
        run.check_mcp_config(run.CONFIG / "mcp.json", env)


def test_image_must_be_pinned(jenkins_env, monkeypatch, tmp_path):
    """A GitHub image without a digest is refused."""
    monkeypatch.setenv("GITHUB_MCP_IMAGE", "ghcr.io/github/github-mcp-server:latest")
    env = run.build_env(str(tmp_path), tmp_path / "audit")
    with pytest.raises(run.TriageFailed, match="digest"):
        run.check_mcp_config(run.CONFIG / "mcp.json", env)


def test_local_jenkins_uses_the_same_read_only_tools():
    """The throwaway Jenkins runs GitHub's server another way, with the same limits."""
    local = json.loads((run.ROOT / "local" / "jenkins" / "mcp.json").read_text())["mcpServers"]
    assert local["jenkins"] == SERVERS["jenkins"]
    assert "--read-only" in local["github"]["args"] and local["github"]["env"]["GITHUB_READ_ONLY"] == "1"
    assert f"GITHUB_TOOLS={local['github']['env']['GITHUB_TOOLS']}" in SERVERS["github"]["args"]


def test_another_mcp_config_can_be_chosen(monkeypatch, tmp_path, jenkins_env):
    """TRIAGE_MCP_CONFIG picks the file, as the throwaway Jenkins does."""
    chosen = []
    monkeypatch.setenv("TRIAGE_MCP_CONFIG", "local/jenkins/mcp.json")
    result = {"status": "failed", "reason": "x"}
    monkeypatch.setattr(run, "triage", lambda *args: chosen.append(args[-1]) or result)
    run.main(["--job", "a", "--build", "1", "--out", str(tmp_path)])
    assert chosen[0].name == "mcp.json" and chosen[0].parent.name == "jenkins"
