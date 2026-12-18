"""Slack incoming webhook: Block Kit, with each section in its own colored attachment.

Slack calls attachments a legacy feature, but nothing else there can have a color.

https://docs.slack.dev/legacy/legacy-messaging/legacy-secondary-message-attachments/
https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/
https://docs.slack.dev/messaging/formatting-message-text
"""

from __future__ import annotations

from ..base import BaseAdapter, Response
from ..message import COLORS, DOTS, ZERO_WIDTH, Code, Link, Section, Text

# Slack's limit for one message.
MAX_BLOCKS = 50
# Slack's limit for the text of one section.
MAX_TEXT = 3000
# Slack's limit for a header.
MAX_HEADER = 150
# Slack's limit for attachments in one message.
MAX_ATTACHMENTS = 20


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


def header(text: str) -> dict:
    """Make a block in Slack's largest text.

    Args:
        text: always our own wording

    Returns:
        The block.
    """
    return {"type": "header", "text": {"type": "plain_text", "text": text[:MAX_HEADER], "emoji": True}}


class Adapter(BaseAdapter):
    """Formats and sends a Slack message with a title and one attachment for each section."""

    def render(self, sections: list[Section]) -> dict:
        """Build the title, then a colored attachment for each section. Long text gets several blocks.

        Args:
            sections: the message, in display order

        Returns:
            The payload as a dict.
        """
        head, *rest = sections
        name, link = head.parts
        place = f"*{escape(name.value)}*  <{escape(link.url)}|{escape(link.label)}>"
        attachments = []
        for section in rest:
            blocks, text = [header(section.label)], ""
            for part in section.parts:
                if isinstance(part, Link):
                    text += f"\n<{escape(part.url)}|{escape(part.label)}> {escape(part.note)}".rstrip()
                elif isinstance(part, Code):
                    safe = part.value.replace("```", ZERO_WIDTH.join("```"))
                    text += f"\n```{escape(safe)}```"
                elif isinstance(part, Text):
                    first, *more = pieces(part.value, MAX_TEXT - 100)
                    text += f"\n{first}"
                    for piece in more:
                        blocks.append(block(text.strip()))
                        text = piece
            blocks.append(block(text.strip()))
            attachments.append({"color": COLORS[section.tone], "blocks": blocks})
        return {
            # Shown in notifications, where blocks are not.
            "text": escape(f"{head.label}: {name.value}")[:MAX_TEXT],
            "blocks": [header(f"{DOTS[head.tone]} {head.label}"), block(place)],
            "attachments": attachments,
            "unfurl_links": False,
        }

    def fits(self, payload: dict) -> bool:
        """Check the number of blocks and attachments, and the length of each block.

        Args:
            payload: the payload from render

        Returns:
            True if it can be sent.
        """
        blocks = [*payload["blocks"], *(b for a in payload["attachments"] for b in a["blocks"])]
        return (
            len(blocks) <= MAX_BLOCKS
            and len(payload["attachments"]) <= MAX_ATTACHMENTS
            and all(len(b["text"]["text"]) <= MAX_TEXT for b in blocks)
        )

    def accepted(self, response: Response) -> bool:
        """Check for status 200 with the body ok.

        Args:
            response: what Slack answered

        Returns:
            True if it took the message.
        """
        return response.status == 200 and response.body.strip() == "ok"
