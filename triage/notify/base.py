"""What every adapter shares: choosing a size that fits, sending and retrying."""

from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from typing import NamedTuple
from urllib.parse import urlsplit

from .message import Section

ATTEMPTS = 4
LONGEST_WAIT = 60.0


class Response(NamedTuple):
    status: int
    headers: dict
    body: str


class SendFailed(Exception):
    """The message is safe to log. It never contains the webhook URL."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def post(url: str, data: bytes) -> Response:
    """One HTTP POST. Raises OSError if there was no answer."""
    headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": "jenkins-triage-agent"}
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as answer:
            return Response(answer.status, dict(answer.headers), answer.read(4096).decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        return Response(exc.code, dict(exc.headers), exc.read(4096).decode("utf-8", "replace"))


class BaseAdapter:
    """Subclass this, name the class Adapter, and implement render, fits and accepted."""

    def render(self, sections: list[Section]) -> dict:
        """Build the platform's payload, with its own escaping."""
        raise NotImplementedError

    def fits(self, payload: dict) -> bool:
        """Is the payload within the platform's size limits?"""
        raise NotImplementedError

    def accepted(self, response: Response) -> bool:
        """Did the platform take the message?"""
        raise NotImplementedError

    def address(self, webhook: str) -> str:
        return webhook

    def retry_after(self, response: Response) -> float | None:
        """Seconds the platform asked us to wait, if it said."""
        for name, value in response.headers.items():
            if name.lower() == "retry-after":
                try:
                    return float(value)
                except ValueError:
                    return None
        return None

    def build(self, versions: Iterable[list[Section]]) -> dict:
        """The first version that fits."""
        for sections in versions:
            payload = self.render(sections)
            if self.fits(payload):
                return payload
        raise SendFailed("the message does not fit, even at its shortest")

    @staticmethod
    def encode(payload: dict) -> bytes:
        return json.dumps(payload, ensure_ascii=False).encode("utf-8", "replace")

    def send(
        self,
        webhook: str,
        payload: dict,
        transport: Callable[[str, bytes], Response] = post,
        sleep: Callable[[float], None] = time.sleep,
    ) -> int:
        """Send with retries. Returns the number of attempts used."""
        if urlsplit(webhook).scheme != "https":
            raise SendFailed("the webhook is missing or is not an https address")
        url, data = self.address(webhook), self.encode(payload)
        problem = ""
        for attempt in range(1, ATTEMPTS + 1):
            wait = 2 ** (attempt - 1) + random.random()
            try:
                response = transport(url, data)
            except OSError as exc:
                # Only the type: the text of a network error can contain the URL.
                problem = f"no answer ({type(exc).__name__})"
            else:
                if self.accepted(response):
                    return attempt
                problem = f"HTTP {response.status}"
                if response.status not in (408, 429) and response.status < 500:
                    raise SendFailed(problem)
                wait = max(wait, self.retry_after(response) or 0)
            if attempt < ATTEMPTS:
                sleep(min(wait, LONGEST_WAIT))
        raise SendFailed(f"{problem} after {ATTEMPTS} attempts")
