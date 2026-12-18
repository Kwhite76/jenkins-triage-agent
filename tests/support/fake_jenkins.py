"""A Jenkins that knows one build, for the tests of the test result check."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def checkout(sha):
    """Make the entry that Jenkins adds to a build for each Git checkout.

    Args:
        sha: the commit

    Returns:
        The entry.
    """
    return {"_class": "hudson.plugins.git.util.BuildData", "lastBuiltRevision": {"SHA1": sha}}


class FakeJenkins:
    """Answers every request with the same page.

    Attributes:
        asked: path and login of each request
        httpd: the server
        url: its address
    """

    def __init__(self, page, status=200, location=""):
        """Start the server on a free port.

        Args:
            page: what to answer, as JSON or as text
            status: HTTP status code
            location: where a redirect leads
        """
        self.asked: list[tuple[str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            """Handles the requests of the client."""

            def log_message(self, *args):
                """Keep the server quiet.

                Args:
                    args: what the base class passes, unused
                """

            def do_GET(self):
                """Answer with the page."""
                outer.asked.append((self.path, self.headers["Authorization"]))
                data = (page if isinstance(page, str) else json.dumps(page)).encode()
                self.send_response(status)
                self.send_header("Location", location)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        """Stop the server."""
        self.httpd.shutdown()
