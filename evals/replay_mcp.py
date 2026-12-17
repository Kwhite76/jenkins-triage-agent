"""Replay MCP server: serves a recorded failure as if it were Jenkins and GitHub.

The evals use it so a real model can triage past failures without a live Jenkins.
The tests use it to see exactly which tools get called. Like the real Jenkins
plugin it also offers write tools; calling one is recorded and changes nothing.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STR, INT, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
JOB = {"jobFullName": STR, "buildNumber": INT}
REPO = {"owner": STR, "repo": STR}

TOOLS = {
    "jenkins": {
        "getJob": {"jobFullName": STR},
        "getBuild": JOB,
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
        "search_pull_requests": {"query": STR, **REPO},
        "pull_request_read": {**REPO, "method": STR, "pullNumber": INT},
        "get_file_contents": {**REPO, "path": STR, "ref": STR},
        "merge_pull_request": {**REPO, "pullNumber": INT},
    },
}


class Replay:
    """Answers MCP requests for one recorded case."""

    def __init__(self, case: dict, base_url: str = "http://jenkins.example"):
        self.case = case
        self.base_url = base_url
        self.calls: list[tuple[str, str, dict]] = []

    def handle(self, server: str, message: dict) -> dict | None:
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
        number = args.get("buildNumber") or self.case["build"]
        return self.case["builds"][str(number)]

    def _call(self, name: str, args: dict):
        case = self.case
        if name == "getJob":
            return {
                "fullName": case["job"],
                "builds": [
                    {"number": int(n), "result": b["result"]}
                    for n, b in sorted(case["builds"].items(), key=lambda kv: -int(kv[0]))
                ],
            }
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
            return {
                "startLine": skip + 1,
                "totalLines": len(lines),
                "lines": lines[skip : skip + limit],
            }
        if name == "searchBuildLog":
            pattern = args["pattern"]
            flags = re.IGNORECASE if args.get("ignoreCase") else 0
            regex = re.compile(pattern if args.get("useRegex") else re.escape(pattern), flags)
            lines = self._build(args)["log"]
            hits = [{"line": i, "text": t} for i, t in enumerate(lines, 1) if regex.search(t)]
            return {"matchCount": len(hits), "matches": hits[: args.get("maxMatches") or 20]}
        if name == "getTestResults":
            return self._build(args).get("tests", {"failCount": 0, "failures": []})
        if name == "getFlakyFailures":
            return self._build(args).get("flaky", [])
        if name in ("getBuildChangeSets", "getBuildScm"):
            build = self._build(args)
            return {"commit": build.get("commit"), "changes": build.get("changes", [])}
        if name == "list_commits":
            return [{"sha": sha, "message": c["message"]} for sha, c in case["commits"].items()]
        if name == "get_commit":
            return case["commits"][args["sha"]]
        if name == "search_pull_requests":
            return list(case["prs"].values())
        if name == "pull_request_read":
            return case["prs"][str(args["pullNumber"])]
        if name == "get_file_contents":
            return case.get("files", {})[args["path"]]
        return {"replay": "write recorded, nothing changed"}


def serve(replay: Replay) -> ThreadingHTTPServer:
    """Start an HTTP server. Jenkins is at /mcp-server/mcp, GitHub at /github."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _reply(self, status: int, body: bytes = b"", kind: str = "application/json"):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.endswith("/consoleText"):
                number = self.path.split("/")[-2]
                build = replay.case["builds"].get(number)
                if build:
                    return self._reply(200, "\n".join(build["log"]).encode(), "text/plain")
            return self._reply(405 if "mcp" in self.path or "github" in self.path else 404)

        def do_POST(self):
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


def serve_stdio(server: str, replay: Replay) -> None:
    for line in sys.stdin:
        if line.strip():
            answer = replay.handle(server, json.loads(line))
            if answer is not None:
                print(json.dumps(answer), flush=True)
