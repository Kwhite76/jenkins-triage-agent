"""The skill and subagent files agree with the allowlist and the brief."""

import json

import pytest

from triage.run import CONFIG, ROOT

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
    assert {p.stem for p in AGENTS} == set(ALLOWED) - {"main"}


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
    """CLAUDE.md stays under 200 lines, as the brief asks."""
    assert len((ROOT / "CLAUDE.md").read_text().splitlines()) < 200


def test_skill_names_every_agent():
    """The playbook mentions all four subagents and receives its arguments."""
    skill = (ROOT / ".claude" / "skills" / "triage-build" / "SKILL.md").read_text()
    assert all(path.stem in skill for path in AGENTS)
    assert "$ARGUMENTS" in skill
