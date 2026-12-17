"""Slack incoming webhook, Block Kit.

https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/
https://docs.slack.dev/messaging/formatting-message-text
"""

from __future__ import annotations

from ..base import BaseAdapter, Response
from ..message import ZERO_WIDTH, Code, Link, Section, Text

# Slack's limit for one message.
MAX_BLOCKS = 50
# Slack's limit for the text of one section.
MAX_TEXT = 3000


def escape(text: str) -> str:
    """Escape the three characters that Slack treats as markup.

    Args:
        text: plain text

    Returns:
        Text that shows as written.
    """
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def pieces(text: str, limit: int) -> list[str]:
    """Escape, then split on a limit without cutting an entity such as &lt; in half.

    Args:
        text: plain text
        limit: longest length of each piece

    Returns:
        The escaped pieces, at least one.
    """
    found, current = [], ""
    for char in text:
        safe = escape(char)
        if len(current) + len(safe) > limit:
            found.append(current)
            current = ""
        current += safe
    return [*found, current]


def block(text: str) -> dict:
    """Make one section block.

    Args:
        text: text that is already escaped

    Returns:
        The block. It sets verbatim, or Slack would turn a plain @here into a real one.
    """
    # Without verbatim, Slack turns plain "@here" and "#general" into real references.
    return {"type": "section", "text": {"type": "mrkdwn", "text": text, "verbatim": True}}


class Adapter(BaseAdapter):
    """Formats and sends a Slack message made of Block Kit blocks."""

    def render(self, sections: list[Section]) -> dict:
        """Build one block for each section. A long root cause is split over several.

        Args:
            sections: the message, in display order

        Returns:
            The payload as a dict.
        """
        blocks = []
        for section in sections:
            text = f"*{section.label}*"
            for part in section.parts:
                if isinstance(part, Link):
                    text += f"\n<{escape(part.url)}|{escape(part.label)}>"
                elif isinstance(part, Code):
                    safe = part.value.replace("```", ZERO_WIDTH.join("```"))
                    text += f"\n```{escape(safe)}```"
                elif isinstance(part, Text):
                    first, *rest = pieces(part.value, MAX_TEXT - 100)
                    if rest:
                        blocks += [block(text), *(block(p) for p in [first, *rest[:-1]])]
                        text = rest[-1]
                    else:
                        text += f"\n{first}"
            blocks.append(block(text))
        head = sections[0]
        # Shown in notifications, where blocks are not.
        summary = f"{head.label}: {head.parts[0].value}"
        return {"text": escape(summary)[:MAX_TEXT], "blocks": blocks, "unfurl_links": False}

    def fits(self, payload: dict) -> bool:
        """Check the number of blocks and the length of each one.

        Args:
            payload: the payload from render

        Returns:
            True if it can be sent.
        """
        blocks = payload["blocks"]
        return len(blocks) <= MAX_BLOCKS and all(len(b["text"]["text"]) <= MAX_TEXT for b in blocks)

    def accepted(self, response: Response) -> bool:
        """Check for status 200 with the body ok.

        Args:
            response: what Slack answered

        Returns:
            True if it took the message.
        """
        return response.status == 200 and response.body.strip() == "ok"
