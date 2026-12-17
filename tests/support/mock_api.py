"""A scripted stand-in for the Claude API.

It lets the tests drive the real Claude Code CLI, for free and with the same
result every time. A test supplies brain(request) -> list of content blocks,
so it can script a model that misbehaves.
"""

from __future__ import annotations

import itertools
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Makes every ID in a test run different.
_ids = itertools.count(1)


def text(value: str) -> dict:
    """Make a text block.

    Args:
        value: what the model says

    Returns:
        The content block.
    """
    return {"type": "text", "text": value}


def tool(name: str, **args) -> dict:
    """Make a tool call block with a new ID.

    Args:
        name: tool name
        args: the tool's arguments

    Returns:
        The content block.
    """
    return {"type": "tool_use", "id": f"toolu_{next(_ids):06d}", "name": name, "input": args}


def tool_results(request: dict) -> list[dict]:
    """Collect every tool result in the conversation so far, oldest first.

    Args:
        request: the API request from Claude Code

    Returns:
        The tool_result blocks.
    """
    found = []
    for message in request["messages"]:
        if isinstance(message["content"], list):
            found += [b for b in message["content"] if b.get("type") == "tool_result"]
    return found


def system_text(request: dict) -> str:
    """Join the system prompt into one string.

    Args:
        request: the API request from Claude Code

    Returns:
        The system prompt.
    """
    system = request.get("system") or ""
    return system if isinstance(system, str) else "\n".join(b.get("text", "") for b in system)


class MockApi:
    """A local server that answers like the Claude API.

    Attributes:
        brain: function from a request to content blocks
        requests: every request it received
        httpd: the server
        url: its address
    """

    def __init__(self, brain):
        """Start the server on a free port.

        Args:
            brain: function from a request to content blocks
        """
        self.brain = brain
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            """Handles the HTTP requests from Claude Code."""

            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                """Keep the server quiet.

                Args:
                    args: what the base class passes, unused
                """
                pass

            def do_HEAD(self):
                """Answer connection checks."""
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_HEAD

            def do_POST(self):
                """Ask the brain for an answer and send it, streamed if that was requested.

                Returns:
                    Nothing useful. The answer is written to the connection.
                """
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                path = self.path.split("?")[0]
                if path.endswith("/count_tokens"):
                    return self._json({"input_tokens": 10})
                if not path.endswith("/messages"):
                    return self._json({})
                request = json.loads(body)
                outer.requests.append(request)
                blocks = outer.brain(request)
                reason = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
                message = {
                    "id": f"msg_{next(_ids):06d}",
                    "type": "message",
                    "role": "assistant",
                    "model": request["model"],
                    "content": blocks,
                    "stop_reason": reason,
                    "stop_sequence": None,
                    "usage": {"input_tokens": 100, "output_tokens": 20},
                }
                if not request.get("stream"):
                    return self._json(message)
                self._stream(message)

            def _json(self, value):
                """Send one JSON answer.

                Args:
                    value: any JSON value
                """
                data = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _stream(self, message):
                """Send a message as the series of events the real API uses.

                Args:
                    message: the complete message
                """
                events = [
                    {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}}
                ]
                for index, block in enumerate(message["content"]):
                    if block["type"] == "text":
                        start = {"type": "text", "text": ""}
                        delta = {"type": "text_delta", "text": block["text"]}
                    else:
                        start = {**block, "input": {}}
                        delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
                    events += [
                        {"type": "content_block_start", "index": index, "content_block": start},
                        {"type": "content_block_delta", "index": index, "delta": delta},
                        {"type": "content_block_stop", "index": index},
                    ]
                events += [
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None},
                        "usage": {"output_tokens": 20},
                    },
                    {"type": "message_stop"},
                ]
                data = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        """Stop the server."""
        self.httpd.shutdown()
