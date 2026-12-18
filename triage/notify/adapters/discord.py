"""Discord webhook: a large title, then one embed for each section, in its color.

https://docs.discord.com/developers/resources/webhook
"""

from __future__ import annotations

import json
import re

from ..base import BaseAdapter, Response
from ..message import COLORS, DOTS, ZERO_WIDTH, Code, Link, Section, Text

# Discord's limit for the plain part of a message, above the embeds.
MAX_CONTENT = 2000
# Discord's limit for an embed's description.
MAX_DESCRIPTION = 4096
# Discord's limit for all the text in a message's embeds.
MAX_EMBEDS_TEXT = 6000
# Discord's limit for embeds in one message.
MAX_EMBEDS = 10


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
    """Formats and sends a Discord message with a title and one embed for each section."""

    def render(self, sections: list[Section]) -> dict:
        """Put the title above the embeds, because only there is a heading really large.

        Args:
            sections: the message, in display order

        Returns:
            The payload as a dict.
        """
        head, *rest = sections
        name, link = head.parts
        # The angle brackets stop Discord from adding a preview of the page.
        place = f"**{escape(name.value)}** [{link.label}](<{link.url}>)"
        embeds = []
        for section in rest:
            lines = [f"## {section.label}"]
            for part in section.parts:
                if isinstance(part, Link):
                    lines.append(f"[{part.label}]({part.url}) {escape(part.note)}".rstrip())
                elif isinstance(part, Code):
                    safe = part.value.replace("```", ZERO_WIDTH.join("```"))
                    # Discord colors added and removed lines itself.
                    lines.append(f"```{'diff' if part.diff else ''}\n{safe}\n```")
                elif isinstance(part, Text):
                    lines.append(escape(part.value))
            embeds.append({"description": "\n".join(lines), "color": int(COLORS[section.tone][1:], 16)})
        return {
            "content": f"# {DOTS[head.tone]} {head.label}\n{place}",
            "embeds": embeds,
            "allowed_mentions": {"parse": []},
        }

    def fits(self, payload: dict) -> bool:
        """Check the number of embeds, the length of each and all of them together.

        Args:
            payload: the payload from render

        Returns:
            True if it can be sent.
        """
        lengths = [size(embed["description"]) for embed in payload["embeds"]]
        return (
            size(payload["content"]) <= MAX_CONTENT
            and len(lengths) <= MAX_EMBEDS
            and max(lengths) <= MAX_DESCRIPTION
            and sum(lengths) <= MAX_EMBEDS_TEXT
        )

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
