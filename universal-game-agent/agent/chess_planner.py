"""Chess Tier 1: a SlowPlannerAgent wired to the chess browser page.

Offline by default: a deterministic material/centre heuristic chooses
among the page's legal moves. Set ``--api-base`` and ``--model`` (or
``UGA_API_BASE``/``UGA_MODEL``) to consult any OpenAI-compatible
chat-completions endpoint; illegal model moves are retried by the
generic planner and fall back to the heuristic.

Run the end-to-end demo (White plays the page's built-in Black opponent)::

    python -m agent.chess_planner --html games/web/chess.html --plies 40
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from environment.browser_chess import (
    DEFAULT_CHESS_HTML,
    PIECE_VALUES,
    ChessBrowserEnv,
    ChessState,
    click_sequence_for_move,
)
from environment.browser_env import BrowserUnavailableError, ClickSequence, Observation

from .slow_planner import MoveModelError, PlanContext, SlowPlannerAgent

_UCI_RE = re.compile(r"\b([a-h][1-8][a-h][1-8][qrbn]?)\b")
_SYSTEM_PROMPT = (
    "You are a chess move selector. Reply with exactly one legal UCI move from the "
    "provided list and nothing else."
)
DEFAULT_TIMEOUT_S = 60.0
MAX_HTTP_RETRIES = 2
MAX_RETRY_DELAY_S = 10.0
_RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})


def _retry_delay_seconds(headers: Any, attempt: int) -> float:
    """Bounded backoff for one retryable HTTP failure."""
    value = headers.get("Retry-After") if headers is not None else None
    if value:
        try:
            delay = float(value)
        except (TypeError, ValueError):
            delay = 0.0
        if delay > 0:
            return min(delay, MAX_RETRY_DELAY_S)
    return min(float(attempt + 1), MAX_RETRY_DELAY_S)


def _server_error_delay(attempt: int) -> float:
    """Exponential backoff with jitter for a transient 5xx response."""
    base = min(2.0**attempt, MAX_RETRY_DELAY_S)
    return min(base + random.uniform(0.0, 0.25), MAX_RETRY_DELAY_S)


def post_chat_completion(request: urllib.request.Request, timeout_s: float) -> Any:
    """POST a chat request, retrying transient HTTP failures with bounded backoff.

    ``HTTPError`` is a ``URLError`` subclass, so it is handled first; 429 and
    transient 500/502/503/504 responses are retried, and the final failure
    raises ``MoveModelError(reason=f"HTTP {code}")``. Timeouts and transport
    failures carry their own reason.
    """
    attempt = 0
    while True:
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in _RETRYABLE_HTTP_CODES and attempt < MAX_HTTP_RETRIES:
                delay = (
                    _retry_delay_seconds(exc.headers, attempt)
                    if exc.code == 429
                    else _server_error_delay(attempt)
                )
                time.sleep(delay)
                attempt += 1
                continue
            reason = f"HTTP {exc.code}"
            raise MoveModelError(f"model request failed: HTTP {exc.code}", reason=reason) from exc
        except TimeoutError as exc:
            raise MoveModelError("model request timed out", reason="timeout") from exc
        except urllib.error.URLError as exc:
            reason = "timeout" if isinstance(exc.reason, TimeoutError) else "transport-error"
            raise MoveModelError(f"model request failed: {exc}", reason=reason) from exc
        except (OSError, ValueError) as exc:
            raise MoveModelError(f"model request failed: {exc}", reason="transport-error") from exc


def resolve_api_base(cli_value: str | None = None) -> str | None:
    """CLI value, then the documented environment variables."""
    return cli_value or os.environ.get("UGA_API_BASE") or os.environ.get("OPENAI_BASE_URL")


def resolve_model_name(cli_value: str | None = None) -> str | None:
    """CLI value, then the documented environment variables."""
    return cli_value or os.environ.get("UGA_MODEL") or os.environ.get("OPENAI_MODEL")


def resolve_api_key(cli_value: str | None = None, api_base: str | None = None) -> str | None:
    """CLI key first, then generic keys, then Gemini keys for Google's host.

    ``UGA_LLM_API_KEY`` is the preferred name; ``UGA_API_KEY`` stays as the
    legacy alias. ``GEMINI_API_KEY``/``GOOGLE_API_KEY`` are read only when
    the API base actually targets ``generativelanguage.googleapis.com``.
    """
    key = (
        cli_value
        or os.environ.get("UGA_LLM_API_KEY")
        or os.environ.get("UGA_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
    )
    if key:
        return key
    host = (urlsplit(api_base).hostname or "").lower() if api_base else ""
    if host == "generativelanguage.googleapis.com":
        return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    return None


def _board_text(board: dict[str, str]) -> str:
    rows = []
    for rank in range(8, 0, -1):
        cells = []
        for file in "abcdefgh":
            piece = board.get(f"{file}{rank}")
            if piece is None:
                cells.append(".")
            else:
                cells.append(piece[1] if piece[0] == "w" else piece[1].lower())
        rows.append(f"{rank} " + " ".join(cells))
    rows.append("  a b c d e f g h")
    return "\n".join(rows)


def build_prompt(state: ChessState) -> str:
    side = "White" if state.turn == "w" else "Black"
    return (
        f"Choose one legal chess move for {side}.\n"
        f"FEN: {state.fen}\n"
        f"Board:\n{_board_text(dict(state.board))}\n"
        f"Legal moves (UCI): {', '.join(state.legal_moves)}\n"
        "Reply with exactly one UCI move from the legal list."
    )


def chess_context(obs: Observation) -> PlanContext:
    """Turn a chess observation into planner candidates."""
    state = ChessState.from_dom(obs.dom_state)
    return PlanContext(
        candidates=state.legal_moves,
        prompt=build_prompt(state),
        metadata={
            "fen": state.fen,
            "turn": state.turn,
            "status": state.status,
            "board": dict(state.board),
        },
    )


def chess_encoder(obs: Observation, token: str) -> ClickSequence:
    """Encode a chosen UCI move as the bridge's two-click sequence."""
    return click_sequence_for_move(ChessState.from_dom(obs.dom_state), token)


def chess_fallback(context: PlanContext, rng: random.Random) -> str:
    """Deterministic-ish material/centre heuristic with a seeded tie-break."""
    board = dict(context.metadata.get("board") or {})
    best_token = context.candidates[0]
    best_score = float("-inf")
    for move in context.candidates:
        score = rng.random() * 0.01
        target = board.get(move[2:4])
        if target is not None:
            score += 10.0 * PIECE_VALUES[target[1]]
        if len(move) > 4:
            score += 8.0
        file = "abcdefgh".index(move[2])
        rank = int(move[3]) - 1
        score += 0.2 * (3.5 - abs(file - 3.5)) + 0.2 * (3.5 - abs(rank - 3.5))
        if score > best_score:
            best_score, best_token = score, move
    return best_token


def extract_uci(text: str | None, candidates: tuple[str, ...]) -> str | None:
    """Pull the first legal UCI move out of free-form model text."""
    if not isinstance(text, str):
        return None
    normalized = text.strip().lower()
    normalized = re.sub(r"([a-h][1-8])-([a-h][1-8])", r"\1\2", normalized)
    tokens = _UCI_RE.findall(normalized)
    for token in tokens:
        if token in candidates:
            return token
    for token in tokens:  # tolerate a missing promotion suffix
        matches = [candidate for candidate in candidates if candidate[:4] == token[:4]]
        if matches:
            return matches[0]
    return None


@dataclass(frozen=True)
class OpenAICompatibleMoveModel:
    """Stdlib ``urllib`` client for an OpenAI-compatible chat endpoint.

    Activated only when the caller supplies a base URL and model name;
    the default demo never constructs it and needs no API key.
    """

    api_base: str
    model: str
    api_key: str | None = None
    timeout_s: float = DEFAULT_TIMEOUT_S
    temperature: float = 0.4

    def __post_init__(self) -> None:
        if not self.api_base or not isinstance(self.api_base, str):
            raise ValueError("api_base must be a non-empty string")
        if not self.model or not isinstance(self.model, str):
            raise ValueError("model must be a non-empty string")
        if self.timeout_s <= 0:
            raise ValueError(f"timeout_s must be positive, got {self.timeout_s!r}")
        if not math.isfinite(float(self.temperature)) or not 0.0 <= float(self.temperature) <= 2.0:
            raise ValueError(f"temperature must be in [0, 2], got {self.temperature!r}")

    def propose(self, prompt: str, candidates: tuple[str, ...], attempt: int) -> str | None:
        retry = (
            ""
            if attempt == 0
            else (
                f"\nAttempt {attempt + 1}: the previous answer was not legal; "
                "pick a different move from the list."
            )
        )
        content = self._chat(prompt + retry)
        if not content.strip():
            raise MoveModelError("model returned empty content", reason="empty-length")
        token = extract_uci(content, candidates)
        if token is None:
            raise MoveModelError("model reply had no legal UCI move", reason="parse-fail")
        return token

    def _chat(self, prompt: str) -> str:
        url = self.api_base.rstrip("/") + "/chat/completions"
        body = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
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
        payload: Any = post_chat_completion(request, self.timeout_s)
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise MoveModelError("model response has no choices[0].message.content") from exc
        return content or ""


def build_move_model(
    api_base: str | None,
    model: str | None,
    api_key: str | None = None,
    timeout_s: float = 30.0,
    temperature: float = 0.4,
) -> OpenAICompatibleMoveModel | None:
    """Construct the model adapter only when both base URL and model are set."""
    if not api_base and not model:
        return None
    if not api_base or not model:
        raise ValueError("api_base and model must be set together")
    return OpenAICompatibleMoveModel(api_base, model, api_key, timeout_s, temperature)


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive int, got {value!r}")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Play the local browser chess page with the Tier 1 slow planner."
    )
    parser.add_argument("--html", default=str(DEFAULT_CHESS_HTML), help="chess page to open")
    parser.add_argument("--opponent", default="greedy", choices=("greedy", "random", "none"))
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--plies", type=_positive_int, default=40, help="maximum agent decisions before stopping"
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=2,
        help="illegal model moves retried before the heuristic",
    )
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    parser.add_argument("--channel", default=None, help="browser channel, e.g. msedge or chrome")
    parser.add_argument("--executable-path", default=None, help="explicit browser executable")
    parser.add_argument(
        "--settle-timeout-ms",
        type=int,
        default=0,
        help="poll the DOM this long after a rejected-looking move",
    )
    parser.add_argument("--api-base", default=None, help="OpenAI-compatible base URL")
    parser.add_argument("--model", default=None, help="chat model name")
    parser.add_argument("--api-key", default=None, help="API key (or use an env var)")
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="model request timeout (s)"
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.4,
        help="model sampling temperature in [0, 2] (default 0.4)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    api_base = resolve_api_base(args.api_base)
    model_name = resolve_model_name(args.model)
    api_key = resolve_api_key(args.api_key, api_base)

    try:
        model = build_move_model(api_base, model_name, api_key, args.timeout, args.temperature)
    except ValueError as exc:
        print(f"model configuration error: {exc}", file=sys.stderr)
        return 2

    if model:
        print(f"model: {model.model} @ {urlsplit(model.api_base).netloc or model.api_base}")
    else:
        print("model: offline heuristic")

    env = ChessBrowserEnv(
        html_path=args.html,
        opponent=args.opponent,
        seed=args.seed,
        headless=not args.headed,
        channel=args.channel,
        executable_path=args.executable_path,
        max_plies=args.plies,
        settle_timeout_ms=args.settle_timeout_ms,
    )
    agent = SlowPlannerAgent(
        planner=chess_context,
        encoder=chess_encoder,
        model=model,
        fallback=chess_fallback,
        max_retries=args.max_retries,
        seed=args.seed,
    )
    try:
        obs, info = env.reset()
        print(f"start fen={info['fen']} legal={len(info['legal_moves'])}")
        for decision in range(1, args.plies + 1):
            if not info["legal_moves"]:
                print(f"end no legal moves status={info['status']}")
                break
            action = agent.act(obs)
            trace = agent.last_trace
            obs, reward, terminated, truncated, info = env.step(action)
            print(
                f"{decision:03d} {trace.token} ({trace.source}) "
                f"reward={reward:+.2f} status={info['status']} "
                f"ply={info['ply']} balance={info['material_balance']:+d} fen={info['fen']}"
            )
            if terminated or truncated:
                outcome = "terminated" if terminated else "ply-cap"
                print(
                    f"end {outcome} status={info['status']} winner={info['winner']} ply={info['ply']}"
                )
                break
        else:
            print(f"end decision cap {args.plies}")
    except BrowserUnavailableError as exc:
        print(f"browser unavailable: {exc}", file=sys.stderr)
        return 2
    finally:
        env.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
