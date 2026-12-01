"""A deliberately small Markdown subset renderer for chat bubbles.

The rule engine produces plain text with light structure (bold, inline code,
fenced blocks, bullets). Rendering that to Qt rich text here keeps the chat
component free of formatting logic and makes every colour theme-aware.

This is not a general Markdown implementation and does not need to be: it only
handles what R-AGI's own response templates emit.
"""

from __future__ import annotations

import html
import re

from design.tokens import FONT_FAMILY_MONO, Palette

_FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_+\-]*)\n?(.*?)```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
# Emphasise only when the opening asterisk follows whitespace/line start and the
# closing one is followed by punctuation or whitespace. This stops multiplication
# in answers such as "3*x^2 + 2*x" from being mistaken for italics.
_ITALIC = re.compile(r"(^|\s)\*([^*\n]+?)\*(?=\s|[.,;:!?]|$)", re.MULTILINE)
_STRIKE = re.compile(r"~~(.+?)~~")
_BULLET = re.compile(r"^[-*•]\s+")
_HEADING = re.compile(r"^(#{1,3})\s+(.+)$")


def _inline_style(palette: Palette) -> str:
    return (
        f"font-family:{FONT_FAMILY_MONO}; font-size:12px; "
        f"background-color:{palette.surface_sunken}; color:{palette.text_primary};"
    )


def render_markdown_lite(text: str, palette: Palette) -> str:
    """Convert R-AGI response text into HTML suited to a QLabel."""

    if not text:
        return ""

    blocks: list[str] = []
    inline_codes: list[str] = []

    def stash_block(match: re.Match[str]) -> str:
        blocks.append(match.group(2).rstrip("\n"))
        return f"\x00BLOCK{len(blocks) - 1}\x00"

    def stash_inline(match: re.Match[str]) -> str:
        inline_codes.append(match.group(1))
        return f"\x00INLINE{len(inline_codes) - 1}\x00"

    working = _FENCE.sub(stash_block, text)
    working = html.escape(working, quote=False)
    working = _INLINE_CODE.sub(stash_inline, working)

    working = _BOLD.sub(r"<b>\1</b>", working)
    working = _ITALIC.sub(r"\1<i>\2</i>", working)
    working = _STRIKE.sub(r"<s>\1</s>", working)

    lines: list[str] = []
    for raw_line in working.split("\n"):
        stripped = raw_line.strip()
        heading = _HEADING.match(stripped)
        if heading:
            level = len(heading.group(1))
            weight = 600 if level == 1 else 500
            size = "15px" if level == 1 else "13px"
            lines.append(
                f'<span style="font-weight:{weight}; font-size:{size}; '
                f'color:{palette.text_primary};">{heading.group(2)}</span>'
            )
            continue
        if _BULLET.match(stripped):
            lines.append("•&nbsp;&nbsp;" + stripped[2:])
            continue
        if stripped == "---":
            lines.append(
                f'<span style="color:{palette.divider};">'
                "────────────────────────</span>"
            )
            continue
        lines.append(raw_line)

    body = "<br/>".join(lines)

    for index, code in enumerate(inline_codes):
        span = (
            f'<span style="{_inline_style(palette)}">&nbsp;'
            f"{html.escape(code)}&nbsp;</span>"
        )
        body = body.replace(f"\x00INLINE{index}\x00", span)

    for index, code in enumerate(blocks):
        escaped = html.escape(code).replace("\n", "<br/>").replace("  ", "&nbsp;&nbsp;")
        block = (
            f'<span style="{_inline_style(palette)}">&nbsp;{escaped}&nbsp;</span>'
        )
        body = body.replace(f"\x00BLOCK{index}\x00", block)

    return body.replace("\x00BLOCK", "").replace("\x00INLINE", "")


def plain_preview(text: str, limit: int = 120) -> str:
    """Condense response text into a one-line preview for lists."""

    if not text:
        return ""
    stripped = re.sub(r"```.*?```", " [code] ", text, flags=re.DOTALL)
    stripped = re.sub(r"[*_`#>]", "", stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    if len(stripped) <= limit:
        return stripped
    cut = stripped[: limit - 1].rstrip()
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut + "…"


def strip_markdown(text: str) -> str:
    """Return plain text with Markdown markers removed (used for speech)."""

    if not text:
        return ""
    clean = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    clean = re.sub(r"`([^`]+)`", r"\1", clean)
    clean = re.sub(r"\*\*(.+?)\*\*", r"\1", clean, flags=re.DOTALL)
    clean = re.sub(r"\*(.+?)\*", r"\1", clean)
    clean = re.sub(r"^[-*•]\s+", "", clean, flags=re.MULTILINE)
    clean = re.sub(r"^#{1,3}\s+", "", clean, flags=re.MULTILINE)
    clean = re.sub(r"[ \t]+", " ", clean)
    return clean.strip()


__all__ = ["render_markdown_lite", "plain_preview", "strip_markdown"]
