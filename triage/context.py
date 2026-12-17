"""Which build failed, and where its links may point."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parent.parent

# Jenkins forbids most of these in job names already. Being strict here keeps
# quotes, newlines and shell characters out of the prompt.
JOB = re.compile(r"[\w .%+=@~-]+(/[\w .%+=@~-]+)*", re.ASCII)
REPO = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)
COMMIT = re.compile(r"[0-9a-fA-F]{7,64}")


class BadInput(ValueError):
    """A trigger parameter is missing or malformed."""


@dataclass(frozen=True)
class Context:
    job: str
    build: int
    build_url: str
    repo: str = ""
    commit: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def make_context(jenkins_url: str, job: str, build, repo: str = "", commit: str = "") -> Context:
    """Validate the trigger parameters. Repo and commit may be empty."""
    if not urlsplit(jenkins_url or "").hostname:
        raise BadInput("JENKINS_URL is not set")
    if not JOB.fullmatch(job or "") or ".." in job.split("/"):
        raise BadInput("invalid job name")
    if not str(build).isascii() or not str(build).isdigit() or int(build) < 1:
        raise BadInput("invalid build number")
    if repo and not REPO.fullmatch(repo):
        raise BadInput("invalid repo, expected owner/name")
    if commit and not COMMIT.fullmatch(commit):
        raise BadInput("invalid commit")
    # Built here, never taken from the agent or the failing job.
    path = "/job/".join(quote(part, safe="") for part in job.split("/"))
    url = f"{jenkins_url.rstrip('/')}/job/{path}/{int(build)}/"
    return Context(job, int(build), url, repo, commit)


def load_config(path: Path | None = None) -> dict:
    return json.loads((path or ROOT / "config" / "triage.json").read_text("utf-8"))


def link_prefixes(config: dict, ctx: Context) -> tuple[str, ...]:
    """Where a reported link may point: this Jenkins, and this repo's GitHub owner."""
    jenkins = urlsplit(ctx.build_url)
    prefixes = [f"{jenkins.scheme}://{jenkins.netloc}/"]
    if ctx.repo:
        prefixes.append(f"{config['links']['github_url'].rstrip('/')}/{ctx.repo.split('/')[0]}/")
    return tuple(p.lower() for p in prefixes)


def triage_enabled() -> bool:
    """The kill switch: set TRIAGE_ENABLED=false in Jenkins to stop all triage."""
    return os.environ.get("TRIAGE_ENABLED", "true").strip().lower() not in {"false", "0", "no", "off"}
