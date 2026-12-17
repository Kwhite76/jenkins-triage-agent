"""Microsoft Teams Workflows webhook, Adaptive Card.

https://learn.microsoft.com/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook

Untrusted text goes into TextRun, which shows it as is. TextBlock reads
Markdown and has no documented way to escape it, so only our own words go there.
The CodeBlock element is not used because it does not show on phones.
"""

from __future__ import annotations

from ..base import BaseAdapter, Response
from ..message import Code, Link, Section, Text

MAX_BYTES = 28 * 1024


def run(text: str, **style) -> dict:
    inline = {"type": "TextRun", "text": text, **style}
    return {"type": "RichTextBlock", "spacing": "None", "inlines": [inline]}


class Adapter(BaseAdapter):
    def render(self, sections: list[Section]) -> dict:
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
        return len(self.encode(payload)) <= MAX_BYTES

    def accepted(self, response: Response) -> bool:
        # 202 means the workflow took the request. Teams gives no proof that
        # the card was posted; the workflow's run history shows that.
        return response.status in (200, 202)
