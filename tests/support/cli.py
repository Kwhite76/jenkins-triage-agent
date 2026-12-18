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

# The repo.
ROOT = Path(__file__).resolve().parents[2]
# The subagents.
AGENTS = ("log-analyst", "change-investigator", "history-checker", "verifier")

# A tiny recorded failure.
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
    """Tell which agent is asking.

    Args:
        request: the API request from Claude Code

    Returns:
        A subagent name, or main.
    """
    system = system_text(request)
    return next((name for name in AGENTS if f"You are the {name}." in system), "main")


def copy_repo(target: Path) -> Path:
    """Make a throwaway copy of this repo, so a test can break a file on purpose.

    Args:
        target: folder to copy into

    Returns:
        The path of the copy.
    """
    skip = shutil.ignore_patterns(".git", "out", "__pycache__", ".pytest_cache")
    return Path(shutil.copytree(ROOT, target / "repo", ignore=skip))


def plan_files(name: str = "add-pager", skip_specs: bool = False) -> dict[str, str]:
    """Make the files of a complete OpenSpec plan, which tests write into a repo of their own.

    Args:
        name: the name of the change
        skip_specs: leave out the spec and declare that the change needs none

    Returns:
        Each path inside the repo, with the text of the file.
    """
    folder = f"openspec/changes/{name}"
    files = {
        f"{folder}/proposal.md": "# Proposal\n",
        f"{folder}/tasks.md": "# Tasks\n\n- [ ] 1.1 Do it\n",
        f"{folder}/.openspec.yaml": "schema: spec-driven\n" + ("skip_specs: true\n" if skip_specs else ""),
    }
    if not skip_specs:
        files[f"{folder}/specs/pager/spec.md"] = "## ADDED Requirements\n"
    return files


def set_plan(repo: Path, planned: bool) -> None:
    """Give a copy of this repo exactly one complete unfinished change, or none.

    The real repo has a change while one is being built and none afterwards, so a test
    that depends on it can't use that.

    Args:
        repo: the copy, from copy_repo
        planned: True to add a complete plan, False to leave no unfinished change at all
    """
    changes = repo / "openspec" / "changes"
    changes.mkdir(parents=True, exist_ok=True)
    for folder in changes.iterdir():
        if folder.name != "archive":
            shutil.rmtree(folder)
    if planned:
        for path, content in plan_files("existing-plan").items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(content)


# The heading of the notes for developers, which no triage agent should see.
NOTES = "# Changing this repo"


def run_triage(brain, tmp_path: Path, repo: Path = ROOT, case: dict = CASE):
    """Run triage/run.py with the real Claude Code CLI and a scripted model.

    Args:
        brain: decides what the model says, see MockApi
        tmp_path: folder for the output
        repo: repo to run from, such as one from copy_repo
        case: the recorded failure to serve

    Returns:
        (result, audit entries, replay, api).
    """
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
