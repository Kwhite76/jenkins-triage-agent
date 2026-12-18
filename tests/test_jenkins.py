"""The shared library step and the triage job.

These run on plain Groovy with stand-in steps, not inside Jenkins.
"""

import glob
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from triage.run import ROOT

# The folder with the Groovy jars.
GROOVY = os.environ.get("GROOVY_LIB") or next(iter(glob.glob("/opt/gradle*/lib")), "")
# The Groovy jars. Debian keeps two of its parts, antlr and asm, in jars of their own.
JARS = [jar for name in ("groovy", "antlr", "asm") for jar in glob.glob(f"{GROOVY}/{name}*.jar")]
# Where GROOVY_LIB is set, as in the test container, a missing part is a failure and not a skip.
needs_groovy = pytest.mark.skipif(
    "GROOVY_LIB" not in os.environ and (not JARS or not shutil.which("java")),
    reason="needs Java, and Groovy jars in GROOVY_LIB",
)
# The script with the stand-in Jenkins steps.
HARNESS = Path(__file__).parent / "groovy" / "harness.groovy"
# What Jenkins sets for a failing build.
ENV = {
    "JOB_NAME": "shop/api",
    "BUILD_NUMBER": "42",
    "GIT_URL": "https://bob:token@github.com/acme/shop.git",
    "GIT_COMMIT": "abcdef1234",
}


def groovy(*args):
    """Run Groovy.

    Args:
        args: arguments for the groovy command

    Returns:
        The finished process.
    """
    command = ["java", "-cp", ":".join(JARS), "groovy.ui.GroovyMain", *args]
    return subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)


def call(env=ENV, args=None, fail=False, causes=()):
    """Run triageFailure() with stand-in Jenkins steps.

    Args:
        env: the build's environment variables
        args: arguments for the step
        fail: True to make the build step throw
        causes: what started the build, or None if Jenkins won't say

    Returns:
        What happened: builds started, text echoed and any error that escaped.
    """
    request = json.dumps({"env": env, "args": args or {}, "fail": fail, "causes": causes})
    done = groovy(str(HARNESS), str(ROOT / "vars" / "triageFailure.groovy"), request)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_groovy
def test_starts_the_triage_job_without_waiting():
    """The triage job gets the right values, and the failing build does not wait."""
    seen = call()
    assert seen["threw"] is None
    assert seen["builds"] == [
        {
            "job": "/jenkins-triage",
            "wait": False,
            "propagate": False,
            "parameters": {
                "FAILED_JOB": "shop/api",
                "FAILED_BUILD": "42",
                "FAILED_REPO": "acme/shop",
                "FAILED_COMMIT": "abcdef1234",
            },
        }
    ]


@needs_groovy
def test_an_error_never_reaches_the_failing_build():
    """If the triage job can't start, the error is caught and logged."""
    seen = call(fail=True)
    assert seen["threw"] is None
    assert "not affected" in seen["echoes"][0]


@needs_groovy
@pytest.mark.parametrize(
    "extra, args",
    [
        ({"TRIAGE_RUN": "true"}, {}),
        ({"JOB_NAME": "jenkins-triage"}, {}),
        ({"JOB_NAME": "ops/triage"}, {"triageJob": "/ops/triage"}),
        ({"TRIAGE_ENABLED": " FALSE "}, {}),
    ],
    ids=["inside-a-triage", "triage-job", "custom-triage-job", "kill-switch"],
)
def test_does_not_start(extra, args):
    """No triage starts from the triage job itself or when the kill switch is on."""
    seen = call({**ENV, **extra}, args)
    assert seen["builds"] == [] and seen["threw"] is None


@needs_groovy
def test_a_failed_test_of_a_fix_starts_no_triage():
    """Only a build that the triage job started is left alone. If in doubt, people hear about it."""
    by_triage = {"upstreamProject": "jenkins-triage", "upstreamBuild": 3}
    assert call(causes=[{"userId": "jade"}, by_triage])["builds"] == []
    for causes in ([], [{"userId": "jade"}], [{"upstreamProject": "shop/nightly"}], None):
        seen = call(causes=causes)
        assert len(seen["builds"]) == 1 and seen["threw"] is None


@needs_groovy
@pytest.mark.parametrize(
    "url, repo",
    [
        ("git@github.com:acme/shop.git", "acme/shop"),
        ("ssh://git@ghe.example/acme/shop", "acme/shop"),
        (None, ""),
    ],
)
def test_repo_from_address(url, repo):
    """The repo name is read from each kind of Git address."""
    seen = call({**ENV, "GIT_URL": url})
    assert seen["builds"][0]["parameters"]["FAILED_REPO"] == repo


@needs_groovy
def test_jenkinsfile_is_valid_groovy():
    """The Jenkinsfile parses. This does not prove it runs in Jenkins."""
    script = f"new GroovyShell().parse(new File('{ROOT / 'Jenkinsfile'}')); println 'parsed'"
    assert "parsed" in groovy("-e", script).stdout


# What "triage.fix test-job" prints for a repo with a test job.
TEST_JOB = "abc123\ndemo/shop-check\n"


def play(statuses, dry_run=False, fail="", test_job=TEST_JOB, builds=None):
    """Run the Jenkinsfile's stages with stand-in steps.

    Args:
        statuses: what "triage.fix status" answers, in turn
        dry_run: the DRY_RUN parameter
        fail: text of a command that should fail
        test_job: what "triage.fix test-job" prints
        builds: a list that gets every build that was started, or None

    Returns:
        The commands in order, as (stage, module and arguments, credentials).
    """
    request = {"env": {"NODE_NAME": "triage"}, "params": {"DRY_RUN": dry_run}}
    request |= {"statuses": statuses, "fail": fail, "testJob": test_job}
    script = Path(__file__).parent / "groovy" / "pipeline.groovy"
    done = groovy(str(script), str(ROOT / "Jenkinsfile"), json.dumps(request))
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen["threw"] is None, seen["threw"]
    if builds is not None:
        builds += seen["builds"]
    found = []
    for entry in seen["commands"]:
        text = entry.get("command", "")
        module = re.search(
            r"-m (triage\.\w+(?: (?:propose|open|test-job|TESTS|tested|review|merge|status))?)", text
        )
        if module:
            extra = next((x for x in ("list-targets", "outcome", "dry-run") if f"--{x}" in text), None)
            found.append((entry["stage"], module.group(1), extra, entry["logins"]))
    return found


def names(commands):
    """Keep only what ran.

    Args:
        commands: the result of play

    Returns:
        Module names, without the questions that change nothing.
    """
    return [
        name + (" outcome" if extra == "outcome" else "")
        for _, name, extra, _ in commands
        if extra != "list-targets" and not name.endswith(("status", "test-job"))
    ]


# The steps of a whole auto-fix that ends in a merge, with two platforms.
MERGED = [
    "triage.run", "triage.fix propose", "triage.fix open", "triage.notify", "triage.notify",
    "triage.fix TESTS", "triage.fix tested", "triage.fix review", "triage.fix merge", "triage.dedupe",
    "triage.notify outcome", "triage.notify outcome",
]  # fmt: skip


@needs_groovy
def test_pipeline_order():
    """The pull request is announced, tested, reviewed and merged, and then the outcome is sent."""
    builds = []
    assert names(play(["proposed", "opened", "opened", "merged"], builds=builds)) == MERGED
    commit = [{"name": "COMMIT", "value": "abc123"}]
    expected = {"job": "/demo/shop-check", "wait": True, "propagate": False, "parameters": commit}
    assert [build["settings"] for build in builds] == [expected]
    assert builds[0]["logins"] == [], "the code of the fix must not see a login"


@needs_groovy
def test_pipeline_without_a_test_job():
    """Nothing is built, and the merge step still runs, to say why the fix is held."""
    done = names(play(["proposed", "opened", "opened", "held"], test_job=""))
    assert "triage.fix TESTS" not in done and "triage.fix tested" not in done
    assert "triage.fix merge" in done and "triage.notify outcome" in done


@needs_groovy
def test_pipeline_without_a_fix():
    """With nothing to fix, it triages and notifies, as it does without auto-fix."""
    expected = ["triage.run", "triage.fix propose", "triage.notify", "triage.notify"]
    assert names(play(["skipped"] * 3)) == expected


@needs_groovy
def test_pipeline_when_held():
    """A fix that is not merged is reported, and repeats of the failure stay silent."""
    assert names(play(["proposed", "opened", "opened", "held"])) == [
        n for n in MERGED if n != "triage.dedupe"
    ]


@needs_groovy
@pytest.mark.parametrize(
    "fail", ["triage.run", "triage.fix propose", "triage.fix open", "TESTS", "fix tested", "fix review"]
)
def test_pipeline_survives_a_broken_step(fail):
    """Whatever breaks, people still get a message."""
    done = names(play(["proposed", "opened", "opened", "opened", "opened"], fail=fail))
    assert "triage.notify" in done and "triage.notify outcome" in done


@needs_groovy
def test_a_broken_review_still_reaches_the_merge_step():
    """That step then says on the pull request that it was not merged."""
    done = names(play(["proposed", "opened", "opened", "held"], fail="triage.fix review"))
    assert "triage.fix merge" in done and "triage.notify outcome" in done


@needs_groovy
def test_dry_run_writes_nothing():
    """A dry run proposes a fix at most. It opens no pull request and sends no message."""
    commands = play(["proposed"] * 4, dry_run=True)
    assert "triage.fix open" not in names(commands) and "triage.fix merge" not in names(commands)
    assert [extra for _, name, extra, _ in commands if name == "triage.notify"] == ["dry-run"]


@needs_groovy
def test_each_command_gets_only_its_own_credentials():
    """No step with an agent can write to GitHub or chat, and no other step can use Claude."""
    reading = ["triage-jenkins-reader", "triage-github-reader", "triage-claude"]
    for _, name, extra, logins in play(["proposed", "opened", "opened", "merged"]):
        if name in ("triage.run", "triage.fix propose", "triage.fix review"):
            assert logins == reading
        elif name in ("triage.fix open", "triage.fix merge"):
            assert logins == ["triage-github-writer"]
        elif name == "triage.fix tested":
            assert logins == ["triage-jenkins-reader"]
        elif name == "triage.notify" and extra != "list-targets":
            assert len(logins) == 1 and logins[0].endswith("-webhook")
        else:
            assert logins == []


def test_jenkinsfile_rules():
    """Parameters are always quoted, there is no loop, and the agent stage has no webhooks."""
    text = (ROOT / "Jenkinsfile").read_text()
    assert "triageFailure(" not in text.replace("vars/triageFailure.groovy", "")
    # Parameters reach the shell as quoted variables, never by Groovy interpolation.
    assert not re.search(r"\$\{?params\.|\$\{?env\.FAILED", text)
    for name in ("FAILED_JOB", "FAILED_BUILD", "FAILED_REPO", "FAILED_COMMIT"):
        uses = re.findall(rf".?\${name}.?", text)
        assert uses and all(use == f'"${name}"' for use in uses)
    # The function that runs Claude never sees a webhook or the token that can write.
    agent = text.split("void runAgent(")[1].split("\n}\n")[0]
    assert "triage-claude" in agent and not re.search("webhook|writer", agent.lower())
    assert text.count("triage-claude") == text.count("'triage-github-writer'") == 1
