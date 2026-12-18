"""Planning runs on Opus and building on Sonnet.

"openspec update" rewrites its skills and drops the model lines. These tests
then fail and say which line to put back.
"""

import json
import os
import subprocess

import pytest
import yaml

from triage.run import ROOT

from .support.cli import copy_repo
from .support.mock_api import MockApi, text, tool, tool_results

# The model for each OpenSpec skill. Opus plans and Sonnet builds.
MODELS = {
    "openspec-propose": "opus",
    "openspec-explore": "opus",
    "openspec-update-change": "opus",
    "openspec-apply-change": "sonnet",
    "openspec-archive-change": "sonnet",
    "openspec-sync-specs": "sonnet",
    "openspec": "sonnet",
}
# Claude may start these two itself. They have no planning in them, and Sonnet is the default.
# The others must be typed, because only then does Claude Code use a skill's own model.
MAY_START_ITSELF = {"openspec", "openspec-sync-specs"}
# The folder with every skill.
SKILLS = ROOT / ".claude" / "skills"


def test_every_openspec_skill_is_listed():
    """A skill that a new OpenSpec version adds needs a model too."""
    assert {path.name for path in SKILLS.glob("openspec*")} == set(MODELS)


@pytest.mark.parametrize("name, model", MODELS.items())
def test_skill_settings(name, model):
    """Each skill has its model line, and those that depend on it must be typed."""
    path = SKILLS / name / "SKILL.md"
    assert path.is_file() and not path.parent.is_symlink(), "Git on Windows breaks links"
    settings = yaml.safe_load(path.read_text("utf-8").split("---")[1])
    assert settings.get("model") == model, f'add "model: {model}" to the top of {name}/SKILL.md'
    typed = settings.get("disable-model-invocation", False)
    assert typed is (name not in MAY_START_ITSELF), f'check "disable-model-invocation: true" in {name}'


def test_the_rule_reaches_claude_at_each_step():
    """OpenSpec passes these on whenever a file is written or tasks are started."""
    config = yaml.safe_load((ROOT / "openspec" / "config.yaml").read_text())
    assert "Opus plans and Sonnet builds" in config["context"]
    for artifact in ("proposal", "specs", "design", "tasks"):
        assert any("Opus only" in rule for rule in config["rules"][artifact])
    for step in ("apply", "archive"):
        assert any("Sonnet only" in rule for rule in config["operations"][step]["guidance"])


def models_used(tmp_path, prompt, *options):
    """Type something in a real Claude Code session in this repo.

    Args:
        tmp_path: folder for a copy of the repo
        prompt: what to type
        options: more command line options

    Returns:
        (model of each request, text of all tool results).
    """

    def brain(request):
        """Read a file, try to start the propose skill, then finish.

        Args:
            request: the API request from Claude Code

        Returns:
            The content blocks to answer with.
        """
        plan = [
            tool("Read", file_path=str(repo / "CLAUDE.md")),
            tool("Skill", skill="openspec-propose"),
            text("done"),
        ]
        return [plan[min(len(tool_results(request)), 2)] if request.get("tools") else text("ok")]

    repo = copy_repo(tmp_path)
    api = MockApi(brain)
    (tmp_path / "home").mkdir()
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "ANTHROPIC_API_KEY": "test-key-value",
        "ANTHROPIC_BASE_URL": api.url,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }
    command = ["claude", "-p", prompt, "--output-format", "json", *options]
    done = subprocess.run(command, cwd=repo, env=env, capture_output=True, text=True, timeout=120)
    api.close()
    assert done.returncode == 0, done.stdout + done.stderr
    asked = [request for request in api.requests if request.get("tools")]
    return [request["model"] for request in asked], json.dumps(tool_results(asked[-1]))


@pytest.mark.parametrize("session", ["opus", "sonnet"])
@pytest.mark.parametrize("name", [name for name in MODELS if name not in MAY_START_ITSELF])
def test_a_typed_command_picks_its_model(tmp_path, name, session):
    """The whole message runs on the right model, whatever the session uses."""
    used, _ = models_used(tmp_path, f"/{name} add-pager", "--model", session)
    assert len(used) >= 2 and all(MODELS[name] in model for model in used), used


def test_everything_else_runs_on_sonnet(tmp_path):
    """Sonnet is the default here, and Claude can't slip into planning by itself."""
    used, results = models_used(tmp_path, "Please propose a change that adds a pager.")
    assert len(used) >= 2 and all("sonnet" in model for model in used), used
    assert "disable-model-invocation" in results, results
