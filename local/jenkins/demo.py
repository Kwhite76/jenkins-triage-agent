"""Drive the demo: build the demo job, wait for the triage and show what happened.

jenkins.ps1 runs this in a container that shares the throwaway Jenkins' network:

    python -m local.jenkins.demo --expect SUCCESS      # the good version
    python -m local.jenkins.demo --expect FAILURE      # the bug, then the triage

Full logs go to out/jenkins-local, so they can be read after the run.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

# Where Jenkins answers.
JENKINS = "http://127.0.0.1:8090"
# The job that fails on purpose.
DEMO_JOB = "demo/shop"
# The job that runs the agent.
TRIAGE_JOB = "jenkins-triage"


class DemoFailed(Exception):
    """The demo did not go as planned. The message says what to look at."""


class Jenkins:
    """A small client for the throwaway Jenkins.

    Attributes:
        url: its address
        login: the Authorization header
    """

    def __init__(self, url: str, token: str):
        """Set up the client. Nothing is sent yet.

        Args:
            url: address of Jenkins
            token: API token of the admin user
        """
        self.url = url.rstrip("/")
        self.login = "Basic " + base64.b64encode(f"admin:{token}".encode()).decode()

    def call(self, path: str, method: str = "GET") -> tuple[bytes, dict]:
        """Send one request.

        Args:
            path: path on Jenkins, starting with a slash
            method: GET or POST

        Returns:
            (body, headers).

        Raises:
            DemoFailed: if Jenkins refuses or does not answer
        """
        data = b"" if method == "POST" else None
        request = urllib.request.Request(self.url + path, data, {"Authorization": self.login}, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                return answer.read(), dict(answer.headers)
        except urllib.error.HTTPError as exc:
            raise DemoFailed(f"Jenkins answered {exc.code} for {path}") from None
        except OSError as exc:
            raise DemoFailed(f"Jenkins does not answer ({type(exc).__name__})") from None

    def json(self, path: str) -> dict:
        """Read one page of the Jenkins API.

        Args:
            path: path on Jenkins, starting with a slash

        Returns:
            The answer.
        """
        return json.loads(self.call(path)[0])


def job_path(job: str) -> str:
    """Turn a job name into its path.

    Args:
        job: full job name, such as demo/shop

    Returns:
        The path, such as /job/demo/job/shop.
    """
    return "".join(f"/job/{part}" for part in job.split("/"))


def wait_for(what: str, check: Callable, minutes: float, pause: float = 3):
    """Ask again and again until there is an answer.

    Args:
        what: what is awaited, for the messages
        check: returns the answer, or something empty to keep waiting
        minutes: how long to try
        pause: seconds between tries

    Returns:
        The first answer that is not empty.

    Raises:
        DemoFailed: if the time runs out
    """
    print(f"Waiting for {what}", end="", flush=True)
    deadline = time.monotonic() + minutes * 60
    while time.monotonic() < deadline:
        found = check()
        if found:
            print()
            return found
        print(".", end="", flush=True)
        time.sleep(pause)
    print()
    raise DemoFailed(f"gave up waiting for {what} after {minutes:g} minutes")


def save_log(jenkins: Jenkins, job: str, number: int, folder: Path) -> str:
    """Save a build's console log.

    Args:
        jenkins: the client
        job: full job name
        number: build number
        folder: where to save it

    Returns:
        The log.
    """
    log = jenkins.call(f"{job_path(job)}/{number}/consoleText")[0].decode("utf-8", "replace")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{job.replace('/', '-')}-{number}.log").write_text(log, "utf-8")
    return log


def run_demo_job(jenkins: Jenkins, folder: Path, pause: float = 3) -> tuple[int, str]:
    """Build the demo job and wait for its result.

    Args:
        jenkins: the client
        folder: where to save the log
        pause: seconds between checks

    Returns:
        (build number, result).
    """
    _, headers = jenkins.call(f"{job_path(DEMO_JOB)}/build", "POST")
    place = {k.lower(): v for k, v in headers.items()}["location"]
    item = "/" + place.split("://", 1)[-1].split("/", 1)[1].rstrip("/")

    def number():
        """Look up the build number, which exists once the build leaves the queue.

        Returns:
            The number, or None while it is queued.
        """
        return (jenkins.json(f"{item}/api/json").get("executable") or {}).get("number")

    build = wait_for("the demo build to start", number, 5, pause)
    page = f"{job_path(DEMO_JOB)}/{build}/api/json?tree=building,result"
    result = wait_for("the demo build to finish", lambda: jenkins.json(page)["result"], 10, pause)
    save_log(jenkins, DEMO_JOB, build, folder)
    print(f"{DEMO_JOB} #{build}: {result}")
    return build, result


def find_triage(jenkins: Jenkins, failed_build: int) -> dict | None:
    """Look for the triage that a failed demo build started.

    Args:
        jenkins: the client
        failed_build: number of the failed demo build

    Returns:
        Its number and result, or None if it has not finished.
    """
    tree = "builds[number,building,result,actions[parameters[name,value]]]{0,10}"
    for build in jenkins.json(f"{job_path(TRIAGE_JOB)}/api/json?tree={quote(tree)}").get("builds", []):
        values = {
            p["name"]: p.get("value") for a in build["actions"] for p in (a or {}).get("parameters", [])
        }
        if (values.get("FAILED_JOB"), values.get("FAILED_BUILD")) == (DEMO_JOB, str(failed_build)):
            return None if build["building"] else build
    return None


def show_triage(
    jenkins: Jenkins, failed_build: int, folder: Path, pause: float = 3, allow_unsent: bool = False
) -> None:
    """Wait for the triage, then print its answer and where it was sent.

    Args:
        jenkins: the client
        failed_build: number of the failed demo build
        folder: where to save the log and the result
        pause: seconds between checks
        allow_unsent: True if a platform was skipped on purpose, so one message is enough

    Raises:
        DemoFailed: if the triage gave no report, or not every platform took the message
    """
    build = wait_for("the triage", lambda: find_triage(jenkins, failed_build), 20, pause)
    log = save_log(jenkins, TRIAGE_JOB, build["number"], folder)
    try:
        body = jenkins.call(f"{job_path(TRIAGE_JOB)}/{build['number']}/artifact/out/result.json")[0]
    except DemoFailed:
        raise DemoFailed(f"triage #{build['number']} saved no result. Its log is in {folder}") from None
    (folder / "result.json").write_bytes(body)
    result = json.loads(body)
    print(f"{TRIAGE_JOB} #{build['number']}: {build['result']}, triage {result['status']}")
    if result["status"] != "ok":
        raise DemoFailed(result.get("reason", "the triage gave no reason"))
    report = result["report"]
    print(f"\nCategory     {report['category']} ({report['confidence']} confidence)")
    print(f"Root cause   {report['root_cause']}")
    print(f"PRs          {', '.join('#' + str(p['number']) for p in report['suspect_prs']) or 'none'}")
    print(f"Next step    {report['suggested_next_step']}")
    print(f"Cost         ${result.get('cost_usd') or 0:.2f} (Claude Code's estimate)\n")
    sent = [line for line in log.splitlines() if ": accepted on attempt" in line or ": FAILED, " in line]
    print("\n".join(sent) or "No message was sent")
    if allow_unsent and any(": accepted on attempt" in line for line in sent):
        return
    if build["result"] != "SUCCESS":
        raise DemoFailed(f"the answer is good, but the job was {build['result']}. Its log is in {folder}")


def main(argv: list[str] | None = None) -> int:
    """Run one half of the demo.

    Args:
        argv: arguments, or None to use the real command line

    Returns:
        Exit code 0 if everything went as expected, otherwise 1.

    Raises:
        DemoFailed: never outside this function, which prints it instead
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--expect", choices=["SUCCESS", "FAILURE"], required=True)
    parser.add_argument("--jenkins", default=JENKINS)
    parser.add_argument("--token-file", type=Path, default=Path("/run/secrets/ADMIN_API_TOKEN"))
    parser.add_argument("--logs", type=Path, default=Path("out/jenkins-local"))
    parser.add_argument(
        "--allow-unsent", action="store_true", help="one platform taking the message is enough"
    )
    parser.add_argument("--pause", type=float, default=3, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    jenkins = Jenkins(args.jenkins, args.token_file.read_text("utf-8").strip())
    try:
        online = "/computer/triage/api/json?tree=offline"
        wait_for("the triage node", lambda: not jenkins.json(online)["offline"], 3, args.pause)
        number, result = run_demo_job(jenkins, args.logs, args.pause)
        if result != args.expect:
            raise DemoFailed(f"the demo build should end as {args.expect}. Its log is in {args.logs}")
        if args.expect == "FAILURE":
            show_triage(jenkins, number, args.logs, args.pause, args.allow_unsent)
    except DemoFailed as exc:
        print(f"PROBLEM: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
