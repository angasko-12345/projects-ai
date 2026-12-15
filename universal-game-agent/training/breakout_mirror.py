"""Exact Python mirror of ``games/web/breakout.html``.

The page is the authority for the game; this module re-implements its integer
physics and canvas drawing so a pixel policy can be trained without a browser.
``tests/test_breakout_live.py`` is the parity proof: it drives the real page in
Edge and asserts the mirror frames are array-equal.

Rules mirrored from the page: a fixed-step tick with an integer ball velocity,
paddle bounce angle from the hit offset (never a straight vertical return),
brick removal with the smaller-penetration axis flip, one life lost per miss,
and a win when every brick is gone. Actions are ``NOOP``, ``LEFT``, ``RIGHT``;
one decision is ``TICKS_PER_DECISION`` physics ticks.
"""

from __future__ import annotations

import numpy as np

from environment.preprocessing import TARGET_SIZE, preprocess_frame_u8

WIDTH = 240
HEIGHT = 180
PADDLE_W = 48
PADDLE_H = 6
PADDLE_Y = 165
PADDLE_STEP = 6
BALL = 8
BRICK_ROWS = 5
BRICK_COLS = 8
BRICK_W = 30
BRICK_H = 10
BRICK_TOP = 20
LIVES = 3
TICKS_PER_DECISION = 4

NOOP, LEFT, RIGHT = 0, 1, 2
ACTION_NAMES = ("NOOP", "LEFT", "RIGHT")
ACTION_KEYS = ((), ("ArrowLeft",), ("ArrowRight",))

BACKGROUND = (10, 12, 17)
PADDLE_COLOR = (232, 236, 243)
BALL_COLOR = (255, 255, 255)
ROW_COLORS = (
    (229, 115, 115),
    (255, 183, 77),
    (255, 213, 79),
    (129, 199, 132),
    (77, 208, 225),
)


class BreakoutGame:
    """The page's rules headless; ``step`` takes action indices 0-2."""

    def __init__(self, seed: int = 0):
        self.seed = int(seed)
        self.reset()

    def reset(self) -> dict:
        s = self.seed & 0xFFFFFFFF
        self.paddle_x = (WIDTH - PADDLE_W) // 2
        self.ball_x = 118 + (s % 5)
        self.ball_y = 150
        self.vx = 1 if s % 2 == 0 else -1
        self.vy = -2
        self.bricks = [
            [col * BRICK_W, BRICK_TOP + row * BRICK_H, row, True]
            for row in range(BRICK_ROWS)
            for col in range(BRICK_COLS)
        ]
        self.score = 0
        self.lives = LIVES
        self.done = False
        return self.snapshot()

    def bricks_left(self) -> int:
        return sum(1 for brick in self.bricks if brick[3])

    def snapshot(self) -> dict:
        return {
            "seed": self.seed,
            "paddleX": self.paddle_x,
            "ballX": self.ball_x,
            "ballY": self.ball_y,
            "vx": self.vx,
            "vy": self.vy,
            "score": self.score,
            "lives": self.lives,
            "bricks": self.bricks_left(),
            "done": self.done,
            "brickGrid": [1 if brick[3] else 0 for brick in self.bricks],
        }

    def act(self, action: int) -> None:
        action = int(action)
        if action == LEFT:
            self.paddle_x = max(0, self.paddle_x - PADDLE_STEP)
        elif action == RIGHT:
            self.paddle_x = min(WIDTH - PADDLE_W, self.paddle_x + PADDLE_STEP)
        elif action != NOOP:
            raise ValueError(f"unknown action {action!r}")

    def _paddle_bounce(self) -> None:
        offset = (self.ball_x + BALL / 2) - (self.paddle_x + PADDLE_W / 2)
        nxt = int(offset / 8)  # JS Math.trunc
        nxt = max(-3, min(3, nxt))
        if nxt == 0:
            nxt = 1 if offset >= 0 else -1
        self.vx = nxt
        self.vy = -2
        self.ball_y = PADDLE_Y - BALL

    def tick(self) -> None:
        if self.done:
            return
        self.ball_x += self.vx
        self.ball_y += self.vy
        if self.ball_x <= 0:
            self.ball_x = 0
            self.vx = abs(self.vx)
        if self.ball_x + BALL >= WIDTH:
            self.ball_x = WIDTH - BALL
            self.vx = -abs(self.vx)
        if self.ball_y <= 0:
            self.ball_y = 0
            self.vy = abs(self.vy)
        for brick in self.bricks:
            if not brick[3]:
                continue
            bx, by = brick[0], brick[1]
            left = max(self.ball_x, bx)
            right = min(self.ball_x + BALL, bx + BRICK_W)
            top = max(self.ball_y, by)
            bottom = min(self.ball_y + BALL, by + BRICK_H)
            if right <= left or bottom <= top:
                continue
            brick[3] = False
            self.score += 1
            if bottom - top < right - left:
                self.vy = -self.vy
            else:
                self.vx = -self.vx
            break
        if (
            self.vy > 0
            and self.ball_y + BALL >= PADDLE_Y
            and self.ball_y + BALL <= PADDLE_Y + PADDLE_H
            and self.ball_x + BALL > self.paddle_x
            and self.ball_x < self.paddle_x + PADDLE_W
        ):
            self._paddle_bounce()
        if self.ball_y >= HEIGHT:
            self.lives -= 1
            if self.lives <= 0:
                self.done = True
            else:
                self.ball_x = self.paddle_x + PADDLE_W // 2 - BALL // 2
                self.ball_y = PADDLE_Y - BALL - 1
                self.vx = 1 if (self.seed & 0xFFFFFFFF) % 2 == 0 else -1
                self.vy = -2
        if self.bricks_left() == 0:
            self.done = True

    def step(self, action: int, ticks: int = TICKS_PER_DECISION) -> dict:
        if ticks <= 0:
            raise ValueError(f"ticks must be positive, got {ticks!r}")
        self.act(action)
        for _ in range(ticks):
            self.tick()
        return self.snapshot()


def _fill(frame: np.ndarray, x: int, y: int, width: int, height: int, color) -> None:
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(WIDTH, x + width), min(HEIGHT, y + height)
    if x1 > x0 and y1 > y0:
        frame[y0:y1, x0:x1] = color


def render_native(game: BreakoutGame) -> np.ndarray:
    """240x180 RGB frame, exactly the page's canvas drawing."""
    frame = np.empty((HEIGHT, WIDTH, 3), dtype=np.uint8)
    frame[:, :] = BACKGROUND
    for bx, by, row, alive in game.bricks:
        if alive:
            _fill(frame, bx + 1, by + 1, BRICK_W - 2, BRICK_H - 2, ROW_COLORS[row])
    _fill(frame, game.paddle_x, PADDLE_Y, PADDLE_W, PADDLE_H, PADDLE_COLOR)
    _fill(frame, game.ball_x, game.ball_y, BALL, BALL, BALL_COLOR)
    return frame


def render_84(game: BreakoutGame, size: int = TARGET_SIZE) -> np.ndarray:
    """The model-ready uint8 grayscale frame, through the shared preprocessing."""
    return preprocess_frame_u8(render_native(game), size)
