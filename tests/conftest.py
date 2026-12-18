"""Shared fixtures: a valid report and a Jenkins-like environment."""

import copy
import json
import os
import tempfile
from pathlib import Path

import pytest

from triage import context

# The settings of this repo, which everyone changes for their own project.
REAL = context.SETTINGS
# What the tests expect instead. Only the model and the version come from the real ones.
STANDARD = {
    "claude": {"max_turns": 30, "max_budget_usd": 1.0, "timeout_seconds": 600},
    "links": {"github_url": "https://github.com"},
    "dedupe": {"window_hours": 24},
    "autofix": {
        "repos": ["acme/shop"],
        "test_jobs": {"acme/shop": "shop/check"},
        "categories": ["code", "dependency", "config", "test"],
        "min_confidence": "medium",
        "auto_merge": True,
        "max_files": 5,
        "max_changed_lines": 150,
        "max_turns": 20,
        "max_budget_usd": 0.75,
        "timeout_seconds": 300,
        "protected_files": """Jenkinsfile* .github/* .gitlab-ci* .circleci/* azure-pipelines* .claude/*
            CLAUDE.md CODEOWNERS .git* .env*""".split(),
        "test_files": """test_* *_test.* *.test.* *.spec.* *Test.java *Tests.java *IT.java
            test/* tests/* */test/* */tests/* */__tests__/*""".split(),
    },
    "notify": {
        "targets": {
            f"{kind}-ci": {"type": kind, "credential_id": f"triage-{kind}-webhook"}
            for kind in ("teams", "slack", "discord")
        },
        "default": ["teams-ci", "slack-ci", "discord-ci"],
        "routes": [],
    },
}


def use_standard_settings() -> None:
    """Make every test use STANDARD, before a test file reads the settings."""
    real = json.loads(REAL.read_text("utf-8"))
    context.SETTINGS = Path(tempfile.mkdtemp(prefix="triage-tests-")) / "triage.json"
    context.SETTINGS.write_text(json.dumps({name: real[name] | STANDARD[name] for name in real}))


use_standard_settings()

# Cleared first, so a developer's own settings can't change a test.
SECRET_VARS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "GITHUB_PERSONAL_ACCESS_TOKEN",
    "TRIAGE_ENABLED",
    "TRIAGE_TARGETS",
)

# A valid report that tests copy and change.
REPORT = {
    "category": "code",
    "summary": "A null check was removed in PriceService.",
    "root_cause": "PriceService.total no longer handles an empty cart.",
    "confidence": "high",
    "evidence": [
        {
            "source": "build log line 12",
            "link": "https://jenkins.example/job/shop/job/api/42/console",
            "excerpt": "java.lang.NullPointerException at PriceService.java:88",
        }
    ],
    "suspect_prs": [
        {
            "number": 7,
            "title": "Simplify totals",
            "url": "https://github.com/acme/shop/pull/7",
            "file": "src/PriceService.java",
            "reason": "Likely related PR: it edits the line that throws.",
        }
    ],
    "other_prs": [
        {
            "number": 6,
            "title": "Update readme",
            "url": "https://github.com/acme/shop/pull/6",
            "reason": "It changes only the readme.",
        }
    ],
    "suggested_next_step": "Restore the empty cart check.",
}


@pytest.fixture
def report():
    """Give each test its own copy of a valid report.

    Returns:
        A dict that passes every check.
    """
    return copy.deepcopy(REPORT)


@pytest.fixture
def jenkins_env(monkeypatch):
    """Set the variables that Jenkins would set, with made-up values.

    Args:
        monkeypatch: undoes the changes after the test

    Returns:
        os.environ.
    """
    for name in SECRET_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JENKINS_URL", "https://jenkins.example/")
    monkeypatch.setenv("JENKINS_USER", "triage-reader")
    monkeypatch.setenv("JENKINS_API_TOKEN", "jenkins-token-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-key-value")
    monkeypatch.setenv("GITHUB_PERSONAL_ACCESS_TOKEN", "github-token-value")
    monkeypatch.setenv("GITHUB_MCP_IMAGE", "ghcr.io/github/github-mcp-server@sha256:" + "0" * 64)
    return os.environ
