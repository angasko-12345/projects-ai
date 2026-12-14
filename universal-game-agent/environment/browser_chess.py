"""Chess on the shared browser bridge.

The page is the authority for chess rules: this adapter reads the standard
``data-square``/``data-piece`` DOM, mirrors FEN and legal moves for
convenience, and turns page state into a Gymnasium-like step result. The
agents above it never touch Playwright.

Reward is White-oriented and shaped for future RL: a small material
delta plus a terminal bonus, and ``-1`` for a click sequence the page
rejected. It is a signal, not a solved chess objective.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from .browser_env import BrowserGameEnv, Click, ClickSequence, Observation

PRODUCT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CHESS_HTML = PRODUCT_ROOT / "games" / "web" / "chess.html"

PIECE_VALUES = {"P": 1, "N": 3, "B": 3, "R": 5, "Q": 9, "K": 0}
STATUSES = ("playing", "checkmate", "stalemate", "draw")
_SQUARE_RE = re.compile(r"^[a-h][1-8]$")
_PIECE_RE = re.compile(r"^[wb][PNBRQK]$")
_UCI_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")

#: Reads the standard square DOM first; the page API only supplies the
#: FEN/legal-move mirror that a chess UI would show a human anyway.
CHESS_DOM_EXTRACTOR = """() => {
  const board = {};
  const els = Array.from(document.querySelectorAll("#board [data-square]"));
  for (const el of els) {
    if (el.dataset.piece) board[el.dataset.square] = el.dataset.piece;
  }
  const boardEl = document.querySelector("#board");
  const boardRect = boardEl ? boardEl.getBoundingClientRect() : null;
  const squares = {};
  if (boardRect) {
    for (const el of els) {
      const rect = el.getBoundingClientRect();
      squares[el.dataset.square] = [
        (rect.left - boardRect.left + rect.width / 2) / boardRect.width,
        (rect.top - boardRect.top + rect.height / 2) / boardRect.height,
      ];
    }
  }
  const api = window.__uga || {};
  return {
    board,
    squares,
    fen: api.fen ? api.fen() : "",
    turn: api.turn ? api.turn() : "w",
    legalMoves: api.legalMoves ? api.legalMoves() : [],
    status: api.status ? api.status() : "playing",
    winner: api.winner ? api.winner() : null,
    ply: api.ply ? api.ply() : 0,
  };
}"""


def material(board: Mapping[str, str], color: str) -> int:
    """Sum of piece values for ``color`` (``"w"`` or ``"b"``)."""
    if color not in ("w", "b"):
        raise ValueError(f"color must be 'w' or 'b', got {color!r}")
    total = 0
    for piece in board.values():
        if piece[0] == color:
            total += PIECE_VALUES[piece[1]]
    return total


def material_balance(board: Mapping[str, str]) -> int:
    """White material minus Black material."""
    return material(board, "w") - material(board, "b")


@dataclass(frozen=True)
class ChessState:
    """One parsed page state. All fields are plain data."""

    board: Mapping[str, str]
    fen: str
    turn: str
    legal_moves: tuple[str, ...]
    status: str
    winner: str | None
    ply: int
    squares: Mapping[str, tuple[float, float]]

    def __post_init__(self) -> None:
        if not isinstance(self.board, Mapping) or not self.board:
            raise ValueError("board must be a non-empty mapping of square -> piece")
        for square, piece in self.board.items():
            if not isinstance(square, str) or not _SQUARE_RE.match(square):
                raise ValueError(f"invalid square {square!r}")
            if not isinstance(piece, str) or not _PIECE_RE.match(piece):
                raise ValueError(f"invalid piece {piece!r} on {square}")
        if not isinstance(self.fen, str) or not self.fen.strip():
            raise ValueError("fen must be a non-empty string")
        if self.turn not in ("w", "b"):
            raise ValueError(f"turn must be 'w' or 'b', got {self.turn!r}")
        moves = tuple(self.legal_moves)
        for move in moves:
            if not isinstance(move, str) or not _UCI_RE.match(move):
                raise ValueError(f"invalid UCI move {move!r}")
        object.__setattr__(self, "legal_moves", moves)
        if self.status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}, got {self.status!r}")
        if self.winner not in (None, "w", "b"):
            raise ValueError(f"winner must be None, 'w' or 'b', got {self.winner!r}")
        if isinstance(self.ply, bool) or not isinstance(self.ply, int) or self.ply < 0:
            raise ValueError(f"ply must be a non-negative int, got {self.ply!r}")
        if not isinstance(self.squares, Mapping):
            raise ValueError("squares must be a mapping of square -> (x, y)")
        for square, center in self.squares.items():
            if not isinstance(square, str) or not _SQUARE_RE.match(square):
                raise ValueError(f"invalid square centre key {square!r}")
            if (
                not isinstance(center, (tuple, list))
                or len(center) != 2
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in center)
            ):
                raise ValueError(
                    f"square centre for {square!r} must be two numbers, got {center!r}"
                )

    @classmethod
    def from_dom(cls, dom_state: Mapping | None) -> ChessState:
        """Parse the extractor payload; raises ValueError when it is malformed."""
        if not isinstance(dom_state, Mapping):
            raise ValueError(f"chess observation needs a DOM state mapping, got {type(dom_state)}")
        try:
            return cls(
                board=dict(dom_state["board"]),
                fen=str(dom_state["fen"]),
                turn=str(dom_state["turn"]),
                legal_moves=tuple(dom_state.get("legalMoves") or ()),
                status=str(dom_state.get("status") or "playing"),
                winner=dom_state.get("winner"),
                ply=int(dom_state.get("ply") or 0),
                squares={
                    name: tuple(value) for name, value in (dom_state.get("squares") or {}).items()
                },
            )
        except KeyError as exc:
            raise ValueError(f"chess DOM state is missing {exc.args[0]!r}") from exc

    @property
    def terminal(self) -> bool:
        return self.status in ("checkmate", "stalemate", "draw")


def click_sequence_for_move(state: ChessState, uci: str) -> ClickSequence:
    """Two normalized clicks (source square, target square) for a UCI move."""
    if not isinstance(uci, str) or len(uci) < 4:
        raise ValueError(f"uci move must be at least 4 characters, got {uci!r}")
    source, target = uci[:2], uci[2:4]
    for square in (source, target):
        if square not in state.squares:
            raise ValueError(f"no click centre for square {square!r}")
    return ClickSequence(clicks=(Click(*state.squares[source]), Click(*state.squares[target])))


class ChessBrowserEnv:
    """Chess page as a Gymnasium-like environment over :class:`BrowserGameEnv`."""

    def __init__(
        self,
        html_path: str | Path | None = None,
        *,
        url: str | None = None,
        opponent: str = "greedy",
        seed: int = 0,
        viewport: tuple[int, int] = (480, 520),
        selector: str = "#board",
        headless: bool = True,
        channel: str | None = None,
        executable_path: str | None = None,
        driver=None,
        max_plies: int = 200,
        settle_timeout_ms: int = 0,
        settle_poll_ms: int = 25,
        bridge: BrowserGameEnv | None = None,
    ):
        if max_plies <= 0:
            raise ValueError(f"max_plies must be positive, got {max_plies!r}")
        if settle_timeout_ms < 0 or settle_poll_ms <= 0:
            raise ValueError("settle_timeout_ms must be >= 0 and settle_poll_ms > 0")
        if bridge is None:
            if url is None:
                path = Path(html_path) if html_path is not None else DEFAULT_CHESS_HTML
                url = f"{path.resolve().as_uri()}?opponent={quote(str(opponent))}&seed={int(seed)}"
            bridge = BrowserGameEnv(
                url,
                viewport=viewport,
                selector=selector,
                capture_pixels=True,
                capture_dom=True,
                dom_extractor=CHESS_DOM_EXTRACTOR,
                headless=headless,
                channel=channel,
                executable_path=executable_path,
                driver=driver,
            )
        self.bridge = bridge
        self.opponent = opponent
        self.seed = seed
        self.max_plies = max_plies
        self.settle_timeout_ms = settle_timeout_ms
        self.settle_poll_ms = settle_poll_ms
        self._state: ChessState | None = None
        self._steps = 0
        self._last_observation: Observation | None = None

    @property
    def state(self) -> ChessState:
        if self._state is None:
            raise RuntimeError("reset() before reading state")
        return self._state

    def _info(self, state: ChessState, accepted: bool) -> dict:
        return {
            "fen": state.fen,
            "turn": state.turn,
            "legal_moves": state.legal_moves,
            "status": state.status,
            "winner": state.winner,
            "ply": state.ply,
            "accepted": accepted,
            "material_balance": material_balance(state.board),
        }

    def reset(self, *, seed: int | None = None) -> tuple[Observation, dict]:
        obs = self.bridge.reset(seed=seed)
        state = ChessState.from_dom(obs.dom_state)
        self._state = state
        self._steps = 0
        self._last_observation = obs
        return obs, self._info(state, accepted=True)

    def _settled_state(
        self, obs: Observation, before: ChessState
    ) -> tuple[Observation, ChessState]:
        state = ChessState.from_dom(obs.dom_state)
        if self.settle_timeout_ms <= 0 or state.fen != before.fen:
            return obs, state
        deadline = time.monotonic() + self.settle_timeout_ms / 1000.0
        while time.monotonic() < deadline:
            time.sleep(self.settle_poll_ms / 1000.0)
            obs = self.bridge.observe()
            state = ChessState.from_dom(obs.dom_state)
            if state.fen != before.fen:
                break
        return obs, state

    def step(self, action) -> tuple[Observation, float, bool, bool, dict]:
        before = self.state
        obs = self.bridge.step(action)
        obs, state = self._settled_state(obs, before)
        accepted = state.fen != before.fen
        reward = self._reward(before, state, accepted)
        terminated = state.terminal
        self._steps += 1
        truncated = not terminated and self._steps >= self.max_plies
        self._state = state
        self._last_observation = obs
        info = self._info(state, accepted)
        info["reward"] = reward
        return obs, reward, terminated, truncated, info

    def _reward(self, before: ChessState, after: ChessState, accepted: bool) -> float:
        if not accepted:
            return -1.0
        reward = 0.1 * (material_balance(after.board) - material_balance(before.board))
        if after.status == "checkmate":
            reward += 10.0 if after.winner == "w" else -10.0
        return reward

    def click_move(self, uci: str) -> ClickSequence:
        return click_sequence_for_move(self.state, uci)

    def observe(self) -> Observation:
        return self.bridge.observe()

    def close(self) -> None:
        self.bridge.close()

    def __enter__(self) -> ChessBrowserEnv:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
