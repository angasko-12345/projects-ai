"""Tetris on the shared browser bridge.

The page owns the game; this adapter owns the Tetris action space, the
``data-*`` HUD parsing and a Gymnasium-like step result. Agents above it
only see :class:`~environment.browser_env.Observation` and
:class:`~environment.browser_env.KeyAction`, never Playwright.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .browser_env import BrowserGameEnv, KeyAction, Observation

PRODUCT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TETRIS_HTML = PRODUCT_ROOT / "games" / "web" / "tetris.html"

ACTION_NAMES = ("NOOP", "LEFT", "RIGHT", "ROTATE_CW", "ROTATE_CCW", "SOFT_DROP", "HARD_DROP")
ACTION_KEYS: tuple[tuple[str, ...], ...] = (
    (),
    ("ArrowLeft",),
    ("ArrowRight",),
    ("ArrowUp",),
    ("z",),
    ("ArrowDown",),
    (" ",),
)
ACTIONS = tuple(KeyAction(keys=keys) for keys in ACTION_KEYS)
NOOP_ACTION = 0
_KEY_TO_ACTION = {
    "ArrowLeft": 1,
    "ArrowRight": 2,
    "ArrowUp": 3,
    "z": 4,
    "Z": 4,
    "ArrowDown": 5,
    " ": 6,
    "Space": 6,
}

TETRIS_DOM_EXTRACTOR = """() => {
  const read = (id, attr, fallback) => {
    const el = document.getElementById(id);
    return el && el.dataset[attr] !== undefined ? el.dataset[attr] : fallback;
  };
  const over = document.getElementById("game-over");
  const canvas = document.getElementById("board");
  return {
    score: Number(read("score", "score", "0")),
    lines: Number(read("lines", "lines", "0")),
    level: Number(read("level", "level", "1")),
    gameOver: over ? over.dataset.gameOver === "true" : false,
    canvas: canvas ? {width: canvas.width, height: canvas.height} : null,
  };
}"""


def tetris_key_action(index: int) -> KeyAction:
    """Discrete Tetris action index -> bridge ``KeyAction``."""
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(ACTIONS):
        raise ValueError(f"action index must be an int in [0, {len(ACTIONS)}), got {index!r}")
    return ACTIONS[index]


def tetris_action_index(keys: KeyAction | Iterable[str]) -> int:
    """Map observed key names to one discrete action; the last recognized wins."""
    names = keys.keys if isinstance(keys, KeyAction) else tuple(keys)
    index = NOOP_ACTION
    for name in names:
        index = _KEY_TO_ACTION.get(name, index)
    return index


@dataclass(frozen=True)
class TetrisState:
    """The HUD state the page mirrors in the DOM."""

    score: int
    lines: int
    level: int
    game_over: bool

    def __post_init__(self) -> None:
        for name in ("score", "lines", "level"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int, got {value!r}")
        if not isinstance(self.game_over, bool):
            raise ValueError(f"game_over must be a bool, got {self.game_over!r}")

    @classmethod
    def from_dom(cls, dom_state) -> TetrisState:
        if not dom_state:
            raise ValueError(f"tetris observation needs a DOM state mapping, got {type(dom_state)}")
        try:
            return cls(
                score=int(dom_state["score"]),
                lines=int(dom_state["lines"]),
                level=int(dom_state["level"]),
                game_over=bool(dom_state["gameOver"]),
            )
        except KeyError as exc:
            raise ValueError(f"tetris DOM state is missing {exc.args[0]!r}") from exc


class TetrisBrowserEnv:
    """The local Tetris page as a step-able browser environment."""

    def __init__(
        self,
        html_path: str | Path | None = None,
        *,
        url: str | None = None,
        seed: int = 0,
        bot: bool = False,
        paused: bool = True,
        viewport: tuple[int, int] = (260, 460),
        selector: str = "#board",
        headless: bool = True,
        channel: str | None = None,
        executable_path: str | None = None,
        driver=None,
        max_steps: int = 1000,
        bridge: BrowserGameEnv | None = None,
    ):
        if max_steps <= 0:
            raise ValueError(f"max_steps must be positive, got {max_steps!r}")
        if bridge is None:
            if url is None:
                path = Path(html_path) if html_path is not None else DEFAULT_TETRIS_HTML
                query = [f"seed={int(seed)}"]
                if bot:
                    query.append("bot=demo")
                if paused:
                    query.append("paused=1")
                url = f"{path.resolve().as_uri()}?{'&'.join(query)}"
            bridge = BrowserGameEnv(
                url,
                viewport=viewport,
                selector=selector,
                capture_pixels=True,
                capture_dom=True,
                dom_extractor=TETRIS_DOM_EXTRACTOR,
                headless=headless,
                channel=channel,
                executable_path=executable_path,
                driver=driver,
            )
        self.bridge = bridge
        self.seed = seed
        self.bot = bot
        self.paused = paused
        self.max_steps = max_steps
        self._state: TetrisState | None = None
        self._steps = 0

    @property
    def state(self) -> TetrisState:
        if self._state is None:
            raise RuntimeError("reset() before reading state")
        return self._state

    def reset(self, *, seed: int | None = None) -> tuple[Observation, dict]:
        obs = self.bridge.reset(seed=seed)
        state = TetrisState.from_dom(obs.dom_state)
        self._state = state
        self._steps = 0
        return obs, self._info(state)

    def _info(self, state: TetrisState) -> dict:
        return {
            "score": state.score,
            "lines": state.lines,
            "level": state.level,
            "game_over": state.game_over,
        }

    def step(self, action: int) -> tuple[Observation, float, bool, bool, dict]:
        key_action = tetris_key_action(action)
        before = self.state
        obs = self.bridge.step(key_action)
        state = TetrisState.from_dom(obs.dom_state)
        reward = float(state.score - before.score)
        self._steps += 1
        terminated = state.game_over
        truncated = not terminated and self._steps >= self.max_steps
        self._state = state
        info = self._info(state)
        info["action"] = action
        info["keys"] = key_action.keys
        return obs, reward, terminated, truncated, info

    def advance(self, ticks: int = 1) -> dict:
        """Advance the page's fixed update (gravity) while paused."""
        if isinstance(ticks, bool) or not isinstance(ticks, int) or ticks <= 0:
            raise ValueError(f"ticks must be a positive int, got {ticks!r}")
        return self.bridge.driver.evaluate(f"() => window.__uga.step({ticks})")

    def page_state(self) -> dict:
        """The page's own clean state (board matrix, current piece, HUD)."""
        return self.bridge.driver.evaluate("() => window.__uga.state()")

    def observe(self) -> Observation:
        return self.bridge.observe()

    def close(self) -> None:
        self.bridge.close()

    def __enter__(self) -> TetrisBrowserEnv:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
