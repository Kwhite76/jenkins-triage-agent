"""The few GitHub calls that auto-fix needs. No agent ever uses this.

Reading and writing use different tokens, so the steps that run an agent hold
no token that can write.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from urllib.parse import quote

from .notify.base import NoRedirect


class GitHubError(Exception):
    """GitHub refused a request. The message is safe to show.

    Attributes:
        status: HTTP status code, or 0 if there was no answer
    """

    def __init__(self, status: int, text: str):
        """Keep the status for callers that want to try again.

        Args:
            status: HTTP status code, or 0
            text: what to show
        """
        super().__init__(text)
        self.status = status


def api_address() -> str:
    """Find the API address, also for GitHub Enterprise Server.

    Returns:
        The address without a slash at the end.
    """
    if os.environ.get("GITHUB_API_URL"):
        return os.environ["GITHUB_API_URL"].rstrip("/")
    host = os.environ.get("GITHUB_HOST", "").split("://")[-1].strip("/")
    return f"https://{host}/api/v3" if host and host != "github.com" else "https://api.github.com"


class GitHub:
    """A small GitHub client for one repo.

    Attributes:
        repo: owner/name
        token: the token to use
        address: the API address
    """

    def __init__(self, repo: str, token: str):
        """Set up the client. Nothing is sent yet.

        Args:
            repo: owner/name
            token: a token for this repo

        Raises:
            GitHubError: if the token is empty
        """
        if not token:
            raise GitHubError(0, "the GitHub token is not set")
        self.repo, self.token, self.address = repo, token, api_address()

    def call(self, method: str, path: str, body: dict | None = None):
        """Send one request.

        Args:
            method: such as GET or POST
            path: path below the repo, such as /pulls
            body: what to send, as JSON

        Returns:
            The answer, or None if it is empty.

        Raises:
            GitHubError: if GitHub refuses or does not answer
        """
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "jenkins-triage-agent",
        }
        data = json.dumps(body).encode() if body is not None else None
        url = f"{self.address}/repos/{self.repo}{path}"
        request = urllib.request.Request(url, data, headers, method=method)
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as answer:
                text = answer.read()
        except urllib.error.HTTPError as exc:
            raise GitHubError(
                exc.code, f"GitHub answered {exc.code} to {method} {path.split('?')[0]}"
            ) from None
        except OSError as exc:
            raise GitHubError(0, f"GitHub does not answer ({type(exc).__name__})") from None
        return json.loads(text) if text else None

    def default_branch(self) -> str:
        """Find the branch that fixes go to.

        Returns:
            Its name, such as main.
        """
        return self.call("GET", "")["default_branch"]

    def head(self, branch: str) -> str:
        """Find the newest commit of a branch.

        Args:
            branch: branch name

        Returns:
            The full hash.
        """
        return self.call("GET", f"/git/ref/heads/{quote(branch)}")["object"]["sha"]

    def commit(self, sha: str) -> dict:
        """Read a commit.

        Args:
            sha: its hash

        Returns:
            The Git data: message, tree and parents.
        """
        return self.call("GET", f"/git/commits/{sha}")

    def read_file(self, path: str, sha: str) -> str:
        """Read a text file.

        Args:
            path: path inside the repo
            sha: the commit to read from

        Returns:
            The content.

        Raises:
            GitHubError: if it does not exist or is not an ordinary text file
        """
        found = self.call("GET", f"/contents/{quote(path)}?ref={sha}")
        if not isinstance(found, dict) or found.get("type") != "file" or found.get("encoding") != "base64":
            raise GitHubError(0, f"{path} is not an ordinary file")
        try:
            return base64.b64decode(found["content"]).decode("utf-8")
        except UnicodeDecodeError:
            raise GitHubError(0, f"{path} is not a text file") from None

    def has_pull(self, branch: str) -> bool:
        """Check if a branch ever had a pull request, open or closed.

        Args:
            branch: branch name

        Returns:
            True if there is one.
        """
        owner = self.repo.split("/")[0]
        return bool(self.call("GET", f"/pulls?state=all&head={quote(f'{owner}:{branch}', safe='')}"))

    def push(self, branch: str, parent: str, files: dict[str, str], message: str) -> str:
        """Create a branch with one new commit.

        Args:
            branch: name of the new branch
            parent: commit to build on
            files: new content by path. Every file must exist already
            message: commit message

        Returns:
            The hash of the new commit.

        Raises:
            GitHubError: if GitHub refuses, or a file is a link or a submodule
        """
        base = self.commit(parent)["tree"]["sha"]
        listing = self.call("GET", f"/git/trees/{base}?recursive=1")["tree"]
        modes = {item["path"]: item["mode"] for item in listing}
        tree = []
        for path, content in files.items():
            if modes.get(path) not in ("100644", "100755"):
                raise GitHubError(0, f"{path} is not an ordinary file")
            tree.append({"path": path, "mode": modes[path], "type": "blob", "content": content})
        new_tree = self.call("POST", "/git/trees", {"base_tree": base, "tree": tree})["sha"]
        body = {"message": message, "tree": new_tree, "parents": [parent]}
        sha = self.call("POST", "/git/commits", body)["sha"]
        self.call("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})
        return sha

    def open_pull(self, branch: str, base: str, title: str, body: str) -> dict:
        """Open a pull request.

        Args:
            branch: branch with the fix
            base: branch to merge into
            title: its title
            body: its description

        Returns:
            Its number and url.
        """
        fields = {"title": title, "head": branch, "base": base, "body": body}
        pull = self.call("POST", "/pulls", fields)
        return {"number": pull["number"], "url": pull["html_url"]}

    def comment(self, number: int, body: str) -> None:
        """Add a comment to a pull request.

        Args:
            number: its number
            body: the text
        """
        self.call("POST", f"/issues/{number}/comments", {"body": body})

    def merge(self, number: int, sha: str, title: str, message: str) -> str:
        """Squash and merge a pull request, only if it still ends at the tested and reviewed commit.

        Args:
            number: its number
            sha: the commit that was tested and reviewed
            title: first line of the merge commit
            message: rest of the merge commit

        Returns:
            The hash of the merge commit.
        """
        body = {"sha": sha, "merge_method": "squash", "commit_title": title, "commit_message": message}
        return self.call("PUT", f"/pulls/{number}/merge", body)["sha"]
