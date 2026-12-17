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
# The Groovy jars.
JARS = glob.glob(f"{GROOVY}/groovy*.jar")
needs_groovy = pytest.mark.skipif(
    not JARS or not shutil.which("java"), reason="needs Java, and Groovy jars in GROOVY_LIB"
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


def call(env=ENV, args=None, fail=False):
    """Run triageFailure() with stand-in Jenkins steps.

    Args:
        env: the build's environment variables
        args: arguments for the step
        fail: True to make the build step throw

    Returns:
        What happened: builds started, text echoed and any error that escaped.
    """
    request = json.dumps({"env": env, "args": args or {}, "fail": fail})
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


def test_jenkinsfile_rules():
    """Parameters are always quoted, there is no loop, and the agent stage has no webhooks."""
    text = (ROOT / "Jenkinsfile").read_text()
    assert "triageFailure(" not in text.replace("vars/triageFailure.groovy", "")
    # Parameters reach the shell as quoted variables, never by Groovy interpolation.
    assert not re.search(r"\$\{?params\.|\$\{?env\.FAILED", text)
    for name in ("FAILED_JOB", "FAILED_BUILD", "FAILED_REPO", "FAILED_COMMIT"):
        uses = re.findall(rf".?\${name}.?", text)
        assert uses and all(use == f'"${name}"' for use in uses)
    # The stage that runs Claude never sees a webhook.
    triage_stage = text.split("stage('Triage')")[1].split("stage('Notify')")[0]
    assert "webhook" not in triage_stage.lower()
