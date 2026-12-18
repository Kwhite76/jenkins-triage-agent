"""Which build failed, and where its links may point."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

# The repo.
ROOT = Path(__file__).resolve().parent.parent

# The settings. The tests use their own, so that yours can't break them.
SETTINGS = ROOT / "config" / "triage.json"

# Jenkins forbids most of these in job names already. Being strict here keeps
# quotes, newlines and shell characters out of the prompt.
JOB = re.compile(r"[\w .%+=@~-]+(/[\w .%+=@~-]+)*", re.ASCII)
# owner/name
REPO = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)
# A short or full Git hash.
COMMIT = re.compile(r"[0-9a-fA-F]{7,64}")


class BadInput(ValueError):
    """A trigger parameter is missing or malformed."""


@dataclass(frozen=True)
class Context:
    """The failed build, after its parameters were checked.

    Attributes:
        job: full job name, such as shop/api/main
        build: build number
        build_url: link to the build, made from JENKINS_URL
        repo: owner/name on GitHub, or empty
        commit: commit that was built, or empty
    """

    job: str
    build: int
    build_url: str
    repo: str = ""
    commit: str = ""

    def as_dict(self) -> dict:
        """Convert to a plain dict for result.json.

        Returns:
            One entry for each attribute.
        """
        return asdict(self)


def make_context(jenkins_url: str, job: str, build, repo: str = "", commit: str = "") -> Context:
    """Check the trigger parameters and build the link to the failed build.

    Args:
        jenkins_url: address of this Jenkins
        job: full job name
        build: build number, as text or a number
        repo: owner/name, or empty if unknown
        commit: commit hash, or empty if unknown

    Returns:
        The checked context.

    Raises:
        BadInput: if a value is missing or malformed
    """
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
    """Read the settings file.

    Args:
        path: another file to use instead of config/triage.json

    Returns:
        The settings as a dict.
    """
    return json.loads((path or SETTINGS).read_text("utf-8"))


def link_prefixes(config: dict, ctx: Context) -> tuple[str, ...]:
    """List where a reported link may point: this Jenkins, and this repo's GitHub owner.

    Args:
        config: the settings from load_config
        ctx: the failed build

    Returns:
        Lower-case address prefixes, each ending in a slash.
    """
    jenkins = urlsplit(ctx.build_url)
    prefixes = [f"{jenkins.scheme}://{jenkins.netloc}/"]
    if ctx.repo:
        prefixes.append(f"{config['links']['github_url'].rstrip('/')}/{ctx.repo.split('/')[0]}/")
    return tuple(p.lower() for p in prefixes)


def triage_enabled() -> bool:
    """Read the kill switch. Set TRIAGE_ENABLED=false in Jenkins to stop all triage.

    Returns:
        False if triage is switched off.
    """
    return os.environ.get("TRIAGE_ENABLED", "true").strip().lower() not in {"false", "0", "no", "off"}
