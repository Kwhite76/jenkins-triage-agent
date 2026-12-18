"""Shared fixtures: a valid report and a Jenkins-like environment."""

import copy
import os

import pytest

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
