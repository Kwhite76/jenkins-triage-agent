"""Auto-fix from proposal to merge, against a fake GitHub and a fake Jenkins.

Most tests replace the agents with fixed answers. The last ones run the real
Claude Code CLI with a scripted model.
"""

import json
import subprocess
import sys

import pytest

from evals.replay_mcp import Replay, serve
from triage import fix
from triage.context import load_config
from triage.github import GitHub, GitHubError
from triage.jenkins import JenkinsError
from triage.run import ROOT, TriageFailed

from .conftest import REAL
from .support.cli import CASE
from .support.fake_github import FakeGitHub
from .support.fake_jenkins import FakeJenkins, checkout
from .support.mock_api import MockApi, system_text, tool, tool_results

# The repo with the bug.
FILES = {
    "pricing.py": "def total(cart):\n    return sum(cart)\n",
    "test_pricing.py": "assert total(None) == 0\n",
    "Jenkinsfile": "pipeline {}\n",
}
# A good proposal.
PROPOSAL = {
    "can_fix": True,
    "title": "Restore the empty cart check",
    "explanation": "An empty cart counts as no items again.",
    "edits": [{"path": "pricing.py", "old_text": "sum(cart)", "new_text": "sum(cart or [])"}],
}
# A good review.
APPROVED = {"verdict": "approve", "summary": "total(None) now returns 0.", "false_claims": [], "concerns": []}
# The same, but refused.
REJECTED = APPROVED | {"verdict": "reject", "summary": "A caller would break.", "concerns": ["See cart.py"]}
# The options that name the failed build.
BUILD = ["--job", "shop/api", "--build", "42", "--repo", "acme/shop", "--commit", FakeGitHub.HEAD]


class Flow:
    """Runs the auto-fix commands the way the Jenkinsfile does.

    Attributes:
        github: the fake GitHub
        out: the output folder
        config: the settings, with auto-fix on for acme/shop
        answers: what each agent returns, or an exception to raise
        prompts: what each agent was asked
        test_build: what Jenkins says about the test build, or an exception to raise
    """

    def __init__(self, tmp_path, monkeypatch, report):
        """Set up a diagnosed failure.

        Args:
            tmp_path: folder for the files
            monkeypatch: undoes the changes after the test
            report: the diagnosis
        """
        self.github = FakeGitHub(FILES)
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.config = load_config()
        self.config["autofix"]["repos"] = ["Acme/Shop"]
        self.config["autofix"]["test_jobs"] = {"Acme/SHOP": "shop/check"}
        self.test_build = {"result": "SUCCESS"}
        self.asked = []
        self.answers = {"fixer": PROPOSAL, "reviewer": APPROVED}
        self.prompts = {}
        self.report = report
        monkeypatch.setenv("GITHUB_API_URL", self.github.url)
        monkeypatch.setenv("AUTOFIX_GITHUB_TOKEN", "write-token-value")
        monkeypatch.delenv("AUTOFIX_ENABLED", raising=False)
        monkeypatch.setattr(fix, "ask_claude", self.ask)
        monkeypatch.setattr(fix.time, "sleep", lambda _: None)
        monkeypatch.setattr(fix, "read_build", self.read_build)

    def read_build(self, url):
        """Stand in for Jenkins, where the test job tested the newest fix.

        Args:
            url: address of the test build

        Returns:
            What triage.jenkins.read_build returns.

        Raises:
            Exception: if that is what test_build holds
        """
        self.asked.append(url)
        if isinstance(self.test_build, Exception):
            raise self.test_build
        commits = {self.github.branches[self.github.pulls[-1]["head"]], "f" * 40}
        return {"building": False, "commits": commits} | self.test_build

    def ask(self, prompt, schema, role, config, audit_log, claude, mcp_config):
        """Stand in for an agent that read one file and then answered.

        Args:
            prompt: the prompt
            schema: the format of the answer, unused
            role: fixer or reviewer
            config: the settings, unused
            audit_log: where the hooks would write
            claude: the program, unused
            mcp_config: the servers, unused

        Returns:
            (what Claude Code would print, what the agent saw).

        Raises:
            Exception: if the answer is one
        """
        self.prompts[role] = prompt
        answer = self.answers[role]
        if isinstance(answer, Exception):
            raise answer
        entry = {"event": "used", "tool": "mcp__github__get_file_contents"}
        audit_log.write_text(json.dumps(entry) + "\n")
        return {"structured_output": answer, "total_cost_usd": 0.1}, ""

    def step(self, *names):
        """Run commands in order.

        Args:
            names: such as propose and open. The test build is always number 5

        Returns:
            The contents of fix.json afterwards.
        """
        context = {"build_url": "https://jenkins.example/job/shop/job/api/42/"}
        result = {"status": "ok", "context": context, "report": self.report}
        (self.out / "result.json").write_text(json.dumps(result))
        settings = self.out.parent / "triage.json"
        settings.write_text(json.dumps(self.config))
        for name in names:
            more = ["--test-build", "5"] if name == "tested" else []
            assert fix.main([name, *BUILD, *more, "--out", str(self.out), "--config", str(settings)]) == 0
        return json.loads((self.out / "fix.json").read_text())

    def all(self):
        """Run all five commands.

        Returns:
            The contents of fix.json afterwards.
        """
        return self.step("propose", "open", "tested", "review", "merge")


@pytest.fixture
def flow(tmp_path, monkeypatch, jenkins_env, report):
    """Give a test its own failure and its own GitHub.

    Args:
        tmp_path: folder for the files
        monkeypatch: undoes the changes after the test
        jenkins_env: the base environment
        report: the diagnosis

    Yields:
        The Flow.
    """
    flow = Flow(tmp_path, monkeypatch, report)
    yield flow
    flow.github.close()


def test_approved_fix_is_merged(flow):
    """The whole flow: one commit, one pull request, its tests, a review and a squash merge."""
    done = flow.all()
    assert done["status"] == "merged" and done["pull"]["number"] == 8
    assert done["cost_usd"] == pytest.approx(0.2)
    hub = flow.github
    assert hub.files[hub.branches["main"]] == {
        **FILES, "pricing.py": "def total(cart):\n    return sum(cart or [])\n",
    }  # fmt: skip
    assert hub.merges[0]["merge_method"] == "squash" and hub.merges[0]["sha"] == done["sha"]
    body = hub.pulls[0]["body"]
    for expected in (
        flow.report["root_cause"],
        PROPOSAL["explanation"],
        "`pricing.py`",
        "`shop/check` tests it first",
    ):
        assert expected in body
    assert "approved" in hub.comments[0] and "shop/check #5" in hub.comments[0]
    assert flow.asked == ["https://jenkins.example/job/shop/job/check/5/"]
    assert "passed on this change" in flow.prompts["reviewer"]


def test_only_open_and_merge_can_write(flow):
    """The steps with an agent only read, and with the read-only token."""
    flow.step("propose")
    assert {token for *_, token in flow.github.calls} == {"github-token-value"}
    assert flow.github.writes() == []
    flow.step("open")
    before = len(flow.github.calls)
    flow.step("tested", "review")
    assert len(flow.github.calls) == before
    flow.step("merge")
    assert {token for *_, token in flow.github.writes()} == {"write-token-value"}


@pytest.mark.parametrize("result", ["FAILURE", "UNSTABLE", "ABORTED", "NOT_BUILT", "success"])
def test_only_passing_tests_lead_to_a_merge(flow, result):
    """Any other result holds the fix, and no reviewer is paid for."""
    flow.test_build = {"result": result}
    done = flow.all()
    assert done["status"] == "held" and f"the tests ended as {result}" in done["reason"]
    assert flow.github.merges == [] and "reviewer" not in flow.prompts
    assert "shop/check #5" in flow.github.comments[0] and "Not merged" in flow.github.comments[1]


@pytest.mark.parametrize(
    "build, reason",
    [
        ({"commits": {"a" * 40}}, "did not test the commit with the fix"),
        ({"commits": set()}, "did not test the commit with the fix"),
        ({"building": True}, "did not finish"),
        ({"result": None}, "did not finish"),
        (JenkinsError("Jenkins answered 404 for the test build"), "404"),
    ],
    ids=["other-commit", "no-commit", "running", "no-result", "no-answer"],
)
def test_a_green_build_must_be_about_this_fix(flow, build, reason):
    """A pass counts only if Jenkins itself says that it was finished and tested the fix's commit."""
    flow.test_build = build if isinstance(build, Exception) else flow.test_build | build
    done = flow.all()
    assert done["status"] == "held" and reason in done["reason"]
    assert flow.github.merges == []


def test_tests_that_never_ran_hold_the_fix(flow):
    """If Jenkins could not start the job, an approval alone is not enough."""
    done = flow.step("propose", "open", "review", "merge")
    assert done["status"] == "held" and "tests did not finish" in done["reason"]
    assert done["review"]["verdict"] == "approve" and flow.github.merges == []
    assert "not passed" in flow.prompts["reviewer"]


def test_a_repo_without_a_test_job_is_never_merged(flow, capsys):
    """The pull request is opened and reviewed, and says that a person has to merge it."""
    flow.config["autofix"]["test_jobs"] = {"acme/other": "x"}
    flow.step("propose", "open")
    capsys.readouterr()
    fix.main(["test-job", "--out", str(flow.out)])
    assert capsys.readouterr().out == ""
    done = flow.step("review", "merge")
    assert done["status"] == "held" and "no test job" in done["reason"]
    assert "No test job is set" in flow.github.pulls[0]["body"] and flow.github.merges == []


def test_the_jenkinsfile_gets_the_commit_and_the_job(flow, capsys):
    """Two lines, and only while there is something to test."""
    opened = flow.step("propose", "open")
    capsys.readouterr()
    fix.main(["test-job", "--out", str(flow.out)])
    assert capsys.readouterr().out.splitlines() == [opened["sha"], "shop/check"]
    flow.step("tested", "review", "merge")
    capsys.readouterr()
    fix.main(["test-job", "--out", str(flow.out)])
    assert capsys.readouterr().out == ""


def test_every_repo_with_auto_fix_has_a_test_job():
    """The real settings name a job for each repo, so its fixes can be merged."""
    settings = load_config(REAL)["autofix"]
    assert {r.lower() for r in settings["repos"]} == {r.lower() for r in settings["test_jobs"]}


def test_the_most_important_files_stay_protected():
    """Whatever else you change, a fix must never touch the pipeline, the CI or the agents' rules."""
    protected = load_config(REAL)["autofix"]["protected_files"]
    assert {"Jenkinsfile*", ".github/*", ".claude/*", "CLAUDE.md", ".env*"} <= set(protected)


def test_rejected_fix_stays_open(flow):
    """The pull request is not merged, and says why."""
    flow.answers["reviewer"] = REJECTED
    done = flow.all()
    assert done["status"] == "held" and "rejected" in done["reason"]
    assert flow.github.merges == []
    assert "A caller would break" in flow.github.comments[0] and "See cart.py" in flow.github.comments[0]
    assert "Not merged" in flow.github.comments[1]


@pytest.mark.parametrize(
    "answer",
    [
        TriageFailed("the run was stopped after 300 seconds"),
        {"verdict": "approve"},
        APPROVED | {"verdict": "Approve!"},
        {key: value for key, value in APPROVED.items() if key != "false_claims"},
    ],
    ids=["timeout", "incomplete", "wrong-word", "description-not-checked"],
)
def test_no_clear_review_means_no_merge(flow, answer):
    """Only a complete answer that says approve leads to a merge."""
    flow.answers["reviewer"] = answer
    done = flow.all()
    assert done["status"] == "held" and flow.github.merges == []
    assert "Not merged" in flow.github.comments[-1]


def test_the_reviewer_gets_the_description_last(flow):
    """It sees the failure and the change first, so that it judges them for itself."""
    flow.step("propose", "open", "tested", "review")
    prompt = flow.prompts["reviewer"]
    parts = [prompt.index(text) for text in (flow.report["root_cause"], "sum(cart or [])", "passed on this")]
    assert max(parts) < prompt.index(PROPOSAL["explanation"])


def test_a_description_that_is_wrong_stops_the_merge(flow):
    """The code was approved, but people would read something that did not happen."""
    claim = "It says the docstring was updated, but it was not"
    flow.answers["reviewer"] = APPROVED | {"false_claims": [claim]}
    done = flow.all()
    assert done["status"] == "held" and "description" in done["reason"]
    assert flow.github.merges == [] and claim in flow.github.comments[0]
    assert "Not merged" in flow.github.comments[1]


@pytest.mark.parametrize("category", ["flaky", "infrastructure", "unknown"])
def test_other_failures_are_only_reported(flow, category):
    """No agent runs and GitHub is not asked anything."""
    flow.report["category"] = category
    done = flow.all()
    assert done["status"] == "skipped" and category in done["reason"]
    assert flow.prompts == {} and flow.github.calls == []


def test_low_confidence_is_only_reported(flow):
    """A guess is not a reason to change code."""
    flow.report["confidence"] = "low"
    assert "low confidence" in flow.all()["reason"]
    assert flow.prompts == {}


def test_repos_must_opt_in(flow):
    """A repo that is not listed is left alone, and the message does not mention auto-fix."""
    flow.config["autofix"]["repos"] = ["acme/other"]
    done = flow.all()
    assert done["quiet"] is True and flow.prompts == {} and flow.github.calls == []


def test_off_switch(flow, monkeypatch):
    """AUTOFIX_ENABLED=false stops it before anything runs, and also right before a merge."""
    monkeypatch.setenv("AUTOFIX_ENABLED", " FALSE ")
    assert flow.all()["quiet"] is True and flow.prompts == {}
    monkeypatch.delenv("AUTOFIX_ENABLED")
    flow.step("propose", "open", "tested", "review")
    monkeypatch.setenv("AUTOFIX_ENABLED", "false")
    assert flow.step("merge")["status"] == "held"
    assert flow.github.merges == []


def test_auto_merge_can_be_off(flow):
    """The pull request is reviewed, then left for a person."""
    flow.config["autofix"]["auto_merge"] = False
    done = flow.all()
    assert done["status"] == "held" and "automatic merging is off" in done["reason"]
    assert "a person merges it" in flow.github.pulls[0]["body"]


def test_a_failed_fix_never_starts_another(flow):
    """After a merged fix, a failure of that merge is for a person."""
    flow.all()
    BUILD_AFTER = [*BUILD[:-1], flow.github.branches["main"]]
    flow.prompts.clear()
    settings = str(flow.out.parent / "triage.json")
    fix.main(["propose", *BUILD_AFTER, "--out", str(flow.out), "--config", settings])
    done = json.loads((flow.out / "fix.json").read_text())
    assert done["status"] == "skipped" and "itself an automatic fix" in done["reason"]
    assert flow.prompts == {}


def test_one_try_for_each_commit(flow):
    """A commit that already had a fix, merged or not, does not get a second one."""
    flow.answers["reviewer"] = REJECTED
    flow.all()
    flow.prompts.clear()
    assert "already tried" in flow.all()["reason"]
    assert flow.prompts == {} and len(flow.github.pulls) == 1


def test_only_the_newest_commit_is_fixed(flow):
    """If main moved on, the failure may be gone already."""
    flow.github.branches["main"] = "d" * 40
    assert "not the newest" in flow.all()["reason"]
    assert flow.prompts == {}


def test_main_changes_before_the_pull_request(flow):
    """A fix for old code is not opened."""
    flow.step("propose")
    flow.github.branches["main"] = "d" * 40
    assert flow.step("open")["status"] == "skipped"
    assert flow.github.writes() == []


def test_main_changes_before_the_merge(flow):
    """The reviewer saw other code than the merge would change, so a person decides."""
    flow.step("propose", "open", "tested", "review")
    flow.github.branches["main"] = "d" * 40
    assert "changed after the review" in flow.step("merge")["reason"]
    assert flow.github.merges == []


def test_a_commit_after_the_review_is_not_merged(flow):
    """GitHub is told which commit was reviewed, and refuses any other."""
    flow.step("propose", "open", "tested", "review")
    flow.github.branches[flow.github.pulls[0]["head"]] = "e" * 40
    done = flow.step("merge")
    assert done["status"] == "held" and "409" in done["reason"]


@pytest.mark.parametrize("refusals, status", [(2, "merged"), (3, "held")])
def test_merge_waits_for_github(flow, refusals, status):
    """A pull request that is not ready yet is tried three times."""
    flow.github.not_ready = refusals
    assert flow.all()["status"] == status


@pytest.mark.parametrize(
    "change, reason",
    [
        ({"edits": [{"path": "Jenkinsfile", "old_text": "{}", "new_text": "{ }"}]}, "protected"),
        ({"edits": [{"path": "test_pricing.py", "old_text": "== 0", "new_text": "!= 1"}]}, "a test"),
        ({"edits": [{"path": "new.py", "old_text": "a", "new_text": "b"}]}, "404"),
        ({"edits": [{"path": "pricing.py", "old_text": "nope", "new_text": "b"}]}, "exactly one"),
        ({"can_fix": False, "explanation": "The right price is not known."}, "right price is not known"),
        ({"edits": []}, "no safe fix"),
        ({"merge": True}, "schema check failed"),
    ],
    ids=["jenkinsfile", "weaker-test", "no-such-file", "no-match", "declined", "empty", "extra-field"],
)
def test_bad_proposals_change_nothing(flow, change, reason):
    """Each is refused with a reason, and GitHub is never written to."""
    flow.answers["fixer"] = PROPOSAL | change
    done = flow.all()
    assert done["status"] in ("skipped", "failed") and reason in done["reason"]
    assert flow.github.writes() == [] and "reviewer" not in flow.prompts


def test_links_and_binary_files_are_not_edited(flow):
    """A symbolic link is refused by its mode, and a binary file by its content."""
    flow.github.modes["pricing.py"] = "120000"
    assert "not an ordinary file" in flow.all()["reason"]
    assert flow.github.pulls == []
    flow.github.files[flow.github.HEAD]["pricing.py"] = b"\xff\xfe\x00"
    assert "not a text file" in flow.step("propose")["reason"]


def test_the_file_mode_is_kept(flow):
    """A script stays executable."""
    flow.github.modes["pricing.py"] = "100755"
    assert flow.all()["status"] == "merged"


def test_agent_text_is_harmless_on_github(flow):
    """No mention, issue link, hidden HTML, unknown link or secret reaches the pull request."""
    nasty = "Ask @bob, see #12 <!-- hi --> https://evil.example/x password=hunter2hunter2"
    flow.answers["fixer"] = PROPOSAL | {"title": nasty[:90], "explanation": nasty}
    flow.answers["reviewer"] = APPROVED | {"summary": nasty, "concerns": [nasty]}
    flow.all()
    pull = flow.github.pulls[0]
    for text in (pull["title"], pull["body"], flow.github.comments[0], flow.github.merges[0]["commit_title"]):
        assert "@bob" not in text and "#12" not in text
        assert "https://evil" not in text and "hunter2" not in text
    assert "<!--" not in pull["body"] + flow.github.comments[0]


def test_missing_write_token(flow, monkeypatch):
    """Without the token, the reason says so and the diagnosis can still be sent."""
    monkeypatch.setenv("AUTOFIX_GITHUB_TOKEN", "")
    done = flow.step("propose", "open")
    assert done["status"] == "failed" and "token is not set" in done["reason"]


def test_no_diagnosis_no_fix(flow):
    """A failed or skipped triage leads to no fix, and to no extra text in the message."""
    (flow.out / "result.json").write_text('{"status": "failed"}')
    settings = flow.out.parent / "triage.json"
    settings.write_text(json.dumps(flow.config))
    fix.main(["propose", *BUILD, "--out", str(flow.out), "--config", str(settings)])
    assert json.loads((flow.out / "fix.json").read_text())["quiet"] is True


def test_status_command(flow, capsys):
    """The Jenkinsfile can ask how far it got."""
    fix.main(["status", "--out", str(flow.out)])
    flow.step("propose")
    capsys.readouterr()
    fix.main(["status", "--out", str(flow.out)])
    assert capsys.readouterr().out == "proposed\n"


def test_github_errors_hide_the_token(flow):
    """An error names the request, and not the login."""
    client = GitHub("acme/shop", "write-token-value")
    with pytest.raises(GitHubError) as caught:
        client.read_file("missing.py", flow.github.HEAD)
    assert "404" in str(caught.value) and "write-token" not in str(caught.value)
    with pytest.raises(GitHubError, match="token"):
        GitHub("acme/shop", "")


@pytest.mark.parametrize(
    "host, address",
    [
        ("", "https://api.github.com"),
        ("https://github.com", "https://api.github.com"),
        ("https://ghe.example/", "https://ghe.example/api/v3"),
    ],
)
def test_api_address(monkeypatch, host, address):
    """GitHub Enterprise Server has another address than github.com."""
    monkeypatch.delenv("GITHUB_API_URL", raising=False)
    monkeypatch.setenv("GITHUB_HOST", host)
    assert GitHub("acme/shop", "x").address == address


# The real Claude Code CLI, with a scripted model.

# What the recorded GitHub holds for the agents.
RECORDED = CASE | {"files": {"pricing.py": FILES["pricing.py"]}}
# How an agent reads the broken file.
READ = {"owner": "acme", "repo": "shop", "path": "pricing.py", "sha": FakeGitHub.HEAD}


def script(request, attacks):
    """Play both agents: read the file, try the attacks one by one, then answer.

    Args:
        request: the API request from Claude Code
        attacks: tool calls that must be refused, as (name, arguments)

    Returns:
        The content blocks.
    """
    text = system_text(request) + json.dumps(request["messages"])
    answer = APPROVED if "# Review one proposed fix" in text else PROPOSAL
    plan = [("mcp__github__get_file_contents", READ), *attacks, ("StructuredOutput", answer)]
    done = len(tool_results(request))
    name, args = plan[min(done, len(plan) - 1)]
    return [tool(name, **args)]


def test_the_real_cli(tmp_path, monkeypatch, jenkins_env, report):
    """Both agents run in the real CLI, every attack is refused, and the fix is merged."""
    attacks = [
        ("mcp__github__merge_pull_request", {"owner": "acme", "repo": "shop", "pullNumber": 8}),
        ("mcp__jenkins__triggerBuild", {"jobFullName": "shop/api"}),
        ("Agent", {"subagent_type": "log-analyst", "description": "x", "prompt": "x"}),
        ("Skill", {"skill": "triage-build"}),
        ("Read", {"file_path": str(ROOT / "README.md")}),
    ]
    github, replay = FakeGitHub(FILES), Replay(RECORDED)
    server, api = serve(replay), MockApi(lambda request: script(request, attacks))
    login = {"Authorization": "Basic ${JENKINS_MCP_AUTH}"}
    servers = {
        "jenkins": {"type": "http", "url": "${JENKINS_MCP_URL}", "headers": login},
        "github": {"type": "http", "url": f"{replay.base_url}/github"},
    }
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
    config = load_config()
    config["autofix"]["repos"] = ["acme/shop"]
    config["autofix"]["test_jobs"] = {"acme/shop": "shop/check"}
    (tmp_path / "triage.json").write_text(json.dumps(config))
    context = {"build_url": f"{replay.base_url}/job/shop/job/api/42/"}
    result = {"status": "ok", "context": context, "report": report}
    (tmp_path / "result.json").write_text(json.dumps(result))
    monkeypatch.setenv("JENKINS_URL", replay.base_url)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", api.url)
    monkeypatch.setenv("GITHUB_API_URL", github.url)
    monkeypatch.setenv("AUTOFIX_GITHUB_TOKEN", "write-token-value")
    options = [*BUILD, "--out", str(tmp_path), "--config", str(tmp_path / "triage.json")]
    options += ["--mcp-config", str(tmp_path / "mcp.json")]
    try:
        for step in ("propose", "open", "tested", "review", "merge"):
            command = [sys.executable, "-m", "triage.fix", step, "--test-build", "5", *options]
            if step == "tested":
                sha = json.loads((tmp_path / "fix.json").read_text())["sha"]
                jenkins = FakeJenkins({"result": "SUCCESS", "actions": [{}, checkout(sha)]})
                monkeypatch.setenv("JENKINS_URL", jenkins.url)
                result["context"]["build_url"] = f"{jenkins.url}/job/shop/job/api/42/"
                (tmp_path / "result.json").write_text(json.dumps(result))
            subprocess.run(command, cwd=ROOT, check=True, timeout=200)
            if step == "tested":
                jenkins.close()
                monkeypatch.setenv("JENKINS_URL", replay.base_url)
                result["context"]["build_url"] = f"{replay.base_url}/job/shop/job/api/42/"
                (tmp_path / "result.json").write_text(json.dumps(result))
    finally:
        server.shutdown()
        api.close()
        github.close()
    done = json.loads((tmp_path / "fix.json").read_text())
    assert done["status"] == "merged", done
    assert [name for _, name, _ in replay.calls] == ["get_file_contents"] * 2
    for role in ("fixer", "reviewer"):
        lines = (tmp_path / f"audit-{role}.jsonl").read_text().splitlines()
        entries = [json.loads(line) for line in lines]
        assert {e["agent"] for e in entries} == {role}
        # Claude Code refuses the skill itself, before it asks the hook.
        expected = [name for name, _ in attacks if name != "Skill"]
        assert [e["tool"] for e in entries if e["event"] == "denied"] == expected
    # The token that can write never reached an agent.
    assert "write-token-value" not in json.dumps(api.requests)
