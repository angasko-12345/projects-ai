"""Generic external web-game Tier 1 adapter.

Offline by default: a deterministic heuristic chooses among the generic
candidate tokens derived from a page's DOM snapshot. Set ``--api-base``
and ``--model`` (with ``--image`` for screenshots) to consult any
OpenAI-compatible chat-completions endpoint that accepts image content;
invalid model tokens are retried by the generic planner and fall back to
the heuristic.

The adapter codes against the shared browser bridge only. It relies on
no page-injected game API and imports no browser automation above that
bridge.

Run an external page end to end::

    python -m agent.web_game_agent --url https://example.com/game --steps 20
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import random
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from environment.browser_env import (
    DEFAULT_DOM_EXTRACTOR,
    BrowserGameEnv,
    BrowserUnavailableError,
    Click,
    ClickSequence,
    KeyAction,
    Observation,
    encode_png,
)

from .chess_planner import OpenAICompatibleMoveModel
from .slow_planner import MoveModelError, PlanContext, SlowPlannerAgent

WEB_KEYS = ("ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Enter", "Space", "Escape")
CANVAS_GRID = 4
MAX_CANDIDATES = 96

_ARROW_TOKENS = frozenset(f"key:{name}" for name in WEB_KEYS[:4])
_DIALOG_ACTION_RE = re.compile(
    r"\b(?:ok|accept|agree|continue|close|start|play|new game|restart)\b",
    re.IGNORECASE,
)
_DIALOG_HINT_RE = re.compile(r"dialog|cookie|consent", re.IGNORECASE)
_CLICK_COORD_RE = re.compile(
    r"click:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))"
)
_COORD_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_WEB_SYSTEM_PROMPT = (
    "You are a web-game action selector. Reply with exactly one action token "
    "from the provided list and nothing else."
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def candidate_tokens(
    dom_state: Mapping[str, Any] | None, keys: Sequence[str] = WEB_KEYS
) -> tuple[str, ...]:
    """Derive the generic candidate tokens for one DOM snapshot.

    Elements become ``click:<i>`` by index, each canvas contributes a
    ``CANVAS_GRID`` x ``CANVAS_GRID`` grid of ``click:<x>,<y>`` cell
    centres, and every key becomes ``key:<Name>``. Tokens are deduped in
    order and capped at ``MAX_CANDIDATES``.
    """
    if dom_state is None:
        dom: Mapping[str, Any] = {}
    elif isinstance(dom_state, Mapping):
        dom = dom_state
    else:
        raise ValueError(f"dom_state must be a mapping or None, got {type(dom_state)}")

    tokens: list[str] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        if token not in seen and len(tokens) < MAX_CANDIDATES:
            seen.add(token)
            tokens.append(token)

    elements = dom.get("elements") or ()
    for index in range(len(elements)):
        add(f"click:{index}")

    for canvas in dom.get("canvases") or ():
        if not isinstance(canvas, Sequence) or isinstance(canvas, (str, bytes)):
            continue
        if len(canvas) != 4 or not all(_is_number(value) for value in canvas):
            continue
        x, y, width, height = (float(value) for value in canvas)
        for row in range(CANVAS_GRID):
            for col in range(CANVAS_GRID):
                cx = x + (col + 0.5) * width / CANVAS_GRID
                cy = y + (row + 0.5) * height / CANVAS_GRID
                add(f"click:{cx:.4f},{cy:.4f}")

    for key in keys or ():
        if isinstance(key, str) and key:
            add(f"key:{key}")

    return tuple(tokens)


def _label_text(label: Any) -> str:
    if isinstance(label, Mapping):
        text = label.get("text", "")
        return text if isinstance(text, str) else str(text)
    return str(label)


def _element_line(index: int, element: Any) -> str:
    if isinstance(element, Mapping):
        detail = f"<{element.get('tag', '')}> {element.get('text', '')}".strip()
        return f"- click:{index} {detail} at ({element.get('x')}, {element.get('y')})"
    return f"- click:{index} {element}"


def web_context(obs: Observation, *, keys: Sequence[str] = WEB_KEYS) -> PlanContext:
    """Turn a web observation into planner candidates and a prompt."""
    dom = obs.dom_state
    if not isinstance(dom, Mapping):
        raise ValueError(f"web observation needs a DOM state mapping, got {type(dom)}")

    candidates = candidate_tokens(dom, keys=keys)
    title = dom.get("title") or ""
    url = obs.url or dom.get("url") or ""
    text = dom.get("text") or ""

    lines = [
        "Choose one action token to play this web game.",
        f"Title: {title}",
        f"URL: {url}",
        f"Visible text: {text}",
        "Labels:",
    ]
    for label in list(dom.get("labels") or ())[:40]:
        lines.append(f"- {_label_text(label)}")
    lines.append("Elements:")
    for index, element in enumerate(list(dom.get("elements") or ())[:40]):
        lines.append(_element_line(index, element))
    lines.append("Canvases:")
    for canvas in dom.get("canvases") or ():
        lines.append(f"- {list(canvas) if isinstance(canvas, Sequence) else canvas!r}")
    dialogs = list(dom.get("dialogs") or ())
    if dialogs:
        lines.append("Dialogs:")
        for dialog in dialogs:
            if isinstance(dialog, Mapping):
                lines.append(f"- {dialog.get('text', '')} (selector: {dialog.get('selector', '')})")
            else:
                lines.append(f"- {dialog}")
    lines.append(f"Candidate actions: {', '.join(candidates)}")
    lines.append("Reply with exactly one action token from the candidate list.")

    return PlanContext(
        candidates=candidates,
        prompt="\n".join(lines),
        metadata={"dom_state": dict(dom), "frame": obs.frame, "url": obs.url},
    )


def _element_click(obs: Observation, index: int) -> ClickSequence:
    dom = obs.dom_state
    if not isinstance(dom, Mapping):
        raise ValueError(f"web observation needs a DOM state mapping, got {type(dom)}")
    elements = dom.get("elements") or ()
    if index < 0 or index >= len(elements):
        raise ValueError(f"element index {index} is out of range for {len(elements)} elements")
    element = elements[index]
    if not isinstance(element, Mapping):
        raise ValueError(f"element {index} must be a mapping, got {type(element)}")
    x, y = element.get("x"), element.get("y")
    if not _is_number(x) or not _is_number(y):
        raise ValueError(f"element {index} needs numeric x and y centres, got ({x!r}, {y!r})")
    return ClickSequence(clicks=(Click(float(x), float(y)),))


def web_encoder(obs: Observation, token: str) -> ClickSequence | KeyAction:
    """Encode one candidate token as the bridge's action type."""
    if not isinstance(token, str) or not token:
        raise ValueError(f"action token must be a non-empty string, got {token!r}")

    if token.startswith("key:"):
        name = token[len("key:") :]
        if not name or name != name.strip() or any(char.isspace() or char == "," for char in name):
            raise ValueError(f"malformed key token {token!r}")
        return KeyAction(keys=(name,), hold_ms=0)

    if token.startswith("click:"):
        rest = token[len("click:") :]
        if not rest:
            raise ValueError(f"malformed click token {token!r}")
        if "," in rest:
            parts = rest.split(",")
            if len(parts) != 2:
                raise ValueError(f"malformed click token {token!r}")
            coords: list[float] = []
            for part in parts:
                part = part.strip()
                if not _COORD_RE.fullmatch(part):
                    raise ValueError(f"malformed click token {token!r}")
                value = float(part)
                if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                    raise ValueError(f"click coordinates must be in [0, 1], got {token!r}")
                coords.append(value)
            return ClickSequence(clicks=(Click(coords[0], coords[1]),))
        if not rest.isdigit():
            raise ValueError(f"malformed click token {token!r}")
        return _element_click(obs, int(rest))

    raise ValueError(f"malformed action token {token!r}")


def _context_dom(context: PlanContext) -> Mapping[str, Any]:
    dom = context.metadata.get("dom_state")
    if isinstance(dom, Mapping):
        return dom
    return context.metadata if isinstance(context.metadata, Mapping) else {}


def web_fallback(context: PlanContext, rng: random.Random | None) -> str:
    """Prefer dismissing a dialog, then an arrow key, then a seeded choice."""
    candidates = context.candidates
    if not candidates:
        raise ValueError("fallback needs at least one candidate")

    dom = _context_dom(context)
    dialogs = dom.get("dialogs")
    if dialogs is None:
        dialogs = context.metadata.get("dialogs")
    if dialogs:
        elements = dom.get("elements") or ()
        for index, element in enumerate(elements):
            token = f"click:{index}"
            if token not in candidates or not isinstance(element, Mapping):
                continue
            text = element.get("text") or ""
            if isinstance(text, str) and _DIALOG_ACTION_RE.search(text):
                return token
        for candidate in candidates:
            if candidate.startswith("click:"):
                return candidate

    for candidate in candidates:
        if candidate in _ARROW_TOKENS:
            return candidate

    if rng is None:
        return candidates[0]
    return rng.choice(candidates)


@dataclass
class ScriptedMoveModel:
    """Deterministic step script: each ``propose`` call consumes one token.

    A token that is not among the current candidates is still consumed (it
    is returned as ``None``), so an invalid script entry cannot loop.
    """

    tokens: tuple[str, ...] = ()
    _cursor: int = field(default=0, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if isinstance(self.tokens, (str, bytes)) or not isinstance(self.tokens, Sequence):
            raise ValueError(f"tokens must be a sequence of token strings, got {self.tokens!r}")
        tokens = tuple(self.tokens)
        for token in tokens:
            if not isinstance(token, str) or not token:
                raise ValueError(f"tokens must be non-empty strings, got {token!r}")
        self.tokens = tokens

    def reset(self) -> None:
        self._cursor = 0

    def propose(self, prompt: str, candidates: tuple[str, ...], attempt: int) -> str | None:
        if self._cursor >= len(self.tokens):
            return None
        token = self.tokens[self._cursor]
        self._cursor += 1
        return token if token in candidates else None


@dataclass(frozen=True)
class HeuristicMoveModel:
    """Offline deterministic proposer; attempt 0 only, never any network."""

    def propose(self, prompt: str, candidates: tuple[str, ...], attempt: int) -> str | None:
        if attempt != 0 or not candidates:
            return None
        prompt_text = prompt if isinstance(prompt, str) else ""
        if _DIALOG_HINT_RE.search(prompt_text):
            for candidate in candidates:
                if candidate.startswith("click:"):
                    return candidate
        for candidate in candidates:
            if "," in candidate and candidate.startswith("click:"):
                return candidate
        for candidate in candidates:
            if candidate.startswith("key:"):
                return candidate
        return candidates[0]


def extract_candidate(text: Any, candidates: Sequence[str]) -> str | None:
    """Pull one candidate token out of free-form model text."""
    if not isinstance(text, str):
        return None
    pool = tuple(candidates)
    for match in _CLICK_COORD_RE.finditer(text):
        x, y = float(match.group(1)), float(match.group(2))
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            continue
        token = f"click:{x:.4f},{y:.4f}"
        if token in pool:
            return token
    for candidate in sorted(pool, key=len, reverse=True):
        if not candidate or candidate not in text:
            continue
        if re.fullmatch(r"click:\d+", candidate):
            end = text.find(candidate) + len(candidate)
            if end < len(text) and text[end] in "0123456789.,":
                continue
        return candidate
    return None


def frame_to_data_url(frame: np.ndarray) -> str:
    """Encode one frame as a ``data:image/png;base64,...`` URL."""
    encoded = base64.b64encode(encode_png(frame)).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _retry_suffix(attempt: int) -> str:
    if attempt == 0:
        return ""
    return (
        f"\nAttempt {attempt + 1}: the previous answer was not legal; "
        "pick a different move from the list."
    )


@dataclass(frozen=True)
class MultimodalMoveModel(OpenAICompatibleMoveModel):
    """OpenAI-compatible model that may attach the observation frame.

    ``propose_context`` is the planner hook: it reads the frame out of
    the plan context metadata, so screenshot capture stays the caller's
    choice. Without a frame (or with ``include_image=False``) the chat
    request is the plain text-only shape.
    """

    include_image: bool = True

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.include_image, bool):
            raise ValueError(f"include_image must be a bool, got {self.include_image!r}")

    def propose(self, prompt: str, candidates: tuple[str, ...], attempt: int) -> str | None:
        content = self._chat(prompt + _retry_suffix(attempt))
        return extract_candidate(content, candidates)

    def propose_context(self, context: PlanContext, attempt: int) -> str | None:
        image_data_url = None
        if self.include_image:
            frame = context.metadata.get("frame")
            if frame is not None:
                image_data_url = frame_to_data_url(frame)
        content = self._chat(context.prompt + _retry_suffix(attempt), image_data_url)
        return extract_candidate(content, context.candidates)

    def _chat(self, prompt: str, image_data_url: str | None = None) -> str:
        url = self.api_base.rstrip("/") + "/chat/completions"
        if image_data_url is not None:
            user_content: str | list[dict[str, Any]] = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": image_data_url}},
            ]
        else:
            user_content = prompt
        body = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": _WEB_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                payload: Any = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise MoveModelError(f"model request failed: {exc}") from exc
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise MoveModelError("model response has no choices[0].message.content") from exc
        return content or ""


def build_multimodal_model(
    api_base: str | None,
    model: str | None,
    api_key: str | None = None,
    timeout_s: float = 30.0,
    include_image: bool = True,
) -> MultimodalMoveModel | None:
    """Construct the multimodal adapter only when base URL and model are set."""
    if not api_base and not model:
        return None
    if not api_base or not model:
        raise ValueError("api_base and model must be set together")
    return MultimodalMoveModel(
        api_base=api_base,
        model=model,
        api_key=api_key,
        timeout_s=timeout_s,
        include_image=include_image,
    )


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive int, got {value!r}")
    return number


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"must be a non-negative int, got {value!r}")
    return number


def _viewport(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)\s*[x,]\s*(\d+)", value.strip(), re.IGNORECASE)
    if match is None:
        raise argparse.ArgumentTypeError(f"viewport must be WxH, got {value!r}")
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError(f"viewport must be positive, got {value!r}")
    return (width, height)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Play an external web game with the Tier 1 slow planner."
    )
    parser.add_argument("--url", required=True, help="page to open")
    parser.add_argument(
        "--steps", type=_positive_int, default=20, help="maximum agent decisions before stopping"
    )
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    parser.add_argument("--channel", default=None, help="browser channel, e.g. msedge or chrome")
    parser.add_argument("--executable-path", default=None, help="explicit browser executable")
    parser.add_argument(
        "--viewport",
        type=_viewport,
        default=(800, 600),
        metavar="WxH",
        help="browser viewport as WxH or W,H (default 800,600)",
    )
    parser.add_argument(
        "--settle-ms", type=_non_negative_int, default=0, help="wait after each action (ms)"
    )
    parser.add_argument("--focus-selector", default=None, help="selector to focus after reset")
    parser.add_argument(
        "--dismiss",
        action="append",
        default=None,
        metavar="SELECTOR",
        help="selector to dismiss after reset; repeatable",
    )
    parser.add_argument("--api-base", default=None, help="OpenAI-compatible base URL")
    parser.add_argument("--model", default=None, help="chat model name")
    parser.add_argument("--api-key", default=None, help="API key (or use an env var)")
    parser.add_argument("--timeout", type=float, default=30.0, help="model request timeout (s)")
    parser.add_argument(
        "--image",
        action="store_true",
        help="capture screenshots for the multimodal model",
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--max-retries",
        type=_non_negative_int,
        default=2,
        help="illegal model moves retried before the heuristic fallback",
    )
    return parser


def _page_excerpt(obs: Observation) -> str:
    dom = obs.dom_state
    text = dom.get("text") if isinstance(dom, Mapping) else None
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())[:80]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    api_base = args.api_base or os.environ.get("UGA_API_BASE") or os.environ.get("OPENAI_BASE_URL")
    model_name = args.model or os.environ.get("UGA_MODEL") or os.environ.get("OPENAI_MODEL")
    api_key = args.api_key or os.environ.get("UGA_API_KEY") or os.environ.get("OPENAI_API_KEY")

    try:
        multimodal_model = build_multimodal_model(
            api_base,
            model_name,
            api_key,
            args.timeout,
            include_image=args.image,
        )
    except ValueError as exc:
        print(f"model configuration error: {exc}", file=sys.stderr)
        return 2

    model: MultimodalMoveModel | HeuristicMoveModel = (
        multimodal_model if multimodal_model is not None else HeuristicMoveModel()
    )

    env = BrowserGameEnv(
        args.url,
        viewport=args.viewport,
        selector=None,
        capture_pixels=args.image,
        capture_dom=True,
        dom_extractor=DEFAULT_DOM_EXTRACTOR,
        headless=not args.headed,
        channel=args.channel,
        executable_path=args.executable_path,
        focus_selector=args.focus_selector,
        dismiss_selectors=tuple(args.dismiss or ()),
        settle_ms=args.settle_ms,
        reset_settle_ms=args.settle_ms,
    )
    agent: SlowPlannerAgent[Observation, ClickSequence | KeyAction] = SlowPlannerAgent(
        planner=web_context,
        encoder=web_encoder,
        model=model,
        fallback=web_fallback,
        max_retries=args.max_retries,
        seed=args.seed,
    )
    try:
        obs = env.reset()
        for step in range(1, args.steps + 1):
            action = agent.act(obs)
            trace = agent.last_trace
            token = trace.token if trace is not None else "?"
            source = trace.source if trace is not None else "?"
            obs = env.step(action)
            print(f"{step:03d} {token} ({source}) {_page_excerpt(obs)}".rstrip())
    except BrowserUnavailableError as exc:
        print(f"browser unavailable: {exc}", file=sys.stderr)
        return 2
    finally:
        env.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
