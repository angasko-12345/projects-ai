"""A conversation as Markdown, for the export button in both clients.

One implementation keeps the desktop save dialog and the web download byte
identical, which is what "export" means to a user who has both open.
"""

from __future__ import annotations

import re

from database.database import Database, Conversation


def conversation_markdown(
    database: Database, conversation: Conversation
) -> tuple[str, str]:
    """Return ``(filename, markdown)`` for one conversation."""

    messages = database.messages_for(conversation.id)
    lines = [f"# {conversation.title}", ""]
    for message in messages:
        lines.append("## You" if message.role == "user" else "## R-AGI")
        lines.append("")
        lines.append(message.content.strip())
        lines.append("")
    slug = re.sub(r"[^a-z0-9]+", "-", conversation.title.lower()).strip("-")
    return f"{slug or 'conversation'}.md", "\n".join(lines).rstrip() + "\n"


__all__ = ["conversation_markdown"]
