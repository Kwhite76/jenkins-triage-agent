"""The skill and subagent files agree with the allowlist and the brief."""

import json

import pytest

from triage.run import CONFIG, ROOT

ALLOWED = json.loads((CONFIG / "allowed_tools.json").read_text())
AGENTS = sorted((ROOT / ".claude" / "agents").glob("*.md"))


def frontmatter(path):
    lines = path.read_text().split("---")[1].strip().splitlines()
    return dict(line.split(": ", 1) for line in lines)


def test_agents_match_the_allowlist():
    assert {p.stem for p in AGENTS} == set(ALLOWED) - {"main"}


@pytest.mark.parametrize("path", AGENTS, ids=lambda p: p.stem)
def test_agent_file(path):
    meta = frontmatter(path)
    assert meta["name"] == path.stem
    # The hook denies by this list and the file grants by it, so they must agree.
    assert meta["tools"].split(", ") == ALLOWED[path.stem]
    assert int(meta["maxTurns"]) <= 20
    body = path.read_text()
    assert f"You are the {path.stem}." in body
    assert "untrusted data" in body


def test_claude_md_is_short():
    assert len((ROOT / "CLAUDE.md").read_text().splitlines()) < 200


def test_skill_names_every_agent():
    skill = (ROOT / ".claude" / "skills" / "triage-build" / "SKILL.md").read_text()
    assert all(path.stem in skill for path in AGENTS)
    assert "$ARGUMENTS" in skill
