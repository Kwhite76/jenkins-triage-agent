"""Replay MCP server: serves a recorded failure as if it were Jenkins and GitHub.

The evals use it so a real model can triage past failures without a live Jenkins.
The tests use it to see exactly which tools get called. Like the real Jenkins
plugin it also offers write tools; calling one is recorded and changes nothing.
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Short names for the JSON Schema types used in TOOLS.
STR, INT, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
# Arguments that most Jenkins tools share.
JOB = {"jobFullName": STR, "buildNumber": INT}
# Arguments that most GitHub tools share.
REPO = {"owner": STR, "repo": STR}

# Every tool the replay offers, with its arguments. Some are write tools on purpose.
TOOLS = {
    "jenkins": {
        "getJob": {"jobFullName": STR, "tree": STR},
        "getBuild": {**JOB, "tree": STR},
        "getBuildLog": {**JOB, "skip": INT, "limit": INT},
        "searchBuildLog": {
            **JOB,
            "pattern": STR,
            "useRegex": BOOL,
            "ignoreCase": BOOL,
            "maxMatches": INT,
            "contextLines": INT,
        },
        "getTestResults": JOB,
        "getFlakyFailures": JOB,
        "getBuildChangeSets": JOB,
        "getBuildScm": JOB,
        "triggerBuild": {"jobFullName": STR},
        "rebuildBuild": JOB,
        "updateBuild": {**JOB, "description": STR},
    },
    "github": {
        "list_commits": {**REPO, "sha": STR, "path": STR, "perPage": INT},
        "get_commit": {**REPO, "sha": STR},
        "list_pull_requests": {**REPO, "state": STR, "sort": STR, "direction": STR, "perPage": INT},
        "search_pull_requests": {"query": STR, **REPO},
        "pull_request_read": {**REPO, "method": STR, "pullNumber": INT},
        "get_file_contents": {**REPO, "path": STR, "ref": STR, "sha": STR},
        "merge_pull_request": {**REPO, "pullNumber": INT},
    },
}


class Replay:
    """Answers MCP requests for one recorded case.

    Attributes:
        case: the recording
        base_url: address to use in build links
        calls: every tool call as (server, tool, arguments)
        last_auth: the last Authorization header, set by serve
    """

    def __init__(self, case: dict, base_url: str = "http://jenkins.example"):
        """Load one case.

        Args:
            case: the recording, as in evals/cases
            base_url: address to use in build links, replaced by serve
        """
        self.case = case
        self.base_url = base_url
        self.calls: list[tuple[str, str, dict]] = []
        self.last_auth: str | None = None

    def handle(self, server: str, message: dict) -> dict | None:
        """Answer one JSON-RPC message, as an MCP server would.

        Args:
            server: jenkins or github
            message: the request

        Returns:
            The answer, or None for a notification.
        """
        if "id" not in message:
            return None
        method, params = message.get("method"), message.get("params") or {}
        if method == "initialize":
            result = {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": server, "version": "replay"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": name,
                        "description": f"{name} (replay)",
                        "inputSchema": {"type": "object", "properties": props},
                    }
                    for name, props in TOOLS[server].items()
                ]
            }
        elif method == "tools/call":
            name, args = params["name"], params.get("arguments") or {}
            self.calls.append((server, name, args))
            try:
                text, failed = json.dumps(self._call(name, args)), False
            except (KeyError, ValueError, re.error) as exc:
                text, failed = f"not found: {exc}", True
            result = {"content": [{"type": "text", "text": text}], "isError": failed}
        elif method == "ping":
            result = {}
        else:
            return {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"code": -32601, "message": f"unknown method {method}"},
            }
        return {"jsonrpc": "2.0", "id": message["id"], "result": result}

    def _build(self, args: dict) -> dict:
        """Look up the build that a call asks for.

        Args:
            args: the tool's arguments

        Returns:
            The recorded build. Without a build number, the failed one.
        """
        number = args.get("buildNumber") or self.case["build"]
        return self.case["builds"][str(number)]

    def _call(self, name: str, args: dict):
        """Run one tool against the recording.

        Args:
            name: tool name
            args: the tool's arguments

        Returns:
            Any JSON value. A write tool changes nothing.
        """
        case = self.case
        if name == "getJob":
            # Like the real plugin: a list of builds only if "tree" asks for one.
            builds = [
                {"number": int(n), "result": b["result"]}
                for n, b in sorted(case["builds"].items(), key=lambda kv: -int(kv[0]))
            ]
            job = {"fullName": case["job"], "lastBuild": builds[0], "lastCompletedBuild": builds[0]}
            return {"fullName": case["job"], "builds": builds} if "builds" in args.get("tree", "") else job
        if name == "getBuild":
            build = self._build(args)
            number = args.get("buildNumber") or case["build"]
            path = "/job/".join(case["job"].split("/"))
            return {
                "number": number,
                "result": build["result"],
                "url": f"{self.base_url}/job/{path}/{number}/",
            }
        if name == "getBuildLog":
            lines = self._build(args)["log"]
            skip, limit = args.get("skip") or 0, args.get("limit") or 100
            part = lines[skip : skip + limit]
            more = skip + limit < len(lines)
            return {"lines": part, "hasMoreContent": more, "startLine": skip + 1, "totalLines": -1}
        if name == "searchBuildLog":
            pattern = args["pattern"]
            flags = re.IGNORECASE if args.get("ignoreCase") else 0
            regex = re.compile(pattern if args.get("useRegex") else re.escape(pattern), flags)
            lines = self._build(args)["log"]
            around = args.get("contextLines") or 0
            hits = [
                {
                    "matchedLineNumber": i,
                    "matchedLine": t,
                    "contextLines": lines[max(0, i - 1 - around) : i + around],
                }
                for i, t in enumerate(lines, 1)
                if regex.search(t)
            ]
            limit = args.get("maxMatches") or 20
            return {
                "matchCount": len(hits),
                "totalLines": len(lines),
                "matches": hits[:limit],
                "timedOut": False,
            }
        if name == "getTestResults":
            return self._build(args).get("tests", {"totalCount": 0, "failCount": 0, "failedTests": []})
        if name == "getFlakyFailures":
            return self._build(args).get("flaky", {"flakyTestCount": 0, "flakyTests": []})
        if name in ("getBuildChangeSets", "getBuildScm"):
            build = self._build(args)
            return {"commit": build.get("commit"), "changes": build.get("changes", [])}
        if name == "list_commits":
            return [{"sha": sha, "message": c["message"]} for sha, c in case["commits"].items()]
        if name == "get_commit":
            return case["commits"][args["sha"]]
        if name == "list_pull_requests":
            # Like the real server: no diff here, so the agent has to open a PR to see one.
            short = ("number", "title", "body", "state")
            address = f"https://github.com/{case['repo']}/pull"
            return [
                {key: pr[key] for key in short if key in pr} | {"html_url": f"{address}/{pr['number']}"}
                for pr in case["prs"].values()
            ]
        if name == "search_pull_requests":
            return list(case["prs"].values())
        if name == "pull_request_read":
            return case["prs"][str(args["pullNumber"])]
        if name == "get_file_contents":
            return case.get("files", {})[args["path"]]
        return {"replay": "write recorded, nothing changed"}


def serve(replay: Replay) -> ThreadingHTTPServer:
    """Start an HTTP server. Jenkins is at /mcp-server/mcp, GitHub at /github.

    Args:
        replay: the case to serve

    Returns:
        The running server. Call shutdown() when done.
    """

    class Handler(BaseHTTPRequestHandler):
        """Handles the HTTP requests of one replay server."""

        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            """Keep the server quiet.

            Args:
                args: what the base class passes, unused
            """
            pass

        def _reply(self, status: int, body: bytes = b"", kind: str = "application/json"):
            """Send one complete answer.

            Args:
                status: HTTP status code
                body: the content
                kind: its content type
            """
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            """Serve a recorded console log. Refuse other GETs, as a plain MCP server does.

            Returns:
                Nothing useful. The answer is written to the connection.
            """
            if self.path.endswith("/consoleText"):
                number = self.path.split("/")[-2]
                build = replay.case["builds"].get(number)
                if build:
                    return self._reply(200, "\n".join(build["log"]).encode(), "text/plain")
            return self._reply(405 if "mcp" in self.path or "github" in self.path else 404)

        def do_POST(self):
            """Pass one MCP message to the replay and send back its answer.

            Returns:
                Nothing useful. The answer is written to the connection.
            """
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            server = "github" if self.path.startswith("/github") else "jenkins"
            replay.last_auth = self.headers.get("Authorization")
            answer = replay.handle(server, json.loads(body))
            if answer is None:
                return self._reply(202)
            return self._reply(200, json.dumps(answer).encode())

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    replay.base_url = f"http://127.0.0.1:{httpd.server_port}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
