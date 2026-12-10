"""Server-side catalog of consumer chat sites reachable by the extension.

This module is the single server-side source for site metadata and CSS
selector candidates. The browser extension mirrors a verified subset in
``extension/selectors.json``; the four shared hosts are asserted equal by
the test suite so the two copies cannot drift silently.

Each entry has exactly these keys: ``key``, ``display_name``, ``host``,
``channel`` (``consumer:<key>`` for browser sites), ``selectors`` (the six
lists below), ``verified`` and ``notes``.
"""

from __future__ import annotations

import copy
from typing import TypedDict

SELECTOR_FIELDS: tuple[str, ...] = (
    "assistantMessage",
    "composer",
    "sendButton",
    "streamingIndicator",
    "loginMarker",
    "captchaMarker",
)


class SiteEntry(TypedDict):
    """One public catalog entry (see module docstring for the key list)."""

    key: str
    display_name: str
    host: str
    channel: str
    selectors: dict[str, list[str]]
    verified: bool
    notes: str


GENERIC_CAPTCHA_MARKERS: list[str] = [
    'iframe[src*="captcha"]',
    'iframe[src*="challenges.cloudflare.com"]',
    '[data-testid="captcha"]',
]

GENERIC_LOGIN_MARKERS: list[str] = [
    'a[href*="/login"]',
    'button[data-testid="login-button"]',
]

# The first four entries duplicate extension/selectors.json exactly. Keep
# them byte-identical in selector content and order; a drift test enforces it.
SITE_CATALOG: list[SiteEntry] = [
    {
        "key": "chatgpt",
        "display_name": "ChatGPT",
        "host": "chatgpt.com",
        "channel": "consumer:chatgpt",
        "selectors": {
            "assistantMessage": [
                '[data-message-author-role="assistant"]',
                '[data-testid^="conversation-turn"] [data-message-author-role="assistant"]',
                'div[data-message-author-role="assistant"]',
                '[data-message-author-role="assistant"] > div',
                'article [data-message-author-role="assistant"]',
                '[data-testid^="conversation-turn"]',
                "div.agent-turn",
                "main .markdown",
            ],
            "composer": [
                "#prompt-textarea",
                'div[contenteditable="true"][role="textbox"]',
                '#composer-background [contenteditable="true"]',
                '[data-testid="composer"] [contenteditable="true"]',
                'div.ProseMirror[contenteditable="true"]',
                'form div[contenteditable="true"]',
            ],
            "sendButton": [
                'button[data-testid="send-button"]',
                "#composer-submit-button",
                'button[aria-label="Send prompt"]',
                'button[aria-label*="Send" i]',
                'button[aria-label*="send prompt" i]',
            ],
            "streamingIndicator": [
                'button[data-testid="stop-button"]',
                'button[aria-label*="Stop" i]',
                'button[aria-label*="stop generating" i]',
            ],
            "loginMarker": [
                'a[href*="/auth/login"]',
                'button[data-testid="login-button"]',
                'a[href*="login"]',
            ],
            "captchaMarker": [
                'iframe[src*="captcha"]',
                'iframe[src*="challenges.cloudflare.com"]',
                '[data-testid="captcha"]',
            ],
        },
        "verified": True,
        "notes": "Verified live.",
    },
    {
        "key": "claude",
        "display_name": "Claude",
        "host": "claude.ai",
        "channel": "consumer:claude",
        "selectors": {
            "assistantMessage": [
                ".font-claude-message",
                '[data-testid="assistant-message"]',
                '[data-testid="model-output"]',
                "div[data-is-streaming] .font-claude-message",
                ".font-claude-response",
            ],
            "composer": [
                'div[contenteditable="true"].ProseMirror',
                '[data-testid="composer"] [contenteditable="true"]',
                'div[contenteditable="true"][role="textbox"]',
                'fieldset div[contenteditable="true"]',
                'div[contenteditable="true"]',
            ],
            "sendButton": [
                'button[aria-label="Send Message"]',
                'button[aria-label="Send message"]',
                'button[aria-label*="Send" i]',
                'button[data-testid="send-button"]',
            ],
            "streamingIndicator": [
                'button[aria-label="Stop response"]',
                'button[aria-label*="Stop" i]',
                'button[data-testid="stop-button"]',
            ],
            "loginMarker": [
                'a[href*="/login"]',
                'button[data-testid="login-button"]',
                'a[href*="claude.ai/login"]',
            ],
            "captchaMarker": [
                'iframe[src*="captcha"]',
                'iframe[src*="challenges.cloudflare.com"]',
                '[data-testid="captcha"]',
            ],
        },
        "verified": True,
        "notes": "Verified live.",
    },
    {
        "key": "gemini",
        "display_name": "Gemini",
        "host": "gemini.google.com",
        "channel": "consumer:gemini",
        "selectors": {
            "assistantMessage": [
                "model-response message-content",
                "model-response .markdown",
                ".model-response-text",
                "model-response",
            ],
            "composer": [
                'rich-textarea div[contenteditable="true"][role="textbox"]',
                'rich-textarea div[contenteditable="true"]',
                'div.ql-editor[contenteditable="true"]',
                'textarea[aria-label*="prompt" i]',
            ],
            "sendButton": [
                'button[aria-label*="Send message" i]',
                "button.send-button",
                'button[aria-label*="Send" i]',
                'button[mattooltip*="Send" i]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
                "button.stop-icon",
                'button[data-testid="stop-button"]',
            ],
            "loginMarker": [
                'a[href*="accounts.google.com/ServiceLogin"]',
                'a[href*="accounts.google.com/signin"]',
                'button[aria-label*="Sign in" i]',
            ],
            "captchaMarker": [
                'iframe[src*="recaptcha"]',
                'iframe[src*="captcha"]',
                '[data-testid="captcha"]',
            ],
        },
        "verified": True,
        "notes": "Verified live.",
    },
    {
        "key": "aistudio",
        "display_name": "AI Studio",
        "host": "aistudio.google.com",
        "channel": "consumer:aistudio",
        "selectors": {
            "assistantMessage": [
                "ms-chat-turn .model-response-text",
                'ms-chat-turn[data-turn-role="Model"]',
                ".chat-turn-container.model",
                'div[data-turn-role="Model"]',
            ],
            "composer": [
                "ms-prompt-box textarea",
                'textarea[aria-label*="prompt" i]',
                'div[contenteditable="true"]',
                "textarea",
            ],
            "sendButton": [
                'ms-prompt-box button[aria-label*="Send" i]',
                'button[aria-label*="Send" i]',
                'button[type="submit"]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
                'ms-prompt-box button[aria-label*="stop" i]',
                'button[data-testid="stop-button"]',
            ],
            "loginMarker": [
                'a[href*="accounts.google.com/ServiceLogin"]',
                'a[href*="accounts.google.com/signin"]',
                'button[data-testid="sign-in"]',
            ],
            "captchaMarker": [
                'iframe[src*="recaptcha"]',
                'iframe[src*="captcha"]',
                '[data-testid="captcha"]',
            ],
        },
        "verified": False,
        "notes": "Never live-tested.",
    },
    {
        "key": "grok",
        "display_name": "Grok",
        "host": "grok.com",
        "channel": "consumer:grok",
        "selectors": {
            "assistantMessage": [
                ".message-bubble",
                '[data-testid="conversation-turn"] [data-message-author-role="assistant"]',
            ],
            "composer": [
                'div.tiptap.ProseMirror[contenteditable="true"]',
                'div[aria-label="Message Grok"][role="textbox"]',
                'div.tiptap[contenteditable="true"]',
            ],
            "sendButton": [
                'button[aria-label*="Send" i]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
            ],
            "loginMarker": [
                'a[href*="/sign-in"]',
                'button[data-testid="login-button"]',
            ],
            "captchaMarker": list(GENERIC_CAPTCHA_MARKERS),
        },
        "verified": False,
        "notes": "Composer verified logged-out 2026-12-10; replies unverified.",
    },
    {
        "key": "perplexity",
        "display_name": "Perplexity",
        "host": "perplexity.ai",
        "channel": "consumer:perplexity",
        "selectors": {
            "assistantMessage": [
                '[data-testid="answer"]',
                ".prose",
            ],
            "composer": [
                'div[role="textbox"][aria-label*="Type /" i]',
                'div[contenteditable="true"][role="textbox"]',
            ],
            "sendButton": [
                'button[aria-label*="Submit" i]',
                'button[aria-label*="Send" i]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
            ],
            "loginMarker": [
                'a[href*="/login"]',
            ],
            "captchaMarker": list(GENERIC_CAPTCHA_MARKERS),
        },
        "verified": False,
        "notes": "Unverified best-effort selectors; use Click-to-Teach to confirm.",
    },
    {
        "key": "deepseek",
        "display_name": "DeepSeek",
        "host": "chat.deepseek.com",
        "channel": "consumer:deepseek",
        "selectors": {
            "assistantMessage": [
                '[data-message-author-role="assistant"]',
                ".ds-markdown",
            ],
            "composer": [
                'textarea[placeholder*="Message" i]',
                'div[contenteditable="true"]',
            ],
            "sendButton": [
                'button[aria-label*="Send" i]',
                'div[role="button"][aria-label*="Send" i]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
            ],
            "loginMarker": [
                *GENERIC_LOGIN_MARKERS,
                'a[href*="sign_in"]',
                'a[href*="login"]',
            ],
            "captchaMarker": list(GENERIC_CAPTCHA_MARKERS),
        },
        "verified": False,
        "notes": "Bot-challenged to headless checks; use Click-to-Teach to confirm.",
    },
    {
        "key": "mistral",
        "display_name": "Mistral",
        "host": "chat.mistral.ai",
        "channel": "consumer:mistral",
        "selectors": {
            "assistantMessage": [
                '[data-message-author-role="assistant"]',
            ],
            "composer": [
                'textarea[placeholder*="Message" i]',
                'div[contenteditable="true"]',
            ],
            "sendButton": [
                'button[aria-label*="Send" i]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
            ],
            "loginMarker": list(GENERIC_LOGIN_MARKERS),
            "captchaMarker": list(GENERIC_CAPTCHA_MARKERS),
        },
        "verified": False,
        "notes": "Bot-challenged to headless checks; use Click-to-Teach to confirm.",
    },
    {
        "key": "copilot",
        "display_name": "Copilot",
        "host": "copilot.microsoft.com",
        "channel": "consumer:copilot",
        "selectors": {
            "assistantMessage": [
                '[data-message-author-role="assistant"]',
                "cib-message",
            ],
            "composer": [
                'textarea[placeholder*="Message" i]',
                'div[contenteditable="true"][role="textbox"]',
            ],
            "sendButton": [
                'button[aria-label="Send message"]',
                'button[aria-label*="Send" i]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
            ],
            "loginMarker": [
                'a[href*="login.microsoftonline"]',
            ],
            "captchaMarker": list(GENERIC_CAPTCHA_MARKERS),
        },
        "verified": False,
        "notes": "Unverified; assistant selectors are best effort.",
    },
    {
        "key": "qwen",
        "display_name": "Qwen",
        "host": "qwen.ai",
        "channel": "consumer:qwen",
        "selectors": {
            "assistantMessage": [
                ".qwen-chat-message-assistant",
                'div[class*="MessageItem"]',
            ],
            "composer": [
                'textarea[class*="MessageInput__TextArea"]',
                'textarea[placeholder*="How can I help" i]',
            ],
            "sendButton": [
                'button[aria-label*="Send" i]',
                'button[type="submit"]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
            ],
            "loginMarker": list(GENERIC_LOGIN_MARKERS),
            "captchaMarker": list(GENERIC_CAPTCHA_MARKERS),
        },
        "verified": False,
        "notes": "Composer verified logged-out; replies unverified.",
    },
    {
        "key": "huggingchat",
        "display_name": "HuggingChat",
        "host": "huggingface.co",
        "channel": "consumer:huggingchat",
        "selectors": {
            "assistantMessage": [
                '[data-message-author-role="assistant"]',
                ".prose",
            ],
            "composer": [
                'textarea[placeholder="Ask anything"]',
                'textarea[role="combobox"]',
            ],
            "sendButton": [
                'button[aria-label*="Send" i]',
                'button[type="submit"]',
            ],
            "streamingIndicator": [
                'button[aria-label*="Stop" i]',
            ],
            "loginMarker": list(GENERIC_LOGIN_MARKERS),
            "captchaMarker": list(GENERIC_CAPTCHA_MARKERS),
        },
        "verified": False,
        "notes": (
            "Composer verified logged-out; replies unverified. "
            "Host matching is by hostname only, so the chat UI "
            "under /chat paths is accepted."
        ),
    },
]


def _normalize_token(key_or_host: object) -> str:
    """Reduce a key, host, URL, or host:port to a bare lowercase token."""
    text = str(key_or_host or "").strip().lower()
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if text.startswith("[") and "]" in text:
        text = text[1 : text.index("]")]
    else:
        text = text.split(":", 1)[0]
    return text.strip().rstrip(".")


def _public_entry(entry: SiteEntry) -> SiteEntry:
    """Return a deep copy holding only the public catalog keys."""
    selectors = entry.get("selectors") if isinstance(entry.get("selectors"), dict) else {}
    return {
        "key": entry.get("key"),
        "display_name": entry.get("display_name"),
        "host": entry.get("host"),
        "channel": entry.get("channel"),
        "selectors": {
            field: list(selectors.get(field) or []) for field in SELECTOR_FIELDS
        },
        "verified": bool(entry.get("verified")),
        "notes": str(entry.get("notes") or ""),
    }


def get_site(key_or_host: object) -> SiteEntry | None:
    """Look up a catalog entry by key, exact host, or host suffix.

    A hostname matches when it equals a catalog host or is a subdomain of
    it (for example ``www.grok.com`` matches ``grok.com``). Returns a deep
    copy, or None when nothing matches.
    """
    token = _normalize_token(key_or_host)
    if not token:
        return None
    for entry in SITE_CATALOG:
        if entry.get("key") == token:
            return copy.deepcopy(_public_entry(entry))
    for entry in sorted(
        SITE_CATALOG, key=lambda item: len(str(item.get("host") or "")), reverse=True
    ):
        host = str(entry.get("host") or "")
        if token == host or token.endswith("." + host):
            return copy.deepcopy(_public_entry(entry))
    return None


def public_catalog() -> list[SiteEntry]:
    """Return deep copies of every catalog entry with only public keys."""
    return [copy.deepcopy(_public_entry(entry)) for entry in SITE_CATALOG]


__all__ = [
    "GENERIC_CAPTCHA_MARKERS",
    "GENERIC_LOGIN_MARKERS",
    "SELECTOR_FIELDS",
    "SITE_CATALOG",
    "SiteEntry",
    "get_site",
    "public_catalog",
]
