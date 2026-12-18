"""A small GitHub that keeps one repo in memory, for the auto-fix tests."""

from __future__ import annotations

import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeGitHub:
    """Answers the REST calls that triage/github.py makes.

    Attributes:
        files: content by path, for each commit
        modes: Git file mode by path, where it is not 100644
        messages: commit message, for each commit
        trees: content by path, for each new tree
        branches: newest commit of each branch
        pulls: every pull request
        comments: text of every comment
        merges: what each merge request asked for
        not_ready: how many merge requests to refuse first, as GitHub does at times
        calls: every request, as (method, path, token)
        httpd: the server
        url: its address
    """

    # The newest commit of main at the start.
    HEAD = "b" * 40

    def __init__(self, files: dict[str, str], message: str = "Simplify total"):
        """Start the server on a free port.

        Args:
            files: content by path on main
            message: message of main's newest commit
        """
        self.files = {self.HEAD: dict(files)}
        self.modes: dict[str, str] = {}
        self.messages = {self.HEAD: message}
        self.trees: dict[str, dict] = {}
        self.branches = {"main": self.HEAD}
        self.pulls: list[dict] = []
        self.comments: list[str] = []
        self.merges: list[dict] = []
        self.not_ready = 0
        self.calls: list[tuple[str, str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            """Handles the requests of the client."""

            def log_message(self, *args):
                """Keep the server quiet.

                Args:
                    args: what the base class passes, unused
                """

            def answer(self):
                """Pass the request on and send back the result."""
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                token = self.headers["Authorization"].removeprefix("Bearer ")
                path = self.path.removeprefix("/repos/acme/shop")
                outer.calls.append((self.command, path, token))
                try:
                    status, value = outer.reply(self.command, path, json.loads(body or "{}"))
                except KeyError:
                    status, value = 404, {"message": "Not Found"}
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = answer

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def writes(self) -> list[tuple[str, str, str]]:
        """List the requests that could change something.

        Returns:
            The matching entries of calls.
        """
        return [call for call in self.calls if call[0] != "GET"]

    def reply(self, method: str, path: str, body: dict) -> tuple[int, object]:
        """Answer one request.

        Args:
            method: HTTP method
            path: path below the repo
            body: the JSON that was sent

        Returns:
            (status, JSON value).
        """
        path, _, query = path.partition("?")
        if method == "GET":
            return 200, self.read(path, query)
        if path == "/git/trees":
            sha = f"tree{len(self.trees)}"
            changed = {item["path"]: item["content"] for item in body["tree"]}
            self.trees[sha] = {**self.files[body["base_tree"].removeprefix("tree-")], **changed}
            return 201, {"sha": sha}
        if path == "/git/commits":
            sha = f"{len(self.messages):040x}"
            self.files[sha], self.messages[sha] = self.trees[body["tree"]], body["message"]
            return 201, {"sha": sha}
        if path == "/git/refs":
            branch = body["ref"].removeprefix("refs/heads/")
            if branch in self.branches:
                return 422, {"message": "Reference already exists"}
            self.branches[branch] = body["sha"]
            return 201, {}
        if path == "/pulls":
            number = len(self.pulls) + 8
            self.pulls.append({**body, "number": number})
            return 201, {"number": number, "html_url": f"https://github.com/acme/shop/pull/{number}"}
        if path.endswith("/comments"):
            self.comments.append(body["body"])
            return 201, {}
        if path.endswith("/merge"):
            return self.merge(body)
        return 404, {}

    def read(self, path: str, query: str):
        """Answer a GET.

        Args:
            path: path below the repo, without the query
            query: the query

        Returns:
            The JSON value.
        """
        if path == "":
            return {"default_branch": "main"}
        if path.startswith("/git/ref/heads/"):
            return {"object": {"sha": self.branches[path.removeprefix("/git/ref/heads/")]}}
        if path.startswith("/git/commits/"):
            sha = path.rsplit("/", 1)[1]
            return {"message": self.messages[sha], "tree": {"sha": f"tree-{sha}"}}
        if path.startswith("/git/trees/"):
            names = self.files[path.rsplit("tree-", 1)[1]]
            return {"tree": [{"path": n, "mode": self.modes.get(n, "100644")} for n in names]}
        if path == "/pulls":
            branch = re.search(r"head=acme%3A([^&]+)", query).group(1).replace("%2F", "/")
            return [pull for pull in self.pulls if pull["head"] == branch]
        content = self.files[query.removeprefix("ref=")][path.removeprefix("/contents/")]
        data = content if isinstance(content, bytes) else content.encode()
        return {"type": "file", "encoding": "base64", "content": base64.encodebytes(data).decode()}

    def merge(self, body: dict) -> tuple[int, dict]:
        """Merge the newest pull request, if the caller knows its last commit.

        Args:
            body: the JSON that was sent

        Returns:
            (status, JSON value).
        """
        self.merges.append(body)
        if self.not_ready:
            self.not_ready -= 1
            return 405, {"message": "Pull Request is not mergeable"}
        last = self.branches[self.pulls[-1]["head"]]
        if body["sha"] != last:
            return 409, {"message": "Head branch was modified"}
        sha = "c" * 40
        self.files[sha] = self.files[last]
        self.messages[sha] = f"{body['commit_title']}\n\n{body['commit_message']}"
        self.branches["main"] = sha
        return 200, {"sha": sha, "merged": True}

    def close(self):
        """Stop the server."""
        self.httpd.shutdown()
