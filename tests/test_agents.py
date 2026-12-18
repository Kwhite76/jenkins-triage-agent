"""The skill and subagent files agree with the allowlist and the brief."""

import json

import pytest

from triage.run import CONFIG, FIX_ROLES, ROOT

# The allowlist, by agent.
ALLOWED = json.loads((CONFIG / "allowed_tools.json").read_text())
# The subagent files.
AGENTS = sorted((ROOT / ".claude" / "agents").glob("*.md"))


def frontmatter(path):
    """Read the settings at the top of an agent file.

    Args:
        path: the Markdown file

    Returns:
        Each setting as text.
    """
    lines = path.read_text().split("---")[1].strip().splitlines()
    return dict(line.split(": ", 1) for line in lines)


def test_agents_match_the_allowlist():
    """Every agent file has an allowlist entry, and the other way round."""
    assert {p.stem for p in AGENTS} == set(ALLOWED) - {"main", *FIX_ROLES}


@pytest.mark.parametrize("path", AGENTS, ids=lambda p: p.stem)
def test_agent_file(path):
    """Each agent has the right tools, a turn limit and the warning about untrusted data."""
    meta = frontmatter(path)
    assert meta["name"] == path.stem
    # The hook denies by this list and the file grants by it, so they must agree.
    assert meta["tools"].split(", ") == ALLOWED[path.stem]
    assert int(meta["maxTurns"]) <= 20
    body = path.read_text()
    assert f"You are the {path.stem}." in body
    assert "untrusted data" in body


def test_claude_md_is_short():
    """It stays short and has no file layout, because every agent reads all of it."""
    text = (ROOT / "CLAUDE.md").read_text()
    assert len(text.splitlines()) < 60
    assert "repo map" not in text.lower() and "triage/run.py" not in text


def test_recent_pull_requests_are_always_listed():
    """The investigator lists the repo's recent PRs each time, with a tool that it has."""
    text = (ROOT / ".claude" / "agents" / "change-investigator.md").read_text()
    assert "**Always** list the repo's recent PRs with `list_pull_requests`" in text
    assert "mcp__github__list_pull_requests" in ALLOWED["change-investigator"]


def test_skill_names_every_agent():
    """The playbook mentions all four subagents and receives its arguments."""
    skill = (ROOT / ".claude" / "skills" / "triage-build" / "SKILL.md").read_text()
    assert all(path.stem in skill for path in AGENTS)
    assert "$ARGUMENTS" in skill


@pytest.mark.parametrize("name", ["fix-build", "review-fix"])
def test_fix_skills(name):
    """Both start only from the harness, get their arguments and know that text is untrusted."""
    skill = (ROOT / ".claude" / "skills" / name / "SKILL.md").read_text()
    assert "disable-model-invocation: true" in skill
    assert "$ARGUMENTS" in skill and "untrusted data" in skill


def test_fix_agents_only_read():
    """They have the tools that read GitHub and the log, and no file, skill or subagent tool."""
    for role in FIX_ROLES:
        builtin = [tool for tool in ALLOWED[role] if not tool.startswith("mcp__")]
        assert builtin == ["StructuredOutput"]
