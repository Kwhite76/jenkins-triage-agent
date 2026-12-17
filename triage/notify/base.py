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

# Tries for each target, including the first.
ATTEMPTS = 4
# Longest wait between tries, in seconds.
LONGEST_WAIT = 60.0


class Response(NamedTuple):
    """What a platform answered.

    Attributes:
        status: HTTP status code
        headers: response headers
        body: the start of the body
    """

    status: int
    headers: dict
    body: str


class SendFailed(Exception):
    """A target can't be reached. The message is safe to log and never contains the webhook URL."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Stops urllib from following redirects, so a login or message goes only where we sent it."""

    def redirect_request(self, *args):
        """Refuse every redirect.

        Args:
            args: what urllib passes, unused

        Returns:
            None, which urllib treats as an HTTP error.
        """
        return None


def post(url: str, data: bytes) -> Response:
    """Send one HTTP POST.

    Args:
        url: full address
        data: the JSON body

    Returns:
        The answer, including error answers such as 429.

    Raises:
        OSError: if there was no answer at all
    """
    headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": "jenkins-triage-agent"}
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as answer:
            return Response(answer.status, dict(answer.headers), answer.read(4096).decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        return Response(exc.code, dict(exc.headers), exc.read(4096).decode("utf-8", "replace"))


class BaseAdapter:
    """What every platform shares: choosing a size that fits, sending and retrying.

    To add a platform, subclass this, name the class Adapter, and implement render, fits and accepted.
    """

    def render(self, sections: list[Section]) -> dict:
        """Build the platform's payload, with its own escaping.

        Args:
            sections: the message, in display order

        Returns:
            The payload as a dict.

        Raises:
            NotImplementedError: unless the platform implements it
        """
        raise NotImplementedError

    def fits(self, payload: dict) -> bool:
        """Check the platform's size limits.

        Args:
            payload: the payload from render

        Returns:
            True if it can be sent.

        Raises:
            NotImplementedError: unless the platform implements it
        """
        raise NotImplementedError

    def accepted(self, response: Response) -> bool:
        """Check the platform's success codes.

        Args:
            response: what the platform answered

        Returns:
            True if it took the message.

        Raises:
            NotImplementedError: unless the platform implements it
        """
        raise NotImplementedError

    def address(self, webhook: str) -> str:
        """Adjust the address before sending. Most platforms don't need this.

        Args:
            webhook: the webhook URL

        Returns:
            The address to post to.
        """
        return webhook

    def retry_after(self, response: Response) -> float | None:
        """Read how long the platform asked us to wait.

        Args:
            response: what the platform answered

        Returns:
            Seconds, or None if it didn't say.
        """
        for name, value in response.headers.items():
            if name.lower() == "retry-after":
                try:
                    return float(value)
                except ValueError:
                    return None
        return None

    def build(self, versions: Iterable[list[Section]]) -> dict:
        """Render the first version of the message that fits.

        Args:
            versions: message versions, longest first

        Returns:
            The payload to send.

        Raises:
            SendFailed: if even the shortest version is too long
        """
        for sections in versions:
            payload = self.render(sections)
            if self.fits(payload):
                return payload
        raise SendFailed("the message does not fit, even at its shortest")

    @staticmethod
    def encode(payload: dict) -> bytes:
        """Turn a payload into the exact bytes that are sent.

        Args:
            payload: the payload from build

        Returns:
            UTF-8 JSON.
        """
        return json.dumps(payload, ensure_ascii=False).encode("utf-8", "replace")

    def send(
        self,
        webhook: str,
        payload: dict,
        transport: Callable[[str, bytes], Response] = post,
        sleep: Callable[[float], None] = time.sleep,
    ) -> int:
        """Send a message. Temporary failures are retried with growing waits.

        Args:
            webhook: the webhook URL
            payload: the payload from build
            transport: does the POST; tests replace it
            sleep: does the waiting; tests replace it

        Returns:
            The number of attempts used.

        Raises:
            SendFailed: on a permanent error, or after ATTEMPTS tries
        """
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
