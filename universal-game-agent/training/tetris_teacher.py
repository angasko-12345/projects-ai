"""Tetris teacher: an exact Python mirror of the page, a Dellacherie planner
and offline frame generation for behavioural-cloning distillation.

The page (``games/web/tetris.html``) stays the authority for play; this
module mirrors its rules closely enough to plan placements and to render
training frames without a browser. The renderer reproduces the canvas
drawing spec exactly, so a handful of live Edge screenshots can prove
pixel parity while 10k-25k frames are generated offline in seconds.

Nothing here imports Playwright or an agent. The CLI writes standard
``.npz`` episodes through :func:`environment.human_recorder.save_episode`,
so ``training.bc_policy`` consumes teacher data unchanged. ``--dagger-*``
flags relabel states visited by a policy instead of only the expert's.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from environment.browser_tetris import ACTION_KEYS, ACTION_NAMES
from environment.human_recorder import RecordedStep, save_episode
from environment.preprocessing import TARGET_SIZE, preprocess_frame_u8

COLS, ROWS, CELL = 10, 20, 20
NATIVE_HEIGHT, NATIVE_WIDTH = ROWS * CELL, COLS * CELL

NOOP, LEFT, RIGHT, ROTATE_CW, ROTATE_CCW, SOFT_DROP, HARD_DROP = range(7)

#: Mirrors the page's PIECES table, including colour and rotation geometry.
PIECE_SPECS: dict[str, dict] = {
    "I": {"size": 4, "cells": ((0, 1), (1, 1), (2, 1), (3, 1)), "color": (77, 208, 225)},
    "O": {"size": 2, "cells": ((0, 0), (1, 0), (0, 1), (1, 1)), "color": (255, 213, 79)},
    "T": {"size": 3, "cells": ((1, 0), (0, 1), (1, 1), (2, 1)), "color": (186, 104, 200)},
    "S": {"size": 3, "cells": ((1, 0), (2, 0), (0, 1), (1, 1)), "color": (129, 199, 132)},
    "Z": {"size": 3, "cells": ((0, 0), (1, 0), (1, 1), (2, 1)), "color": (229, 115, 115)},
    "J": {"size": 3, "cells": ((0, 0), (0, 1), (1, 1), (2, 1)), "color": (100, 181, 246)},
    "L": {"size": 3, "cells": ((2, 0), (0, 1), (1, 1), (2, 1)), "color": (255, 183, 77)},
}
TYPES = tuple(PIECE_SPECS)
TYPE_INDEX = {name: index + 1 for index, name in enumerate(TYPES)}
COLOR_TABLE: list[tuple[int, int, int] | None] = [None] + [
    PIECE_SPECS[name]["color"] for name in TYPES
]

KICKS = ((0, 0), (-1, 0), (1, 0), (0, -1), (-2, 0), (2, 0))


# -- deterministic RNG (exact mulberry32) ------------------------------------
def _imul(a: int, b: int) -> int:
    return ((a & 0xFFFFFFFF) * (b & 0xFFFFFFFF)) & 0xFFFFFFFF


def mulberry32(seed: int):
    """The page's PRNG, bit for bit, so piece bags can be reproduced."""
    state = int(seed) & 0xFFFFFFFF

    def next_float() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = _imul(state ^ (state >> 15), 1 | state)
        t = ((t + _imul(t ^ (t >> 7), 61 | t)) & 0xFFFFFFFF) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296.0

    return next_float


# -- board and pieces --------------------------------------------------------
def empty_board() -> list[list[int]]:
    return [[0] * COLS for _ in range(ROWS)]


def rotate_cells(cells, size: int, direction: int):
    if direction > 0:
        return tuple((size - 1 - y, x) for x, y in cells)
    return tuple((y, size - 1 - x) for x, y in cells)


def cells_for(piece_type: str, rotation: int = 0):
    cells = PIECE_SPECS[piece_type]["cells"]
    size = PIECE_SPECS[piece_type]["size"]
    for _ in range(rotation % 4):
        cells = rotate_cells(cells, size, 1)
    return cells


@dataclass(frozen=True)
class Piece:
    type: str
    rotation: int
    x: int
    y: int

    def cells(self):
        return cells_for(self.type, self.rotation)

    @property
    def size(self) -> int:
        return PIECE_SPECS[self.type]["size"]


def make_piece(piece_type: str) -> Piece:
    cells = PIECE_SPECS[piece_type]["cells"]
    width = max(x for x, _ in cells) + 1
    return Piece(piece_type, 0, (COLS - width) // 2, -1)


def collides(board, cells, x: int, y: int) -> bool:
    for cx, cy in cells:
        bx, by = x + cx, y + cy
        if bx < 0 or bx >= COLS or by >= ROWS:
            return True
        if by >= 0 and board[by][bx]:
            return True
    return False


def try_move(board, piece: Piece, dx: int, dy: int) -> Piece | None:
    candidate = Piece(piece.type, piece.rotation, piece.x + dx, piece.y + dy)
    if collides(board, candidate.cells(), candidate.x, candidate.y):
        return None
    return candidate


def try_rotate(board, piece: Piece, direction: int) -> Piece | None:
    if piece.type == "O":
        return None
    rotation = (piece.rotation + direction) % 4
    cells = cells_for(piece.type, rotation)
    for kick_x, kick_y in KICKS:
        candidate = Piece(piece.type, rotation, piece.x + kick_x, piece.y + kick_y)
        if not collides(board, cells, candidate.x, candidate.y):
            return candidate
    return None


def clear_lines(board) -> tuple[list[list[int]], int]:
    copy = [row[:] for row in board]
    cleared = 0
    row = ROWS - 1
    while row >= 0:
        if all(copy[row]):
            copy.pop(row)
            copy.insert(0, [0] * COLS)
            cleared += 1
        else:
            row -= 1
    return copy, cleared


def lock_and_clear(board, cells, x: int, y: int):
    """Lock a piece on a copy, return (board_after, cleared_rows, eroded_cells)."""
    placed = [row[:] for row in board]
    for cx, cy in cells:
        bx, by = x + cx, y + cy
        if by >= 0:
            placed[by][bx] = 1
    full = [row for row in range(ROWS) if all(placed[row])]
    eroded = len(full) * sum(1 for cx, cy in cells if y + cy in full)
    cleared_board, cleared = clear_lines(placed)
    return cleared_board, cleared, eroded


def drop_piece(board, cells, x: int, y: int) -> int:
    while not collides(board, cells, x, y + 1):
        y += 1
    return y


# -- game (mirrors games/web/tetris.html) ------------------------------------
class TetrisGame:
    """The page's rules as a headless game; ``apply_action`` takes indices 0-6."""

    def __init__(self, seed: int = 0):
        self.seed = int(seed)
        self.rng = mulberry32(self.seed)
        self.board = empty_board()
        self.bag: list[str] = []
        self.score = 0
        self.lines = 0
        self.level = 1
        self.game_over = False
        self.piece: Piece | None = None
        self.piece_id = 0
        self.spawn()

    def next_type(self) -> str:
        if not self.bag:
            self.bag = list(TYPES)
            for index in range(len(self.bag) - 1, 0, -1):
                swap = int(self.rng() * (index + 1))
                self.bag[index], self.bag[swap] = self.bag[swap], self.bag[index]
        return self.bag.pop()

    def spawn(self) -> None:
        self.piece = make_piece(self.next_type())
        self.piece_id += 1
        if collides(self.board, self.piece.cells(), self.piece.x, self.piece.y):
            self.game_over = True
            self.piece = None

    def move(self, dx: int, dy: int = 0) -> bool:
        if self.piece is None:
            return False
        moved = try_move(self.board, self.piece, dx, dy)
        if moved is None:
            return False
        self.piece = moved
        return True

    def rotate(self, direction: int) -> bool:
        if self.piece is None:
            return False
        rotated = try_rotate(self.board, self.piece, direction)
        if rotated is None:
            return False
        self.piece = rotated
        return True

    def soft_drop(self) -> bool:
        if self.move(0, 1):
            self.score += 1
            return True
        return False

    def hard_drop(self) -> int:
        if self.piece is None:
            return 0
        distance = 0
        while self.move(0, 1):
            distance += 1
        self.score += distance * 2
        self.lock()
        return distance

    def gravity(self) -> None:
        if self.game_over:
            return
        if self.piece is None:
            self.spawn()
        if not self.move(0, 1):
            self.lock()

    def lock(self) -> None:
        if self.piece is None:
            return
        for cx, cy in self.piece.cells():
            x, y = self.piece.x + cx, self.piece.y + cy
            if y >= 0:
                self.board[y][x] = TYPE_INDEX[self.piece.type]
        self.board, cleared = clear_lines(self.board)
        if cleared:
            self.lines += cleared
            self.level = 1 + self.lines // 10
            self.score += [0, 100, 300, 500, 800][cleared] * self.level
        self.spawn()

    def apply_action(self, action: int) -> None:
        action = int(action)
        if action == NOOP:
            return
        if action == LEFT:
            self.move(-1, 0)
        elif action == RIGHT:
            self.move(1, 0)
        elif action == ROTATE_CW:
            self.rotate(1)
        elif action == ROTATE_CCW:
            self.rotate(-1)
        elif action == SOFT_DROP:
            self.soft_drop()
        elif action == HARD_DROP:
            self.hard_drop()
        else:
            raise ValueError(f"unknown action {action!r}")


# -- exact canvas renderer ---------------------------------------------------
_BACKGROUND = (10, 12, 17)
# Canvas stores alpha as 8-bit: 0.04 -> 10/255 and 0.18 -> 46/255.
_GRID_ALPHA = 10 / 255
_CELL_INSET = 1
_HIGHLIGHT_ROWS = 3
_HIGHLIGHT_ALPHA = 46 / 255


def _blend(color, overlay, alpha: float):
    return tuple(
        int(round(channel * (1.0 - alpha) + other * alpha))
        for channel, other in zip(color, overlay, strict=False)
    )


def _make_background() -> np.ndarray:
    frame = np.empty((NATIVE_HEIGHT, NATIVE_WIDTH, 3), dtype=np.uint8)
    frame[:, :] = _BACKGROUND
    for x in range(1, COLS):
        column = frame[:, x * CELL]
        frame[:, x * CELL] = np.round(column * (1 - _GRID_ALPHA) + 255 * _GRID_ALPHA).astype(
            np.uint8
        )
    for y in range(1, ROWS):
        row = frame[y * CELL, :]
        frame[y * CELL, :] = np.round(row * (1 - _GRID_ALPHA) + 255 * _GRID_ALPHA).astype(np.uint8)
    return frame


_BACKGROUND_FRAME = _make_background()


def _draw_cell(frame: np.ndarray, x: int, y: int, color) -> None:
    x0, y0 = x * CELL, y * CELL
    frame[y0 + _CELL_INSET : y0 + CELL - 1, x0 + _CELL_INSET : x0 + CELL - 1] = color
    highlight = _blend(color, (255, 255, 255), _HIGHLIGHT_ALPHA)
    frame[
        y0 + _CELL_INSET : y0 + _CELL_INSET + _HIGHLIGHT_ROWS, x0 + _CELL_INSET : x0 + CELL - 1
    ] = highlight


def render_native(board, piece: Piece | None = None) -> np.ndarray:
    """200x400 RGB canvas, exactly as the page draws it."""
    frame = _BACKGROUND_FRAME.copy()
    for y in range(ROWS):
        for x in range(COLS):
            value = board[y][x]
            if value:
                _draw_cell(frame, x, y, COLOR_TABLE[value])
    if piece is not None:
        color = PIECE_SPECS[piece.type]["color"]
        for cx, cy in piece.cells():
            x, y = piece.x + cx, piece.y + cy
            if y >= 0:
                _draw_cell(frame, x, y, color)
    return frame


def render_84(board, piece: Piece | None = None, size: int = TARGET_SIZE) -> np.ndarray:
    """The model-ready uint8 grayscale frame, through the shared preprocessing."""
    return preprocess_frame_u8(render_native(board, piece), size)


# -- Dellacherie features ----------------------------------------------------
@dataclass(frozen=True)
class Placement:
    rotation: int
    x: int
    y: int
    lines: int
    score: float
    features: dict


def board_features(board) -> dict:
    heights = []
    holes = 0
    for column in range(COLS):
        height = 0
        seen = False
        for row in range(ROWS):
            if board[row][column]:
                if not seen:
                    seen = True
                    height = ROWS - row
            elif seen:
                holes += 1
        heights.append(height)
    aggregate = sum(heights)
    bumpiness = sum(abs(heights[i] - heights[i + 1]) for i in range(COLS - 1))

    row_transitions = 0
    for row in range(ROWS):
        previous = 1
        for column in range(COLS):
            current = 1 if board[row][column] else 0
            if current != previous:
                row_transitions += 1
            previous = current
        if previous != 1:
            row_transitions += 1

    column_transitions = 0
    for column in range(COLS):
        previous = 0
        for row in range(ROWS):
            current = 1 if board[row][column] else 0
            if current != previous:
                column_transitions += 1
            previous = current
        if previous != 1:
            column_transitions += 1

    wells = 0
    for column in range(COLS):
        depth = 0
        for row in range(ROWS):
            if board[row][column]:
                depth = 0
                continue
            left = board[row][column - 1] if column > 0 else 1
            right = board[row][column + 1] if column < COLS - 1 else 1
            if left and right:
                depth += 1
                wells += depth
            else:
                depth = 0
    return {
        "aggregate_height": aggregate,
        "holes": holes,
        "bumpiness": bumpiness,
        "row_transitions": row_transitions,
        "column_transitions": column_transitions,
        "wells": wells,
        "max_height": max(heights) if heights else 0,
    }


def placement_score(features: dict, lines: int, heuristic: str = "dellacherie") -> float:
    if heuristic == "dellacherie":
        return (
            -4.500158825082766 * features["landing_height"]
            + 3.4181268101392694 * features["eroded_piece_cells"]
            - 3.2178882868487753 * features["row_transitions"]
            - 9.348695305445199 * features["column_transitions"]
            - 7.899265427351652 * features["holes"]
            - 3.3855972247263626 * features["wells"]
        )
    if heuristic == "simple":
        return (
            -0.510066 * features["aggregate_height"]
            + 0.760666 * lines
            - 0.356630 * features["holes"]
            - 0.184483 * features["bumpiness"]
        )
    raise ValueError(f"unknown heuristic {heuristic!r}")


def enumerate_placements(board, piece_type: str, heuristic: str = "dellacherie") -> list[Placement]:
    placements = []
    seen = set()
    for rotation in range(4):
        cells = cells_for(piece_type, rotation)
        signature = tuple(sorted(cells))
        for x in range(-3, COLS):
            if collides(board, cells, x, -2):
                continue
            y = drop_piece(board, cells, x, -2)
            key = (signature, x, y)
            if key in seen:
                continue
            seen.add(key)
            after, cleared, eroded = lock_and_clear(board, cells, x, y)
            features = board_features(after)
            features["landing_height"] = ROWS - (y + max(cy for _, cy in cells))
            features["eroded_piece_cells"] = eroded
            score = placement_score(features, cleared, heuristic)
            placements.append(Placement(rotation, x, y, cleared, score, features))
    placements.sort(
        key=lambda placement: (placement.score, placement.lines, -placement.x), reverse=True
    )
    return placements


def best_placement(board, piece_type: str, heuristic: str = "dellacherie") -> Placement:
    placements = enumerate_placements(board, piece_type, heuristic)
    if not placements:
        raise ValueError(f"no legal placement for {piece_type!r}")
    return placements[0]


# -- teacher action plans ----------------------------------------------------
def plan_actions(board, piece: Piece, target: Placement, max_actions: int = 24) -> list[int]:
    """Shortest verified key sequence reaching the target, then HARD_DROP."""
    actions: list[int] = []
    simulated = piece
    clockwise = (target.rotation - simulated.rotation) % 4
    counter = (4 - clockwise) % 4
    direction = 1 if clockwise <= counter else -1
    for _ in range(min(clockwise, counter)):
        rotated = try_rotate(board, simulated, direction)
        if rotated is None:
            break
        simulated = rotated
        actions.append(ROTATE_CW if direction > 0 else ROTATE_CCW)
    while simulated.x < target.x:
        moved = try_move(board, simulated, 1, 0)
        if moved is None:
            break
        simulated = moved
        actions.append(RIGHT)
    while simulated.x > target.x:
        moved = try_move(board, simulated, -1, 0)
        if moved is None:
            break
        simulated = moved
        actions.append(LEFT)
    actions.append(HARD_DROP)
    return actions[:max_actions]


# -- teacher games and frame generation -------------------------------------
def generate_teacher_steps(
    *,
    episodes: int = 40,
    seed: int = 0,
    max_pieces: int = 120,
    gravity_every: int = 8,
    heuristic: str = "dellacherie",
    max_steps: int = 0,
) -> list[list[RecordedStep]]:
    """Complete, contiguous, unshuffled teacher episodes."""
    all_episodes: list[list[RecordedStep]] = []
    for episode in range(episodes):
        game = TetrisGame(seed + episode)
        steps: list[RecordedStep] = []
        plan: list[int] = []
        planned_piece = -1
        gravity_counter = 0
        pieces = 0
        while not game.game_over and pieces < max_pieces:
            if game.piece is None:
                break
            if game.piece_id != planned_piece:
                target = best_placement(game.board, game.piece.type, heuristic)
                plan = plan_actions(game.board, game.piece, target)
                planned_piece = game.piece_id
                pieces += 1
            action = plan.pop(0) if plan else HARD_DROP
            steps.append(
                RecordedStep(
                    frame=render_84(game.board, game.piece),
                    ts_ms=float(len(steps) * 50),
                    keys=ACTION_KEYS[action],
                    action=action,
                )
            )
            game.apply_action(action)
            gravity_counter += 1
            if gravity_every and gravity_counter % gravity_every == 0:
                game.gravity()
            if game.piece_id != planned_piece:
                plan = []
            if max_steps and len(steps) >= max_steps:
                break
        if steps:
            all_episodes.append(steps)
    return all_episodes


def write_teacher_episodes(
    episodes: list[list[RecordedStep]], out_dir: str | Path, meta: dict | None = None
) -> list[Path]:
    out_dir = Path(out_dir)
    paths = []
    for index, steps in enumerate(episodes):
        payload = dict(meta or {})
        payload.update({"episode": index})
        paths.append(save_episode(out_dir / f"teacher-{index:04d}.npz", steps, payload))
    return paths


def generate_dagger_steps(
    policy: Callable[[np.ndarray], int],
    *,
    episodes: int = 20,
    seed: int = 1000,
    max_pieces: int = 120,
    gravity_every: int = 8,
    heuristic: str = "dellacherie",
    epsilon: float = 0.0,
    max_actions: int = 0,
    max_actions_per_piece: int = 12,
    takeover_steps: int = 0,
) -> list[list[RecordedStep]]:
    """Roll out a policy, but label every visited frame with the teacher.

    ``policy`` receives the native 200x400 RGB frame and returns an action
    index. This is DAgger: the training distribution becomes the policy's
    own state distribution, not just the teacher's. ``max_actions`` bounds
    an episode when a policy neither hard-drops nor lets gravity lock.
    """
    if not callable(policy):
        raise ValueError("policy must be callable")
    if not 0.0 <= epsilon <= 1.0:
        raise ValueError(f"epsilon must be in [0, 1], got {epsilon!r}")
    if max_actions_per_piece <= 0:
        raise ValueError(f"max_actions_per_piece must be positive, got {max_actions_per_piece!r}")
    if takeover_steps < 0:
        raise ValueError(f"takeover_steps must be >= 0, got {takeover_steps!r}")
    action_cap = max_actions if max_actions else max_pieces * 40
    rng = random.Random(seed)
    all_episodes: list[list[RecordedStep]] = []
    for episode in range(episodes):
        game = TetrisGame(seed + episode)
        steps: list[RecordedStep] = []
        gravity_counter = 0
        pieces = 0
        piece_actions = 0
        takeover = 0
        while not game.game_over and pieces < max_pieces and len(steps) < action_cap:
            if game.piece is None:
                break
            native = render_native(game.board, game.piece)
            target = best_placement(game.board, game.piece.type, heuristic)
            plan = plan_actions(game.board, game.piece, target)
            teacher_action = plan[0] if plan else HARD_DROP
            steps.append(
                RecordedStep(
                    frame=preprocess_frame_u8(native),
                    ts_ms=float(len(steps) * 50),
                    keys=ACTION_KEYS[teacher_action],
                    action=teacher_action,
                )
            )
            if takeover > 0:
                choice = teacher_action
                takeover -= 1
            elif rng.random() < epsilon:
                choice = teacher_action
            else:
                choice = int(policy(native))
                if choice != teacher_action and takeover_steps:
                    takeover = takeover_steps
            if not 0 <= choice < len(ACTION_KEYS):
                raise ValueError(f"policy returned invalid action {choice!r}")
            before_id = game.piece_id
            piece_actions += 1
            if piece_actions > max_actions_per_piece and choice != HARD_DROP:
                choice = HARD_DROP  # bound a policy that neither drops nor lets gravity lock
            game.apply_action(choice)
            if game.piece_id != before_id:
                pieces += 1
                piece_actions = 0
            gravity_counter += 1
            if gravity_every and gravity_counter % gravity_every == 0:
                game.gravity()
        if steps:
            all_episodes.append(steps)
    return all_episodes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate Tetris teacher frames for BC distillation."
    )
    parser.add_argument("--episodes", type=int, default=40)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-pieces", type=int, default=120)
    parser.add_argument(
        "--gravity-every", type=int, default=8, help="actions per level-1 gravity tick (0 disables)"
    )
    parser.add_argument("--heuristic", choices=("dellacherie", "simple"), default="dellacherie")
    parser.add_argument("--max-steps", type=int, default=0, help="per-episode cap (0 = unlimited)")
    parser.add_argument("--out", default="data/bc_teacher", help="episode directory")
    parser.add_argument("--no-write", action="store_true", help="generate and benchmark only")
    parser.add_argument(
        "--dagger-checkpoint", default=None, help="BC checkpoint to roll out for DAgger labels"
    )
    parser.add_argument("--dagger-episodes", type=int, default=20)
    parser.add_argument(
        "--dagger-takeover",
        type=int,
        default=0,
        help="teacher steps after each policy deviation (0 = pure DAgger)",
    )
    parser.add_argument("--dagger-epsilon", type=float, default=0.0)
    return parser


def _policy_from_checkpoint(checkpoint: str) -> Callable[[np.ndarray], int]:
    from agent.fast_policy import FastPolicyAgent
    from environment.browser_env import Observation
    from environment.browser_tetris import tetris_action_index

    agent = FastPolicyAgent.from_checkpoint(checkpoint)

    def policy(native_frame: np.ndarray) -> int:
        return tetris_action_index(agent.act(Observation(frame=native_frame)))

    return policy


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    started = time.perf_counter()
    episodes = generate_teacher_steps(
        episodes=args.episodes,
        seed=args.seed,
        max_pieces=args.max_pieces,
        gravity_every=args.gravity_every,
        heuristic=args.heuristic,
        max_steps=args.max_steps,
    )
    dagger_episodes = []
    if args.dagger_checkpoint:
        dagger_episodes = generate_dagger_steps(
            _policy_from_checkpoint(args.dagger_checkpoint),
            episodes=args.dagger_episodes,
            seed=args.seed + 10000,
            max_pieces=args.max_pieces,
            gravity_every=args.gravity_every,
            heuristic=args.heuristic,
            epsilon=args.dagger_epsilon,
            takeover_steps=args.dagger_takeover,
        )
        episodes.extend(dagger_episodes)
    elapsed = time.perf_counter() - started
    steps = sum(len(episode) for episode in episodes)
    counts: dict[str, int] = {}
    for episode in episodes:
        for step in episode:
            name = ACTION_NAMES[step.action]
            counts[name] = counts.get(name, 0) + 1
    report = {
        "episodes": len(episodes),
        "dagger_episodes": len(dagger_episodes),
        "steps": steps,
        "teacher_gen_s": round(elapsed, 3),
        "steps_per_s": round(steps / elapsed, 1) if elapsed else None,
        "action_counts": counts,
    }
    if not args.no_write:
        paths = write_teacher_episodes(episodes, args.out, {"seed": args.seed})
        report["written"] = len(paths)
        report["out"] = str(Path(args.out))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
