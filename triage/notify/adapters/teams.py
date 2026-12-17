"""Microsoft Teams Workflows webhook, Adaptive Card.

https://learn.microsoft.com/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook

Untrusted text goes into TextRun, which shows it as is. TextBlock reads
Markdown and has no documented way to escape it, so only our own words go there.
The CodeBlock element is not used because it does not show on phones.
"""

from __future__ import annotations

from ..base import BaseAdapter, Response
from ..message import Code, Link, Section, Text

# Teams' limit for the whole request.
MAX_BYTES = 28 * 1024


def run(text: str, **style) -> dict:
    """Make one line of text that Teams shows as is, without reading Markdown.

    Args:
        text: one line, may be untrusted
        style: extra TextRun settings, such as fontType

    Returns:
        The card element.
    """
    inline = {"type": "TextRun", "text": text, **style}
    return {"type": "RichTextBlock", "spacing": "None", "inlines": [inline]}


class Adapter(BaseAdapter):
    """Formats and sends a Teams message with one Adaptive Card."""

    def render(self, sections: list[Section]) -> dict:
        """Build a card, with a button that opens the build.

        Args:
            sections: the message, in display order

        Returns:
            The payload as a dict.
        """
        body = []
        for section in sections:
            body.append({"type": "TextBlock", "text": f"**{section.label}**", "spacing": "Medium"})
            for part in section.parts:
                if isinstance(part, Link):
                    link = f"[{part.label}]({part.url})"
                    body.append({"type": "TextBlock", "text": link, "spacing": "None"})
                elif isinstance(part, Code):
                    body += [run(line, fontType="Monospace") for line in part.value.splitlines()]
                elif isinstance(part, Text):
                    body.append(run(part.value))
        build = sections[0].parts[1]
        card = {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.4",
            "msteams": {"width": "Full"},
            "body": body,
            "actions": [{"type": "Action.OpenUrl", "title": build.label, "url": build.url}],
        }
        attachment = {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
        return {"type": "message", "attachments": [attachment]}

    def fits(self, payload: dict) -> bool:
        """Check the size of the whole payload in bytes.

        Args:
            payload: the payload from render

        Returns:
            True if it can be sent.
        """
        return len(self.encode(payload)) <= MAX_BYTES

    def accepted(self, response: Response) -> bool:
        """Check for status 200 or 202.

        202 means the workflow took the request. Teams gives no proof that the card was posted; the
        workflow's run history shows that.

        Args:
            response: what Teams answered

        Returns:
            True if it took the message.
        """
        # 202 means the workflow took the request. Teams gives no proof that
        # the card was posted; the workflow's run history shows that.
        return response.status in (200, 202)
