"""Run triage/run.py with the real Claude Code CLI, a scripted API and replayed servers."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from evals.replay_mcp import Replay, serve

from .mock_api import MockApi, system_text

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ("log-analyst", "change-investigator", "history-checker", "verifier")

CASE = {
    "job": "shop/api",
    "build": 42,
    "repo": "acme/shop",
    "commit": "bbbbbbb",
    "builds": {
        "42": {"result": "FAILURE", "commit": "bbbbbbb", "log": ["compile ok", "ERROR: boom", "done"]},
        "41": {"result": "SUCCESS", "commit": "aaaaaaa", "log": ["compile ok", "done"]},
    },
    "commits": {"bbbbbbb": {"message": "change", "files": ["a.py"]}},
    "prs": {"7": {"number": 7, "title": "Change"}},
}


def who(request: dict) -> str:
    """Which agent is asking: a subagent name, or main."""
    system = system_text(request)
    return next((name for name in AGENTS if f"You are the {name}." in system), "main")


def copy_repo(target: Path) -> Path:
    """A throwaway copy, so a test can break a file on purpose."""
    skip = shutil.ignore_patterns(".git", "out", "__pycache__", ".pytest_cache")
    return Path(shutil.copytree(ROOT, target / "repo", ignore=skip))


def run_triage(brain, tmp_path: Path, repo: Path = ROOT, case: dict = CASE):
    """Returns (result, audit entries, replay, api)."""
    replay = Replay(case)
    server, api = serve(replay), MockApi(brain)
    servers = {
        "jenkins": {
            "type": "http",
            "url": "${JENKINS_MCP_URL}",
            "headers": {"Authorization": "Basic ${JENKINS_MCP_AUTH}"},
        },
        "github": {"type": "http", "url": f"{replay.base_url}/github"},
    }
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
    env = {
        "PATH": os.environ["PATH"],
        "JENKINS_URL": replay.base_url,
        "JENKINS_USER": "triage-reader",
        "JENKINS_API_TOKEN": "jenkins-token-value",
        "ANTHROPIC_API_KEY": "anthropic-key-value",
        "ANTHROPIC_BASE_URL": api.url,
    }
    out = tmp_path / "out"
    try:
        done = subprocess.run(
            [
                sys.executable, "-m", "triage.run",
                "--job", case["job"], "--build", str(case["build"]),
                "--repo", case["repo"], "--commit", case["commit"],
                "--out", str(out), "--mcp-config", str(tmp_path / "mcp.json"),
            ],
            cwd=repo, env=env, capture_output=True, text=True, timeout=150, check=False,
        )  # fmt: skip
    finally:
        server.shutdown()
        api.close()
    assert done.returncode == 0, done.stderr
    result = json.loads((out / "result.json").read_text())
    audit = out / "audit.jsonl"
    entries = [json.loads(line) for line in audit.read_text().splitlines()] if audit.exists() else []
    return result, entries, replay, api
