"""Microsoft Teams Workflows webhook: an Adaptive Card with one colored box for each section.

https://learn.microsoft.com/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook

Untrusted text goes into TextRun, which shows it as is. TextBlock reads
Markdown and has no documented way to escape it, so only our own words go there.
The CodeBlock element is not used because it does not show on phones.
"""

from __future__ import annotations

from ..base import BaseAdapter, Response
from ..message import DOTS, Code, Link, Section, Text

# Teams' limit for the whole request.
MAX_BYTES = 28 * 1024
# Teams picks the exact shades and has no orange or purple, so cause is yellow
# and pull requests are grey. These styles also work on phones.
STYLES = {
    "problem": "attention",
    "cause": "warning",
    "change": "accent",
    "pulls": "emphasis",
    "proof": "emphasis",
    "good": "good",
    "next": "default",
}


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


def code_style(line: str, diff: bool) -> dict:
    """Pick the look of one log or diff line.

    Args:
        line: the line
        diff: True if it is from a diff

    Returns:
        TextRun settings. Added lines are green and removed lines are red.
    """
    color = {"+": "Good", "-": "Attention"}.get(line[:1]) if diff else None
    return {"fontType": "Monospace"} | ({"color": color} if color else {})


class Adapter(BaseAdapter):
    """Formats and sends a Teams message with one Adaptive Card."""

    def render(self, sections: list[Section]) -> dict:
        """Build a card, with a button that opens the build.

        Args:
            sections: the message, in display order

        Returns:
            The payload as a dict.
        """
        head, *rest = sections
        title = {"type": "TextBlock", "text": f"{DOTS[head.tone]} {head.label}", "wrap": True}
        body = [title | {"size": "ExtraLarge", "weight": "Bolder"}, run(head.parts[0].value, weight="Bolder")]
        for section in rest:
            label = {"type": "TextBlock", "text": section.label, "size": "Large", "weight": "Bolder"}
            items = [label]
            for part in section.parts:
                if isinstance(part, Link):
                    link = f"[{part.label}]({part.url})"
                    items.append({"type": "TextBlock", "text": link, "spacing": "Small"})
                    items += [run(part.note)] if part.note else []
                elif isinstance(part, Code):
                    items += [run(line, **code_style(line, part.diff)) for line in part.value.splitlines()]
                elif isinstance(part, Text):
                    items.append(run(part.value))
            box = {"type": "Container", "style": STYLES[section.tone], "spacing": "Medium", "items": items}
            body.append(box)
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
