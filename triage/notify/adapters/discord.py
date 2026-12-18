"""Discord webhook, one embed.

https://docs.discord.com/developers/resources/webhook
"""

from __future__ import annotations

import json
import re

from ..base import BaseAdapter, Response
from ..message import ZERO_WIDTH, Code, Link, Section, Text

# Discord's limit for an embed's description.
MAX_DESCRIPTION = 4096
# Discord's limit for all the text in a message's embeds.
MAX_EMBED = 6000
# Discord's limit for an embed's title.
MAX_TITLE = 256
# The side bar is red for a diagnosis. These messages have their own color.
COLORS = {
    "Triage failed": 0x8A8886,
    "Fix proposed": 0x0F6CBD,
    "Fix merged": 0x107C10,
    "Fix needs a person": 0xF7630C,
}
# The color of every other message.
RED = 0xD13438


def escape(text: str) -> str:
    """Escape the characters that Discord reads as Markdown.

    Args:
        text: plain text on one line

    Returns:
        Text that shows as written.
    """
    text = re.sub(r"([\\`*_~|\[\]()<>])", r"\\\1", text)
    return re.sub(r"^([#-])", r"\\\1", text)


def size(text: str) -> int:
    """Count UTF-16 units, so an emoji counts as two. This can only overcount.

    Args:
        text: any text

    Returns:
        The length to compare with Discord's limits.
    """
    return len(text.encode("utf-16-le", "replace")) // 2


class Adapter(BaseAdapter):
    """Formats and sends a Discord message with one embed."""

    def render(self, sections: list[Section]) -> dict:
        """Build one embed, with every section in its description.

        Args:
            sections: the message, in display order

        Returns:
            The payload as a dict.
        """
        head, *rest = sections
        name, link = head.parts
        # Everything goes in the description, because Discord always shows
        # embed fields after it and that would change the order.
        lines = [f"[{link.label}]({link.url})"]
        for section in rest:
            lines.append(f"**{section.label}**")
            for part in section.parts:
                if isinstance(part, Link):
                    lines.append(f"[{part.label}]({part.url})")
                elif isinstance(part, Code):
                    safe = part.value.replace("```", ZERO_WIDTH.join("```"))
                    lines.append(f"```\n{safe}\n```")
                elif isinstance(part, Text):
                    lines.append(escape(part.value))
        embed = {
            "title": escape(f"{head.label}: {name.value}")[:MAX_TITLE].rstrip("\\"),
            "url": link.url,
            "description": "\n".join(lines),
            "color": COLORS.get(head.label, RED),
        }
        return {"embeds": [embed], "allowed_mentions": {"parse": []}}

    def fits(self, payload: dict) -> bool:
        """Check the lengths of the title, the description and both together.

        Args:
            payload: the payload from render

        Returns:
            True if it can be sent.
        """
        embed = payload["embeds"][0]
        description, title = size(embed["description"]), size(embed["title"])
        return description <= MAX_DESCRIPTION and title <= MAX_TITLE and description + title <= MAX_EMBED

    def address(self, webhook: str) -> str:
        """Ask Discord to confirm that the message was saved.

        Args:
            webhook: the webhook URL

        Returns:
            The address with wait=true added.
        """
        # With wait=true Discord confirms the message was saved.
        return f"{webhook}{'&' if '?' in webhook else '?'}wait=true"

    def accepted(self, response: Response) -> bool:
        """Check for status 200 or 204.

        Args:
            response: what Discord answered

        Returns:
            True if it took the message.
        """
        return response.status in (200, 204)

    def retry_after(self, response: Response) -> float | None:
        """Read the wait from the body, where Discord puts it, or else from the header.

        Args:
            response: what Discord answered

        Returns:
            Seconds, or None if it didn't say.
        """
        try:
            return float(json.loads(response.body)["retry_after"])
        except (ValueError, KeyError, TypeError):
            return super().retry_after(response)
