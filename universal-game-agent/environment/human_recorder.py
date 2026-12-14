"""Browser-scoped human input recorder for behavioural-cloning demos.

Keys are captured inside the Playwright page (a capture-phase JS listener
plus ``expose_function``), never with an OS-wide hook. Each tick records
the selector-cropped frame the player saw, its monotonic timestamp and the
``KeyAction`` the player produced. Episodes are compressed ``.npz`` files
under a gitignored ``data/bc_demos/`` directory.
"""

from __future__ import annotations

import json
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import numpy as np

from .browser_env import BrowserGameEnv, BrowserStateError, KeyAction, Observation
from .preprocessing import TARGET_SIZE, preprocess_frame_u8

DEFAULT_DEMOS_DIR = Path("data") / "bc_demos"

#: Installed before every navigation. ``held`` catches sustained holds
#: (e.g. ArrowDown soft drop); ``tapped`` catches press+release between two
#: slow ticks, so a fast tap never collapses into NOOP.
CAPTURE_INIT_SCRIPT = r"""(() => {
  if (window.__ugaInput) return;
  const held = [];
  const tapped = [];
  const events = [];
  const push = (type, event) => {
    const key = event.key;
    if (type === "down") {
      if (!held.includes(key)) held.push(key);
      if (!event.repeat) tapped.push(key);
    } else {
      const index = held.indexOf(key);
      if (index >= 0) held.splice(index, 1);
    }
    const record = { type, key, code: event.code, ts: performance.now() };
    events.push(record);
    if (window.__ugaRecordKey) window.__ugaRecordKey(record);
    if (events.length > 5000) events.splice(0, events.length - 1000);
  };
  window.__ugaInput = {
    held: () => held.slice(),
    tapped: () => tapped.slice(),
    drain: () => {
      const snapshot = { held: held.slice(), tapped: tapped.slice(), events: events.splice(0) };
      tapped.length = 0;
      return snapshot;
    },
  };
  window.addEventListener("keydown", (event) => push("down", event), true);
  window.addEventListener("keyup", (event) => push("up", event), true);
  window.addEventListener("blur", () => { held.length = 0; });
})();"""


@dataclass(frozen=True)
class RecordedStep:
    """One sampled frame plus the action the player took while seeing it."""

    frame: np.ndarray  # uint8 (size, size) grayscale
    ts_ms: float
    keys: tuple[str, ...] = ()
    action: int = 0

    def __post_init__(self) -> None:
        if (
            not isinstance(self.frame, np.ndarray)
            or self.frame.ndim != 2
            or self.frame.dtype != np.uint8
            or self.frame.size == 0
        ):
            raise ValueError(f"frame must be a non-empty 2D uint8 array, got {type(self.frame)}")
        if (
            isinstance(self.ts_ms, bool)
            or not isinstance(self.ts_ms, (int, float))
            or self.ts_ms < 0
        ):
            raise ValueError(f"ts_ms must be a non-negative number, got {self.ts_ms!r}")
        keys = tuple(self.keys)
        for key in keys:
            if not isinstance(key, str) or not key:
                raise ValueError(f"keys must be non-empty strings, got {key!r}")
        object.__setattr__(self, "keys", keys)
        if (
            isinstance(self.action, bool)
            or not isinstance(self.action, int)
            or not 0 <= self.action <= 127
        ):
            raise ValueError(f"action must be an int in [0, 127], got {self.action!r}")

    @property
    def key_action(self) -> KeyAction:
        return KeyAction(keys=self.keys)


@dataclass(frozen=True)
class Episode:
    """A loaded demonstration episode."""

    path: Path
    frames: np.ndarray  # uint8 (T, size, size)
    actions: np.ndarray  # int64 (T,)
    keys: tuple[tuple[str, ...], ...]
    ts_ms: np.ndarray  # float64 (T,)
    meta: dict

    @property
    def length(self) -> int:
        return int(self.frames.shape[0])


def save_episode(path: str | Path, steps: Sequence[RecordedStep], meta: dict | None = None) -> Path:
    """Write steps as one compressed episode file; returns the path."""
    if not steps:
        raise ValueError("cannot save an empty episode")
    path = Path(path)
    for index, step in enumerate(steps):
        if not isinstance(step, RecordedStep):
            raise ValueError(f"steps[{index}] must be a RecordedStep, got {type(step)}")
    sizes = {step.frame.shape for step in steps}
    if len(sizes) != 1:
        raise ValueError(f"all frames must share one shape, got {sorted(sizes)}")
    frames = np.stack([step.frame for step in steps]).astype(np.uint8)
    actions = np.array([step.action for step in steps], dtype=np.int8)
    keys = np.array([json.dumps(list(step.keys)) for step in steps], dtype=np.str_)
    ts_ms = np.array([float(step.ts_ms) for step in steps], dtype=np.float64)
    payload = dict(meta or {})
    payload.setdefault("steps", len(steps))
    payload.setdefault("frame_shape", list(frames.shape[1:]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        np.savez_compressed(
            handle,
            frames=frames,
            actions=actions,
            keys=keys,
            ts_ms=ts_ms,
            meta=np.array(json.dumps(payload, sort_keys=True)),
        )
    return path


def load_episodes(directory: str | Path, size: int | None = None) -> list[Episode]:
    """Load and validate every ``.npz`` episode in a directory."""
    directory = Path(directory)
    if not directory.is_dir():
        raise FileNotFoundError(f"demo directory not found: {directory}")
    episodes: list[Episode] = []
    for path in sorted(directory.glob("*.npz")):
        if path.name.startswith("."):
            continue
        with np.load(path, allow_pickle=False) as data:
            missing = {"frames", "actions", "keys", "ts_ms", "meta"} - set(data.files)
            if missing:
                raise ValueError(f"{path.name}: missing arrays {sorted(missing)}")
            frames = data["frames"]
            actions = data["actions"]
            keys = data["keys"]
            ts_ms = data["ts_ms"]
            meta = json.loads(str(data["meta"].item()))
        if frames.ndim != 3 or frames.dtype != np.uint8 or frames.shape[0] == 0:
            raise ValueError(f"{path.name}: frames must be non-empty uint8 (T, H, W)")
        if frames.shape[1] != frames.shape[2]:
            raise ValueError(f"{path.name}: frames must be square, got {frames.shape[1:]}")
        if size is not None and frames.shape[1] != size:
            raise ValueError(f"{path.name}: expected {size}x{size} frames, got {frames.shape[1:]}")
        length = frames.shape[0]
        for name, array in (("actions", actions), ("keys", keys), ("ts_ms", ts_ms)):
            if array.shape != (length,):
                raise ValueError(
                    f"{path.name}: {name} must have shape ({length},), got {array.shape}"
                )
        action_values = actions.astype(np.int64)
        if action_values.min() < 0:
            raise ValueError(f"{path.name}: actions must be non-negative")
        parsed_keys = tuple(tuple(json.loads(str(value))) for value in keys)
        episodes.append(
            Episode(
                path=path,
                frames=frames,
                actions=action_values,
                keys=parsed_keys,
                ts_ms=ts_ms.astype(np.float64),
                meta=meta,
            )
        )
    return episodes


class HumanRecorder:
    """Record ``(frame, ts_ms, KeyAction)`` steps from a live browser page."""

    def __init__(
        self,
        env: BrowserGameEnv,
        *,
        out_dir: str | Path = DEFAULT_DEMOS_DIR,
        tick_ms: int = 50,
        size: int = TARGET_SIZE,
        action_mapper: Callable[[tuple[str, ...]], int] | None = None,
        action_names: Sequence[str] = (),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not isinstance(env, BrowserGameEnv):
            raise ValueError("env must be a BrowserGameEnv")
        if not env.capture_pixels:
            raise ValueError("HumanRecorder needs pixel capture enabled")
        if isinstance(tick_ms, bool) or not isinstance(tick_ms, int) or tick_ms <= 0:
            raise ValueError(f"tick_ms must be a positive int, got {tick_ms!r}")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"size must be a positive int, got {size!r}")
        if action_mapper is not None and not callable(action_mapper):
            raise ValueError("action_mapper must be callable or None")
        self.env = env
        self.out_dir = Path(out_dir)
        self.tick_ms = tick_ms
        self.size = size
        self.action_mapper = action_mapper or (lambda keys: 0)
        self.action_names = tuple(action_names)
        self._clock = clock
        self._sleep = sleep
        self._events: deque = deque(maxlen=10000)
        self._steps: list[RecordedStep] = []
        self._frame: np.ndarray | None = None
        self._frame_ts: float = 0.0
        self._started_at: str | None = None
        self._running = False

    @property
    def steps(self) -> tuple[RecordedStep, ...]:
        return tuple(self._steps)

    @property
    def running(self) -> bool:
        return self._running

    def _on_key_event(self, record) -> None:
        if isinstance(record, dict):
            self._events.append(record)

    def start(self) -> Observation:
        """Install browser-scoped capture and record the initial frame."""
        driver = self.env.driver
        driver.expose_function("__ugaRecordKey", self._on_key_event)
        driver.add_init_script(CAPTURE_INIT_SCRIPT)
        obs = self.env.reset()
        installed = driver.evaluate("() => Boolean(window.__ugaInput)")
        if not installed:
            raise BrowserStateError("key capture script did not install in the page")
        if obs.frame is None:
            raise BrowserStateError("HumanRecorder needs a captured frame")
        self._frame = obs.frame
        self._frame_ts = obs.ts_ms
        self._steps = []
        self._events.clear()
        self._started_at = datetime.now(timezone.utc).isoformat()
        self._running = True
        return obs

    def tick(self) -> RecordedStep:
        """Sample one frame/action pair, then advance to the next frame."""
        if not self._running or self._frame is None:
            raise RuntimeError("start() before tick()")
        drained = self.env.driver.evaluate(
            "() => (window.__ugaInput ? window.__ugaInput.drain() : null)"
        )
        if not isinstance(drained, dict):
            raise BrowserStateError("key capture script is not installed")
        tapped = [key for key in drained.get("tapped", []) if isinstance(key, str)]
        held = [key for key in drained.get("held", []) if isinstance(key, str)]
        keys = tuple(tapped + [key for key in held if key not in tapped])
        action = int(self.action_mapper(keys))
        step = RecordedStep(
            frame=preprocess_frame_u8(self._frame, self.size),
            ts_ms=self._frame_ts,
            keys=keys,
            action=action,
        )
        self._steps.append(step)
        obs = self.env.observe()
        if obs.frame is None:
            raise BrowserStateError("HumanRecorder needs a captured frame")
        self._frame = obs.frame
        self._frame_ts = obs.ts_ms
        return step

    def run(
        self,
        *,
        steps: int | None = None,
        duration_s: float | None = None,
        stop_when: Callable[[HumanRecorder], bool] | None = None,
    ) -> int:
        """Tick until a step cap, a duration or ``stop_when`` fires."""
        if steps is None and duration_s is None and stop_when is None:
            raise ValueError("give steps, duration_s or stop_when")
        if steps is not None and steps <= 0:
            raise ValueError(f"steps must be positive, got {steps!r}")
        if duration_s is not None and duration_s <= 0:
            raise ValueError(f"duration_s must be positive, got {duration_s!r}")
        started = self._clock()
        count = 0
        while True:
            if steps is not None and count >= steps:
                break
            if duration_s is not None and self._clock() - started >= duration_s:
                break
            if stop_when is not None and stop_when(self):
                break
            self._sleep(self.tick_ms / 1000.0)
            self.tick()
            count += 1
        return count

    def save(self, path: str | Path | None = None) -> Path:
        if not self._steps:
            raise ValueError("no steps recorded")
        if path is None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            path = self.out_dir / f"episode-{stamp}-{time.time_ns() % 1_000_000:06d}.npz"
        meta = {
            "url": self.env.url,
            "selector": self.env.selector,
            "viewport": list(self.env.viewport),
            "size": self.size,
            "tick_ms": self.tick_ms,
            "action_names": list(self.action_names),
            "started_at": self._started_at,
        }
        return save_episode(path, self._steps, meta)

    def stop(self, path: str | Path | None = None) -> Path:
        """Finish the episode, save it and clear the buffer."""
        if not self._running:
            raise RuntimeError("start() before stop()")
        saved = self.save(path)
        self._running = False
        self._steps = []
        return saved

    def key_events(self) -> tuple[dict, ...]:
        """Raw browser-side key events seen since start (oldest first)."""
        return tuple(self._events)

    def episodes_dir_entries(self) -> Iterable[Path]:
        return sorted(self.out_dir.glob("*.npz")) if self.out_dir.is_dir() else ()


def build_parser():
    import argparse

    parser = argparse.ArgumentParser(
        description="Record human Tetris demonstrations for behavioral cloning."
    )
    parser.add_argument("--html", default=None, help="tetris page (default: games/web/tetris.html)")
    parser.add_argument("--out", default=str(DEFAULT_DEMOS_DIR), help="episode output directory")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--tick-ms", type=int, default=50)
    parser.add_argument("--steps", type=int, default=400)
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    parser.add_argument("--channel", default=None, help="browser channel, e.g. msedge")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Record a short Tetris demo; play in the browser window."""
    from .browser_tetris import (
        ACTION_NAMES,
        DEFAULT_TETRIS_HTML,
        TetrisBrowserEnv,
        tetris_action_index,
    )
    from .browser_env import BrowserUnavailableError

    args = build_parser().parse_args(argv)
    html = args.html or str(DEFAULT_TETRIS_HTML)
    env = TetrisBrowserEnv(
        html_path=html, seed=args.seed, paused=False, headless=not args.headed, channel=args.channel
    )
    recorder = HumanRecorder(
        env.bridge,
        out_dir=args.out,
        tick_ms=args.tick_ms,
        action_mapper=tetris_action_index,
        action_names=ACTION_NAMES,
    )
    try:
        recorder.start()
        print(f"recording {args.seconds:.1f}s / {args.steps} ticks - play in the browser")
        count = recorder.run(steps=args.steps, duration_s=args.seconds)
        saved = recorder.stop()
        print(f"saved {saved} ({count} steps)")
    except BrowserUnavailableError as exc:
        print(f"browser unavailable: {exc}")
        return 2
    finally:
        env.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
