"""Discord webhook, one embed.

https://docs.discord.com/developers/resources/webhook
"""

from __future__ import annotations

import json
import re

from ..base import BaseAdapter, Response
from ..message import ZERO_WIDTH, Code, Link, Section, Text

MAX_DESCRIPTION = 4096
MAX_EMBED = 6000
MAX_TITLE = 256
RED, GREY = 0xD13438, 0x8A8886


def escape(text: str) -> str:
    text = re.sub(r"([\\`*_~|\[\]()<>])", r"\\\1", text)
    return re.sub(r"^([#-])", r"\\\1", text)


def size(text: str) -> int:
    """Count UTF-16 units, so an emoji counts as two. This can only overcount."""
    return len(text.encode("utf-16-le", "replace")) // 2


class Adapter(BaseAdapter):
    def render(self, sections: list[Section]) -> dict:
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
            "color": GREY if head.label == "Triage failed" else RED,
        }
        return {"embeds": [embed], "allowed_mentions": {"parse": []}}

    def fits(self, payload: dict) -> bool:
        embed = payload["embeds"][0]
        description, title = size(embed["description"]), size(embed["title"])
        return description <= MAX_DESCRIPTION and title <= MAX_TITLE and description + title <= MAX_EMBED

    def address(self, webhook: str) -> str:
        # With wait=true Discord confirms the message was saved.
        return f"{webhook}{'&' if '?' in webhook else '?'}wait=true"

    def accepted(self, response: Response) -> bool:
        return response.status in (200, 204)

    def retry_after(self, response: Response) -> float | None:
        try:
            return float(json.loads(response.body)["retry_after"])
        except (ValueError, KeyError, TypeError):
            return super().retry_after(response)
