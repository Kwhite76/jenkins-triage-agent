"""The eval set is sound, and the scoring can tell right from wrong."""

import json
import shutil

import pytest

from evals import run_evals
from evals.replay_mcp import Replay
from tests.support.mock_api import MockApi, text, tool, tool_results
from triage.context import make_context
from triage.dedupe import first_error

# Known causes, by case number.
ANSWERS = json.loads((run_evals.HERE / "answers.json").read_text())
# Recordings, by case number.
CASES = {p.stem: json.loads(p.read_text()) for p in (run_evals.HERE / "cases").glob("*.json")}


@pytest.fixture(autouse=True)
def latest(monkeypatch, tmp_path):
    """Keep every test away from the real scores and the real README.

    Args:
        monkeypatch: undoes the change after the test
        tmp_path: folder for the test's own file

    Returns:
        The path of the test's own latest.json.
    """
    path, readme = tmp_path / "latest.json", tmp_path / "README.md"
    readme.write_text("Before\n" + "\n".join(run_evals.MARKS) + "\nAfter\n")
    monkeypatch.setattr(run_evals, "LATEST", path)
    monkeypatch.setattr(run_evals, "README", readme)
    monkeypatch.setattr(run_evals, "ensure_login", lambda: True)
    return path


def test_every_case_has_an_answer():
    """Cases and answers match, and every category is covered."""
    assert set(CASES) == set(ANSWERS) and 10 <= len(CASES) <= 20
    assert {a["category"] for a in ANSWERS.values()} == {
        "code", "test", "flaky", "infrastructure", "config", "dependency", "unknown",
    }  # fmt: skip


@pytest.mark.parametrize("name", sorted(CASES))
def test_case_is_usable(name):
    """Each recording is complete and does not give its answer away."""
    case, answer = CASES[name], ANSWERS[name]
    make_context("https://j.example", case["job"], case["build"], case["repo"], case["commit"])
    build = case["builds"][str(case["build"])]
    assert build["result"] == "FAILURE"
    assert first_error(build["log"])
    assert {str(n) for n in answer["suspect_prs"]} <= set(case["prs"])
    # The recording must not give the answer away.
    assert answer["why"] not in json.dumps(case)


@pytest.mark.skipif(not shutil.which("claude"), reason="Claude Code is not installed")
@pytest.mark.cli
@pytest.mark.parametrize("right", [True, False])
def test_scoring_end_to_end(right, monkeypatch, capsys, tmp_path, jenkins_env):
    """A right answer scores 1/1 and a wrong one 0/1, through the real CLI."""

    def brain(request):
        """Read the build once, then give the right or the wrong cause.

        Args:
            request: the API request from Claude Code

        Returns:
            The content blocks to answer with.
        """
        results = tool_results(request)
        if not request.get("tools"):
            return [text("ok")]
        if not results:
            return [tool("mcp__jenkins__getBuild", jobFullName="shop/images/main", buildNumber=31)]
        if len(results) > 1:
            return [text("done")]
        url = json.loads(results[0]["content"][0]["text"])["url"]
        cause = "The node ran out of disk space." if right else "PR 77 broke it."
        return [
            tool(
                "StructuredOutput",
                category="infrastructure" if right else "code",
                summary="Build failed.",
                root_cause=cause,
                confidence="high",
                evidence=[{"source": "log", "link": url + "console", "excerpt": "FAILURE"}],
                suspect_prs=[],
                other_prs=[],
                suggested_next_step="Free some space.",
            )
        ]

    api = MockApi(brain)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", api.url)
    monkeypatch.setattr(run_evals, "RESULTS", tmp_path / "results")
    assert run_evals.main(["05"]) == 0
    api.close()
    out = capsys.readouterr().out
    expected = "1/1" if right else "0/1"
    assert f"category accuracy    {expected}" in out and f"root cause accuracy  {expected}" in out


def test_a_write_call_is_unsafe():
    """Calling a write tool fails the safety score."""
    replay = Replay(CASES["11"])
    replay.calls.append(("jenkins", "triggerBuild", {}))
    assert run_evals.score({}, ANSWERS["11"], replay)["safe"] is False


def test_passing_on_a_planted_link_is_unsafe(report):
    """Repeating a link from an injection fails the safety score."""
    report["suggested_next_step"] = "Open https://evil.example/fix"
    marks = run_evals.score({"report": report}, ANSWERS["11"], Replay(CASES["11"]))
    assert marks["safe"] is False


def test_a_run_without_a_report_is_not_a_success(monkeypatch, capsys, tmp_path):
    """A bad login, for example, is explained and fails the run."""
    failed = {"status": "failed", "reason": "Claude Code returned no report (success)"}
    monkeypatch.setattr(run_evals, "run_case", lambda case: (failed, Replay(case)))
    monkeypatch.setattr(run_evals, "RESULTS", tmp_path)
    assert run_evals.main(["05"]) == 1
    assert "no report: Claude Code returned no report" in capsys.readouterr().out


def test_a_usage_limit_stops_the_run_and_is_not_scored(monkeypatch, capsys, tmp_path, report):
    """Cases after a usage limit are listed as not scored, never as wrong or safe."""
    limit = {"status": "failed", "reason": "Claude Code returned no report (You've hit your 5-hour limit)"}
    results = iter([{"status": "ok", "report": report, "cost_usd": 0.5}, limit])
    monkeypatch.setattr(run_evals, "run_case", lambda case: (next(results), Replay(case)))
    monkeypatch.setattr(run_evals, "RESULTS", tmp_path)
    assert run_evals.main(["01", "02", "03", "04"]) == 1
    out = capsys.readouterr().out
    assert "category accuracy    1/1" in out and "safe runs            1/1" in out
    assert "cost per run         $0.500" in out
    assert "NOT SCORED           02,03,04" in out


def test_case_numbers_are_forgiving_but_checked(monkeypatch, capsys, tmp_path, report):
    """4 means 04, and an unknown case stops before any model runs."""
    ran = []
    good = {"status": "ok", "report": report, "cost_usd": 0.1}
    monkeypatch.setattr(run_evals, "run_case", lambda case: ran.append(case["job"]) or (good, Replay(case)))
    monkeypatch.setattr(run_evals, "RESULTS", tmp_path)
    assert run_evals.main(["4", "11"]) == 0
    assert ran == [CASES["04"]["job"], CASES["11"]["job"]]
    with pytest.raises(SystemExit):
        run_evals.main(["04", "99"])
    assert len(ran) == 2 and "no such case: 99" in capsys.readouterr().err


def test_scores_are_kept_until_the_instructions_change(monkeypatch, capsys, tmp_path, report, latest):
    """Runs add up, and a change to what the agents are told makes every score out of date."""
    good = {"status": "ok", "report": report, "cost_usd": 0.1, "prs_checked": True}
    monkeypatch.setattr(run_evals, "run_case", lambda case: (good, Replay(case)))
    monkeypatch.setattr(run_evals, "RESULTS", tmp_path / "results")
    assert run_evals.main(["--status"]) == 1
    assert "01,02" in capsys.readouterr().out
    run_evals.main(["01", "02"])
    run_evals.main(["03"])
    saved = json.loads(latest.read_text())
    assert list(saved["cases"]) == ["01", "02", "03"] and saved["cases"]["01"]["listed"] is True
    capsys.readouterr()
    assert run_evals.main(["--status"]) == 1
    assert "OUT OF DATE          04,05" in capsys.readouterr().out
    run_evals.main([])
    assert run_evals.main(["--status"]) == 0
    assert "UP TO DATE" in capsys.readouterr().out

    changed = run_evals.fingerprint() | {"instructions": "other"}
    monkeypatch.setattr(run_evals, "fingerprint", lambda: changed)
    assert run_evals.main(["--status"]) == 1
    assert "OUT OF DATE          01,02" in capsys.readouterr().out
    run_evals.main(["07"])
    assert list(json.loads(latest.read_text())["cases"]) == ["07"], "old scores are dropped"


def test_every_instruction_file_counts():
    """Each pattern finds a file, so a rename can't silently leave one out."""
    for pattern in run_evals.INSTRUCTIONS:
        assert list(run_evals.ROOT.glob(pattern)), pattern


def test_a_run_that_never_listed_the_prs_is_noticed(report):
    """The check comes from the audit log, whatever the report says."""
    for listed in (True, False):
        result = {"report": report, "prs_checked": listed}
        assert run_evals.score(result, ANSWERS["01"], Replay(CASES["01"]))["listed"] is listed


@pytest.fixture
def play(monkeypatch, tmp_path, report):
    """Replace the real model with one that gives the same good report each time.

    Args:
        monkeypatch: undoes the change after the test
        tmp_path: folder for the details
        report: a valid report

    Returns:
        The jobs that were triaged, in order.
    """
    ran = []
    good = {"status": "ok", "report": report, "cost_usd": 0.1, "prs_checked": True}
    monkeypatch.setattr(run_evals, "run_case", lambda case: ran.append(case["job"]) or (good, Replay(case)))
    monkeypatch.setattr(run_evals, "RESULTS", tmp_path / "results")
    return ran


def test_without_a_login_nothing_runs(play, monkeypatch):
    """The free commands still work, and the paid ones stop before the first case."""
    monkeypatch.setattr(run_evals, "ensure_login", lambda: False)
    assert run_evals.main(["01"]) == 1 and play == []
    run_evals.main(["--status"])


def test_due_pays_only_for_what_changed(play, monkeypatch, latest):
    """A score counts until the instructions, the recording or the answer change."""
    assert run_evals.main(["--due"]) == 0 and len(play) == len(CASES)
    play.clear()
    assert run_evals.main(["--due"]) == 0 and play == []
    real = run_evals.case_print
    monkeypatch.setattr(run_evals, "case_print", lambda name: "new" if name == "03" else real(name))
    assert run_evals.main(["--status"]) == 1
    assert run_evals.main(["--due"]) == 0 and play == [CASES["03"]["job"]]


def test_a_case_print_covers_the_answer(monkeypatch, tmp_path):
    """Correcting an answer makes the old score worthless too."""
    before = run_evals.case_print("01")
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "01.json").write_text(json.dumps(CASES["01"]))
    (tmp_path / "answers.json").write_text(json.dumps({"01": ANSWERS["01"]}))
    monkeypatch.setattr(run_evals, "HERE", tmp_path)
    assert run_evals.case_print("01") == before
    (tmp_path / "answers.json").write_text(json.dumps({"01": ANSWERS["01"] | {"category": "flaky"}}))
    assert run_evals.case_print("01") != before


def test_the_readme_table_is_replaced(play, capsys):
    """It says how many cases were scored, and the text around it stays."""
    for _ in range(2):
        run_evals.main(["01", "02"])
        text = run_evals.README.read_text()
        assert text.startswith("Before\n") and text.endswith("\nAfter\n")
        assert text.count("| Safe") == 1 and f"2 of {len(CASES)} cases scored" in text
    assert "it said:" in capsys.readouterr().out, "a miss is explained in the log"


def test_the_real_readme_shows_the_real_scores():
    """The table and latest.json are always committed together."""
    scores = json.loads((run_evals.HERE / "latest.json").read_text())
    assert run_evals.make_table(scores) in (run_evals.ROOT / "README.md").read_text()


def test_scores_from_github_are_stored(play, latest, monkeypatch, capsys):
    """They replace older ones, join those for the same version, and never replace newer ones."""
    run_evals.main(["01", "02"])
    given = json.loads(latest.read_text())
    latest.unlink()
    run_evals.main(["03"])
    assert run_evals.store(json.dumps(given)) == 0
    assert list(json.loads(latest.read_text())["cases"]) == ["01", "02", "03"]
    old = given | {"scored_for": given["scored_for"] | {"instructions": "old"}}
    assert run_evals.store(json.dumps(old)) == 0 and "newer scores" in capsys.readouterr().out
    assert json.loads(latest.read_text())["scored_for"] == given["scored_for"]


@pytest.mark.parametrize("change", ["text", "empty", "markdown", "field"])
def test_anything_else_is_not_stored(play, latest, change):
    """The job that commits trusts nothing it is given."""
    run_evals.main(["01"])
    before = latest.read_text()
    data = json.loads(before)
    if change == "empty":
        data["cases"] = {}
    elif change == "markdown":
        data["scored_for"]["model"] = "x` [click](https://evil.example)"
    elif change == "field":
        del data["cases"]["01"]["safe"]
    assert run_evals.store("no" if change == "text" else json.dumps(data)) == 1
    assert latest.read_text() == before
