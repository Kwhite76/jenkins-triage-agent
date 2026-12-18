"""Planning runs on Opus and building on Sonnet.

The skills pick the model, and a hook refuses to let the wrong one write.

"openspec update" rewrites its skills and drops the model lines. These tests
then fail and say which line to put back.
"""

import json
import os
import subprocess

import pytest
import yaml

from triage.run import ROOT

from .support.cli import NOTES, copy_repo, plan_files, set_plan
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


def test_the_plan_rule_is_written_down():
    """Claude, the developer notes and the docs all say that every change needs a plan."""
    config = yaml.safe_load((ROOT / "openspec" / "config.yaml").read_text())
    assert "Every change to this repo needs an OpenSpec change first" in config["context"]
    assert "Every change needs a plan" in (ROOT / ".claude" / "rules" / "development.md").read_text()
    docs = (ROOT / "docs" / "DEVELOPMENT.md").read_text()
    assert "git config core.hooksPath .githooks" in docs and "Every change needs a plan" in docs


def run_hook(call, root=ROOT):
    """Run the model hook the way Claude Code does.

    Args:
        call: the PreToolUse event, as a dict or as the raw text to send
        root: the folder that Claude Code says is the project

    Returns:
        The finished process.
    """
    return subprocess.run(
        ["node", str(ROOT / ".claude" / "hooks" / "models.mjs")],
        input=call if isinstance(call, str) else json.dumps(call),
        env={"PATH": os.environ["PATH"], "CLAUDE_PROJECT_DIR": str(root)},
        capture_output=True,
        text=True,
    )


def ask_hook(tool_name, model, path, root=ROOT, **args):
    """Ask the model hook about one write.

    Args:
        tool_name: such as Write
        model: the model that is asking, or None to leave it out
        path: file to write, inside the repo or absolute
        root: the repo to ask in. Anything that Sonnet may write needs one with a plan
        args: the tool's other arguments

    Returns:
        (allow, deny or ask, the reason).
    """
    call = {"tool_name": tool_name, "tool_input": {"file_path": str(root / path), **args}}
    if model:
        call["model"] = model
    done = run_hook(call, root)
    assert done.returncode == 0, done.stderr
    if not done.stdout:
        return "allow", ""
    answer = json.loads(done.stdout)["hookSpecificOutput"]
    return answer["permissionDecision"], answer["permissionDecisionReason"]


def make_repo(folder, files):
    """Write files into a folder, for the hook to look at.

    Args:
        folder: where to write
        files: each path inside the repo, with its text

    Returns:
        The folder.
    """
    for path, content in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(content)
    return folder


@pytest.fixture
def planned(tmp_path):
    """Give a repo that has one complete, unfinished change.

    Args:
        tmp_path: folder for the repo

    Returns:
        Its path.
    """
    return make_repo(tmp_path / "planned", plan_files())


# A plan file, and files that are not plans.
PLANS = ["proposal.md", "design.md", "specs/pager/spec.md", "tasks.md", ".openspec.yaml"]
# Files that only Sonnet writes.
BUILDS = [
    "triage/run.py",
    "README.md",
    "openspec/specs/pager/spec.md",
    "openspec/changes/archive/2026-12-17-add-pager/proposal.md",
    "openspec/changes/../../triage/run.py",
]


@pytest.mark.parametrize("path", PLANS)
def test_only_opus_writes_plans(path):
    """Another model is told which command to ask for."""
    path = f"openspec/changes/add-pager/{path}"
    assert ask_hook("Write", "claude-opus-5-5", path, content="x")[0] == "allow"
    for model in ("claude-sonnet-5-5", "claude-haiku-5-5"):
        decision, reason = ask_hook("Write", model, path, content="x")
        assert decision == "deny" and "/openspec-propose" in reason


@pytest.mark.parametrize("path", BUILDS)
def test_only_sonnet_builds(path, planned):
    """Opus can't slip from a plan into the code."""
    assert ask_hook("Write", "claude-sonnet-5-5", path, planned, content="x")[0] == "allow"
    decision, reason = ask_hook("Write", "claude-opus-5-5", path, planned, content="x")
    assert decision == "deny" and "/openspec-apply-change" in reason


def test_sonnet_may_tick_tasks_and_nothing_else(tmp_path):
    """Building includes ticking off tasks, but not rewriting them."""
    path = "openspec/changes/add-pager/tasks.md"
    old = "- [ ] 1.1 Add the adapter"
    ticked = {"old_string": old, "new_string": old.replace("[ ]", "[x]")}
    changed = {"old_string": old, "new_string": "- [x] 1.1 Skip the adapter"}
    empty = tmp_path / "empty"
    assert ask_hook("Edit", "claude-sonnet-5-5", path, empty, **ticked)[0] == "allow"
    assert ask_hook("Edit", "claude-sonnet-5-5", path, empty, **changed)[0] == "deny"


def test_the_hook_when_something_is_missing(tmp_path):
    """Files elsewhere are left alone, an unknown model asks the user, and a crash blocks."""
    assert ask_hook("Write", "claude-opus-5-5", tmp_path / "notes.md", content="x")[0] == "allow"
    assert ask_hook("Write", None, "triage/run.py", content="x")[0] == "ask"
    hook = ["node", str(ROOT / ".claude" / "hooks" / "models.mjs")]
    for broken in ("", "{}", "null"):
        assert subprocess.run(hook, input=broken, capture_output=True, text=True).returncode == 2
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text())
    assert settings["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"] == "block"


def plans_in(files):
    """Ask plans.mjs which of these files make a complete plan.

    Args:
        files: each path inside the repo, with its text

    Returns:
        What each unfinished change lacks, by name.
    """
    script = (
        "import { review } from %s;"
        "const files = JSON.parse(process.env.FILES);"
        "console.log(JSON.stringify([...review(Object.keys(files), (path) => files[path])]));"
    ) % json.dumps((ROOT / ".claude" / "hooks" / "plans.mjs").as_uri())
    done = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        env={"PATH": os.environ["PATH"], "FILES": json.dumps(files)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return dict(json.loads(done.stdout))


def test_a_complete_change_lacks_nothing():
    """A proposal, a task and a spec are enough, and archived changes and other files are not plans."""
    files = plan_files() | {
        "openspec/changes/archive/2026-12-17-old/proposal.md": "x",
        "openspec/config.yaml": "x",
    }
    assert plans_in(files) == {"add-pager": []}


@pytest.mark.parametrize(
    "leave_out, lacks",
    [
        ("proposal.md", ["proposal.md"]),
        ("tasks.md", ["tasks.md"]),
        ("specs/pager/spec.md", ["a spec.md below specs/"]),
    ],
)
def test_each_missing_part_is_named(leave_out, lacks):
    """A change that lacks one part says which."""
    files = {path: text for path, text in plan_files().items() if not path.endswith(leave_out)}
    assert plans_in(files) == {"add-pager": lacks}


def test_a_task_list_needs_a_task():
    """Headings and notes in tasks.md are not tasks. Ticked ones are."""
    path = "openspec/changes/add-pager/tasks.md"
    assert plans_in(plan_files() | {path: "# Tasks\n\nNothing yet.\n- [] 1.1 no space\n"}) == {
        "add-pager": ["a task in tasks.md"]
    }
    assert plans_in(plan_files() | {path: "# Tasks\n\n- [x] 1.1 Done\n"}) == {"add-pager": []}


def test_a_change_may_skip_its_specs():
    """skip_specs: true replaces the spec, and only that exact setting does."""
    assert plans_in(plan_files(skip_specs=True)) == {"add-pager": []}
    path = "openspec/changes/add-pager/.openspec.yaml"
    for yaml_text in ("skip_specs: false\n", "other: skip_specs: true\n", "# skip_specs: true\n"):
        assert plans_in(plan_files(skip_specs=True) | {path: yaml_text}) == {
            "add-pager": ["a spec.md below specs/"]
        }


def test_each_change_is_judged_alone():
    """A complete change does not make an incomplete one complete."""
    files = plan_files() | plan_files("half-done", skip_specs=True)
    del files["openspec/changes/half-done/proposal.md"]
    assert plans_in(files) == {"add-pager": [], "half-done": ["proposal.md"]}


@pytest.mark.parametrize("model", ["claude-sonnet-5-5"])
def test_building_needs_a_plan(tmp_path, planned, model):
    """With no change, or an unfinished plan, Sonnet is told to ask for /openspec-propose."""
    half = make_repo(tmp_path / "half", {"openspec/changes/add-pager/proposal.md": "x"})
    for root in (tmp_path / "none", half):
        decision, reason = ask_hook("Write", model, "triage/run.py", root, content="x")
        assert decision == "deny" and "/openspec-propose" in reason, reason
    assert "add-pager lacks tasks.md" in reason
    assert ask_hook("Write", model, "triage/run.py", planned, content="x")[0] == "allow"


def test_a_ticked_off_plan_still_counts(tmp_path):
    """A change stays unfinished until it is archived, even when every task is done."""
    done = plan_files() | {"openspec/changes/add-pager/tasks.md": "- [x] 1.1 Done\n"}
    root = make_repo(tmp_path / "done", done)
    assert ask_hook("Write", "claude-sonnet-5-5", "triage/run.py", root, content="x")[0] == "allow"


@pytest.mark.parametrize(
    "path",
    [
        "openspec/specs/pager/spec.md",
        "openspec/changes/archive/2026-12-18-add-pager/proposal.md",
        "openspec/config.yaml",
    ],
)
def test_finishing_a_change_needs_no_plan(tmp_path, path):
    """The main specs, the archive and OpenSpec's settings are where a finished plan ends up."""
    assert ask_hook("Write", "claude-sonnet-5-5", path, tmp_path, content="x")[0] == "allow"


def test_a_plan_in_the_archive_is_no_plan(tmp_path):
    """Only an unfinished change lets Sonnet build."""
    archived = {
        path.replace("changes/", "changes/archive/2026-12-17-"): text for path, text in plan_files().items()
    }
    root = make_repo(tmp_path / "archived", archived)
    assert ask_hook("Write", "claude-sonnet-5-5", "triage/run.py", root, content="x")[0] == "deny"


def test_the_plan_check_fails_closed(tmp_path):
    """If the plans can't be read, the write is blocked."""
    # The changes folder is a file, so it can't be listed.
    root = make_repo(tmp_path / "broken", {"openspec/changes": "x"})
    call = {
        "tool_name": "Write",
        "model": "claude-sonnet-5-5",
        "tool_input": {"file_path": str(root / "a.py")},
    }
    done = run_hook(call, root)
    assert done.returncode == 2 and "Blocked" in done.stderr and not done.stdout


def test_the_hook_works_in_claude_code(tmp_path):
    """In a real session, with edits allowed, the wrong model's file is never written."""
    plan = "openspec/changes/add-pager/proposal.md"
    for prompt, model, written in (
        ("/openspec-propose add-pager", "opus", {plan}),
        ("/openspec-apply-change add-pager", "sonnet", {"pager.py"}),
    ):
        folder = tmp_path / model
        folder.mkdir()
        calls = [("Write", {"file_path": name, "content": "x"}) for name in (plan, "pager.py")]
        run_session(folder, prompt, calls, "--permission-mode", "acceptEdits")
        assert {name for name in (plan, "pager.py") if (folder / "repo" / name).exists()} == written


def test_nothing_is_built_without_a_plan_in_claude_code(tmp_path):
    """In a real session, Sonnet's write is refused until a plan exists, and the reason says what to type."""
    calls = [("Write", {"file_path": "pager.py", "content": "x"})]
    for planned in (False, True):
        folder = tmp_path / str(planned)
        folder.mkdir()
        options = ("--permission-mode", "acceptEdits")
        _, results = run_session(folder, "/openspec-apply-change add-pager", calls, *options, planned=planned)
        assert (folder / "repo" / "pager.py").exists() is planned
        assert ("/openspec-propose" in results) is not planned, results


def run_session(tmp_path, prompt, calls, *options, seen=None, planned=True):
    """Type something in a real Claude Code session in a copy of this repo.

    Args:
        tmp_path: folder for the copy
        prompt: what to type
        calls: what the scripted model does, as (tool, arguments). File paths are inside the repo
        options: more command line options
        seen: a list that gets every request with tools, or None
        planned: False to take every unfinished change out of the copy, so that there is no plan

    Returns:
        (model of each request, text of all tool results).
    """

    def brain(request):
        """Make the calls one by one, then finish.

        Args:
            request: the API request from Claude Code

        Returns:
            The content blocks to answer with.
        """
        done = len(tool_results(request))
        if not request.get("tools") or done >= len(calls):
            return [text("done")]
        name, args = calls[done]
        if "file_path" in args:
            args = args | {"file_path": str(repo / args["file_path"])}
        return [tool(name, **args)]

    repo = copy_repo(tmp_path)
    set_plan(repo, planned)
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
    if seen is not None:
        seen += asked
    return [request["model"] for request in asked], json.dumps(tool_results(asked[-1]))


def test_developer_notes_load_by_themselves(tmp_path):
    """Opening any file in your own session brings in the notes that CLAUDE.md no longer has."""
    for name in ("triage/run.py", "README.md", "Jenkinsfile"):
        folder = tmp_path / name.replace("/", "-")
        folder.mkdir()
        seen = []
        run_session(folder, "Look at this file.", [("Read", {"file_path": name})], seen=seen)
        assert NOTES not in json.dumps(seen[0]) and NOTES in json.dumps(seen[-1])


# Read a file, then try to start planning without being asked to.
SLIP = [("Read", {"file_path": "CLAUDE.md"}), ("Skill", {"skill": "openspec-propose"})]


@pytest.mark.parametrize("session", ["opus", "sonnet"])
@pytest.mark.parametrize("name", [name for name in MODELS if name not in MAY_START_ITSELF])
def test_a_typed_command_picks_its_model(tmp_path, name, session):
    """The whole message runs on the right model, whatever the session uses."""
    used, _ = run_session(tmp_path, f"/{name} add-pager", SLIP, "--model", session)
    assert len(used) >= 2 and all(MODELS[name] in model for model in used), used


def test_everything_else_runs_on_sonnet(tmp_path):
    """Sonnet is the default here, and Claude can't slip into planning by itself."""
    used, results = run_session(tmp_path, "Please propose a change that adds a pager.", SLIP)
    assert len(used) >= 2 and all("sonnet" in model for model in used), used
    assert "disable-model-invocation" in results, results
