"""Breakout on the shared browser bridge.

The page (``games/web/breakout.html``) owns the game; this adapter owns the
three-action space, the DOM HUD parsing, the decision-locked physics stepping
and a Gymnasium-like step result. Agents above it only see
:class:`~environment.browser_env.Observation` and
:class:`~environment.browser_env.KeyAction`, never Playwright.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .browser_env import BrowserGameEnv, KeyAction, Observation

PRODUCT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BREAKOUT_HTML = PRODUCT_ROOT / "games" / "web" / "breakout.html"

ACTION_NAMES = ("NOOP", "LEFT", "RIGHT")
ACTION_KEYS: tuple[tuple[str, ...], ...] = ((), ("ArrowLeft",), ("ArrowRight",))
NOOP_ACTION = 0
_KEY_TO_ACTION = {"ArrowLeft": 1, "ArrowRight": 2}
#: One decision advances the page by this many fixed physics ticks, the same
#: number the Python mirror (``training.breakout_mirror``) uses.
TICKS_PER_DECISION = 4

BREAKOUT_DOM_EXTRACTOR = """() => {
  const read = (id, attr, fallback) => {
    const el = document.getElementById(id);
    return el && el.dataset[attr] !== undefined ? el.dataset[attr] : fallback;
  };
  return {
    score: Number(read("score", "score", "0")),
    lives: Number(read("lives", "lives", "3")),
    bricks: Number(read("bricks", "bricks", "40")),
    done: read("done", "done", "false") === "true",
  };
}"""


def breakout_key_action(index: int) -> KeyAction:
    """Discrete Breakout action index -> bridge ``KeyAction``."""
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(ACTION_KEYS):
        raise ValueError(f"action index must be an int in [0, {len(ACTION_KEYS)}), got {index!r}")
    return KeyAction(keys=ACTION_KEYS[index])


def breakout_action_index(keys: KeyAction | tuple[str, ...]) -> int:
    """Map observed key names to one discrete action; the last recognized wins."""
    names = keys.keys if isinstance(keys, KeyAction) else tuple(keys)
    index = NOOP_ACTION
    for name in names:
        index = _KEY_TO_ACTION.get(name, index)
    return index


@dataclass(frozen=True)
class BreakoutState:
    """The HUD state the page mirrors in the DOM."""

    score: int
    lives: int
    bricks: int
    done: bool

    def __post_init__(self) -> None:
        for name in ("score", "lives", "bricks"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative int, got {value!r}")
        if not isinstance(self.done, bool):
            raise ValueError(f"done must be a bool, got {self.done!r}")

    @classmethod
    def from_dom(cls, dom_state) -> BreakoutState:
        if not dom_state:
            raise ValueError(
                f"breakout observation needs a DOM state mapping, got {type(dom_state)}"
            )
        try:
            return cls(
                score=int(dom_state["score"]),
                lives=int(dom_state["lives"]),
                bricks=int(dom_state["bricks"]),
                done=bool(dom_state["done"]),
            )
        except KeyError as exc:
            raise ValueError(f"breakout DOM state is missing {exc.args[0]!r}") from exc


class BreakoutBrowserEnv:
    """The local Breakout page as a step-able browser environment."""

    def __init__(
        self,
        html_path: str | Path | None = None,
        *,
        url: str | None = None,
        seed: int = 0,
        paused: bool = True,
        viewport: tuple[int, int] = (460, 260),
        selector: str = "#board",
        headless: bool = True,
        channel: str | None = None,
        executable_path: str | None = None,
        driver=None,
        max_decisions: int = 2000,
        ticks_per_decision: int = TICKS_PER_DECISION,
        bridge: BrowserGameEnv | None = None,
    ):
        if max_decisions <= 0:
            raise ValueError(f"max_decisions must be positive, got {max_decisions!r}")
        if ticks_per_decision <= 0:
            raise ValueError(f"ticks_per_decision must be positive, got {ticks_per_decision!r}")
        if bridge is None:
            if url is None:
                path = Path(html_path) if html_path is not None else DEFAULT_BREAKOUT_HTML
                query = [f"seed={int(seed)}"]
                if paused:
                    query.append("paused=1")
                url = f"{path.resolve().as_uri()}?{'&'.join(query)}"
            bridge = BrowserGameEnv(
                url,
                viewport=viewport,
                selector=selector,
                capture_pixels=True,
                capture_dom=True,
                dom_extractor=BREAKOUT_DOM_EXTRACTOR,
                headless=headless,
                channel=channel,
                executable_path=executable_path,
                driver=driver,
            )
        self.bridge = bridge
        self.seed = seed
        self.paused = paused
        self.max_decisions = max_decisions
        self.ticks_per_decision = ticks_per_decision
        self._state: BreakoutState | None = None
        self._decisions = 0

    @property
    def state(self) -> BreakoutState:
        if self._state is None:
            raise RuntimeError("reset() before reading state")
        return self._state

    def reset(self, *, seed: int | None = None) -> tuple[Observation, dict]:
        obs = self.bridge.reset(seed=seed)
        state = BreakoutState.from_dom(obs.dom_state)
        self._state = state
        self._decisions = 0
        return obs, self._info(state)

    def _info(self, state: BreakoutState) -> dict:
        return {
            "score": state.score,
            "lives": state.lives,
            "bricks": state.bricks,
            "done": state.done,
        }

    def page_state(self) -> dict:
        """The page's own clean state (ball, paddle, brick grid, HUD)."""
        return self.bridge.driver.evaluate("() => window.__uga.state()")

    def advance(self, ticks: int = TICKS_PER_DECISION) -> dict:
        """Advance the page's fixed-step physics while paused."""
        if isinstance(ticks, bool) or not isinstance(ticks, int) or ticks <= 0:
            raise ValueError(f"ticks must be a positive int, got {ticks!r}")
        return self.bridge.driver.evaluate(f"() => window.__uga.step({ticks})")

    def step(self, action: int) -> tuple[Observation, float, bool, bool, dict]:
        key_action = breakout_key_action(action)
        before = self.state
        if self.paused:
            # One screenshot per decision: press the key, run exactly the
            # mirror's tick count, then read pixels and HUD once.
            self.bridge.execute(key_action)
            self.bridge.driver.evaluate(f"() => window.__uga.step({self.ticks_per_decision})")
            obs = self.bridge.observe()
        else:
            # Real time: the page's clock advances physics between screenshots.
            obs = self.bridge.step(key_action)
        state = BreakoutState.from_dom(obs.dom_state)
        reward = float(before.bricks - state.bricks) + float(state.lives - before.lives)
        self._decisions += 1
        terminated = state.done
        truncated = not terminated and self._decisions >= self.max_decisions
        self._state = state
        info = self._info(state)
        info["action"] = action
        info["keys"] = key_action.keys
        return obs, reward, terminated, truncated, info

    def observe(self) -> Observation:
        return self.bridge.observe()

    def close(self) -> None:
        self.bridge.close()

    def __enter__(self) -> BreakoutBrowserEnv:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
