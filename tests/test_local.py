"""The throwaway Jenkins: its settings agree with the project, and the demo driver works.

Nothing here starts Docker or Jenkins. The driver talks to a small fake Jenkins.
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yaml

from local.jenkins import demo
from triage.context import load_config
from triage.run import ROOT

# The files of the throwaway Jenkins.
FOLDER = ROOT / "local" / "jenkins"
# Its settings, as Jenkins reads them.
CASC = yaml.safe_load((FOLDER / "jenkins.yaml").read_text())
# Its containers.
COMPOSE = yaml.safe_load((FOLDER / "compose.yaml").read_text())["services"]
# The setup script.
SCRIPT = (ROOT / "local" / "jenkins.ps1").read_text()


def credential_ids():
    """List the credentials that jenkins.yaml creates.

    Returns:
        Their IDs.
    """
    domain = CASC["credentials"]["system"]["domainCredentials"][0]["credentials"]
    return {next(iter(item.values()))["id"] for item in domain}


def test_every_credential_the_job_needs_exists():
    """The Jenkinsfile and the default targets find their credentials."""
    needed = set(re.findall(r"credentialsId: '([\w-]+)'", (ROOT / "Jenkinsfile").read_text()))
    notify = load_config()["notify"]
    needed |= {notify["targets"][name]["credential_id"] for name in notify["default"]}
    assert needed <= credential_ids()


def test_the_readers_account_can_only_read():
    """The agent's Jenkins user has exactly the three read permissions."""
    entries = CASC["jenkins"]["authorizationStrategy"]["globalMatrix"]["entries"]
    users = {e["user"]["name"]: e["user"]["permissions"] for e in entries}
    assert users["triage-reader"] == ["Overall/Read", "Job/Read", "View/Read"]
    assert set(users) == {"admin", "triage-reader"}


def test_every_value_in_the_settings_is_provided():
    """Each ${NAME} in jenkins.yaml is a secret the script saves, or is set in compose.yaml."""
    wanted = set(
        re.findall(r"\$\{(\w+)\}", re.sub(r"(?m)^\s*#.*$", "", (FOLDER / "jenkins.yaml").read_text()))
    )
    saved = set(re.findall(r"Save-Secret '(\w+)'", SCRIPT))
    saved |= {
        n
        for group in re.findall(r"foreach \(\$name in ('[A-Z_', ]+)\)", SCRIPT)
        for n in re.findall(r"\w+", group)
    }
    assert wanted <= saved | set(COMPOSE["jenkins"]["environment"])


def test_only_the_controller_sees_the_secrets():
    """The node that runs the agent has no access to the folder with secrets."""
    assert "/run/secrets" in json.dumps(COMPOSE["jenkins"]["volumes"])
    assert "secrets" not in json.dumps(COMPOSE["agent"]).lower()


def test_jenkins_answers_only_on_this_pc():
    """The port is bound to 127.0.0.1, and every file uses the same address."""
    assert COMPOSE["jenkins"]["ports"] == ["127.0.0.1:8090:8090"]
    assert CASC["unclassified"]["location"]["url"] == f"{demo.JENKINS}/"
    assert f"{demo.JENKINS}/" in (FOLDER / "start-agent.sh").read_text()


def test_the_job_declares_the_same_parameters_as_the_jenkinsfile():
    """Jenkins drops unknown parameters on a first run, so both lists must match."""
    scripts = "\n".join(job["script"] for job in CASC["jobs"])
    declared = set(re.findall(r"(?:string|boolean)Param\('(\w+)'", scripts))
    used = set(re.findall(r"(?:string|booleanParam)\(name: '(\w+)'", (ROOT / "Jenkinsfile").read_text()))
    assert declared == used


class FakeJenkins:
    """Enough of Jenkins for one demo run.

    Attributes:
        result: how the demo build ends
        triage: the triage job's result and log, and its result.json or None
        asked: every request, as "METHOD path"
        httpd: the server
        url: its address
    """

    def __init__(self, result, triage=None):
        """Start the server on a free port.

        Args:
            result: how the demo build ends
            triage: (job result, log, result.json or None) of the triage
        """
        self.result, self.triage, self.asked = result, triage, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            """Handles the requests of the demo driver."""

            def log_message(self, *args):
                """Keep the server quiet.

                Args:
                    args: what the base class passes, unused
                """

            def do_GET(self):
                """Answer from the script in page()."""
                self.answer(outer.page(self.path.split("?")[0]))

            def do_POST(self):
                """Accept a build request, as Jenkins does, with the queue item's address."""
                outer.asked.append(f"POST {self.path}")
                self.send_response(201)
                self.send_header("Location", f"{outer.url}/queue/item/5/")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def answer(self, body):
                """Send a page, or 404 if there is none.

                Args:
                    body: the page, as text or JSON, or None
                """
                data = (body if isinstance(body, str) else json.dumps(body)).encode()
                self.send_response(404 if body is None else 200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def page(self, path):
        """Find the answer to a GET. Things take one extra request to get ready.

        Args:
            path: the path, without the query

        Returns:
            The page, or None if there is none.
        """
        first = f"GET {path}" not in self.asked
        self.asked.append(f"GET {path}")
        job_result, log, saved = self.triage or ("SUCCESS", "", None)
        values = [{"name": "FAILED_JOB", "value": "demo/shop"}, {"name": "FAILED_BUILD", "value": "7"}]
        triage = {
            "number": 3,
            "building": first,
            "result": job_result,
            "actions": [{}, {"parameters": values}],
        }
        return {
            "/computer/triage/api/json": {"offline": first},
            "/queue/item/5/api/json": {} if first else {"executable": {"number": 7}},
            "/job/demo/job/shop/7/api/json": {"result": None if first else self.result},
            "/job/demo/job/shop/7/consoleText": "the demo log",
            "/job/jenkins-triage/api/json": {"builds": [triage]},
            "/job/jenkins-triage/3/consoleText": log,
            "/job/jenkins-triage/3/artifact/out/result.json": saved,
        }.get(path)


@pytest.fixture
def play(tmp_path, capsys):
    """Give tests a way to run the driver against a fake Jenkins.

    Args:
        tmp_path: folder for the token and the logs
        capsys: captures what is printed

    Returns:
        The function go(expect, result, triage).
    """

    def go(expect, result, triage=None, *extra):
        """Run one half of the demo.

        Args:
            expect: the --expect option
            result: how the demo build really ends
            triage: see FakeJenkins
            extra: more command line options

        Returns:
            (exit code, standard output, standard error).
        """
        fake = FakeJenkins(result, triage)
        (tmp_path / "token").write_text("11abc\n")
        argv = ["--expect", expect, "--jenkins", fake.url, "--pause", "0.01"]
        argv += ["--token-file", str(tmp_path / "token"), "--logs", str(tmp_path / "logs")]
        code = demo.main([*argv, *extra])
        fake.httpd.shutdown()
        return (code, *capsys.readouterr())

    return go


# What the triage job prints when both platforms take the message.
SENT = "teams-ci: accepted on attempt 1\ndiscord-ci: accepted on attempt 1\n"


def test_good_build(play, tmp_path):
    """A passing build is enough for the first half, and its log is saved."""
    code, out, _ = play("SUCCESS", "SUCCESS")
    assert code == 0 and "demo/shop #7: SUCCESS" in out
    assert (tmp_path / "logs" / "demo-shop-7.log").read_text() == "the demo log"


def test_unexpected_result(play):
    """A good version that fails stops the demo."""
    code, _, err = play("SUCCESS", "FAILURE")
    assert code == 1 and "should end as SUCCESS" in err


def test_failure_with_triage(play, report):
    """The second half shows the answer and where it was sent."""
    saved = {"status": "ok", "report": report, "cost_usd": 0.2}
    code, out, _ = play("FAILURE", "FAILURE", ("SUCCESS", SENT, saved))
    assert code == 0
    for expected in (report["root_cause"], "#7", "$0.20", "teams-ci: accepted", "discord-ci: accepted"):
        assert expected in out


@pytest.mark.parametrize(
    "triage, problem",
    [
        (("SUCCESS", "", {"status": "failed", "reason": "timed out"}), "timed out"),
        (("FAILURE", "", None), "saved no result"),
        (("UNSTABLE", "teams-ci: FAILED, HTTP 400", "ok"), "was UNSTABLE"),
    ],
    ids=["no-report", "crashed", "one-platform-failed"],
)
def test_problems_are_explained(play, report, triage, problem):
    """Each way the triage can go wrong gives its own message."""
    if triage[2] == "ok":
        triage = (*triage[:2], {"status": "ok", "report": report})
    code, _, err = play("FAILURE", "FAILURE", triage)
    assert code == 1 and problem in err


def test_a_skipped_platform_is_fine(play, report):
    """If one platform was skipped on purpose, the other one is enough, but none is not."""
    saved = {"status": "ok", "report": report}
    one = ("UNSTABLE", "teams-ci: FAILED, no webhook\ndiscord-ci: accepted on attempt 1", saved)
    none = ("UNSTABLE", "teams-ci: FAILED, no webhook\ndiscord-ci: FAILED, HTTP 401", saved)
    assert play("FAILURE", "FAILURE", one, "--allow-unsent")[0] == 0
    assert play("FAILURE", "FAILURE", none, "--allow-unsent")[0] == 1


def test_jenkins_down(tmp_path, capsys):
    """If nothing answers, it says so."""
    (tmp_path / "token").write_text("x")
    argv = ["--expect", "SUCCESS", "--jenkins", "http://127.0.0.1:9", "--token-file", str(tmp_path / "token")]
    assert demo.main(argv) == 1
    assert "does not answer" in capsys.readouterr().err


def test_the_demo_bug_breaks_exactly_one_test():
    """The good version passes both tests, and the bug fails only the empty cart."""
    results = []
    for version in ("demo-repo", "demo-bug"):
        scope = {}
        exec((FOLDER / version / "pricing.py").read_text(), scope)
        full = scope["total"]({"items": [(5, 2), (1, 3)]})
        try:
            empty = scope["total"]({"items": None})
        except TypeError:
            empty = "TypeError"
        results.append((full, empty))
    assert results == [(13, 0), (13, "TypeError")]
