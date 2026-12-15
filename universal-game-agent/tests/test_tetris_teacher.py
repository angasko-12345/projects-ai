"""Fast tests for the Tetris teacher mirror, renderer and placement planner."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import time
import unittest

import numpy as np

from training.tetris_teacher import (
    ACTION_NAMES,
    HARD_DROP,
    LEFT,
    PIECE_SPECS,
    ROTATE_CCW,
    ROTATE_CW,
    Piece,
    TetrisGame,
    best_placement,
    board_features,
    cells_for,
    clear_lines,
    empty_board,
    generate_dagger_steps,
    generate_teacher_steps,
    mulberry32,
    plan_actions,
    render_84,
    render_native,
    try_move,
    try_rotate,
)
from environment.browser_tetris import ACTION_KEYS


class TestPiecesAndMoves(unittest.TestCase):
    def test_rotations_cycle(self):
        for piece_type in PIECE_SPECS:
            start = cells_for(piece_type, 0)
            self.assertEqual(tuple(cells_for(piece_type, 4)), tuple(start))
        self.assertEqual(set(cells_for("O", 1)), set(cells_for("O", 0)))
        self.assertNotEqual(set(cells_for("T", 0)), set(cells_for("T", 1)))

    def test_move_and_wall_collision(self):
        board = empty_board()
        game = TetrisGame(seed=0)
        piece = game.piece
        moved = try_move(board, piece, -1, 0)
        self.assertEqual(moved.x, piece.x - 1)
        wall = try_move(board, piece, -99, 0)
        self.assertIsNone(wall)

    def test_rotation_kick_at_wall(self):
        board = empty_board()
        piece = Piece("T", 0, 0, -1)
        while try_move(board, piece, -1, 0) is not None:
            piece = try_move(board, piece, -1, 0)
        rotated = try_rotate(board, piece, 1)
        self.assertIsNotNone(rotated)
        self.assertGreaterEqual(rotated.x, 0)

    def test_clear_lines(self):
        board = empty_board()
        board[-1] = [1] * 10
        board[-2] = [1] * 9 + [0]
        cleared, count = clear_lines(board)
        self.assertEqual(count, 1)
        self.assertEqual(sum(1 for row in cleared for cell in row if cell), 9)
        self.assertEqual(len(cleared), 20)


class TestGameMirror(unittest.TestCase):
    def test_hard_drop_locks_and_scores(self):
        game = TetrisGame(seed=0)
        piece_id = game.piece_id
        game.hard_drop()
        self.assertGreater(game.score, 0)
        self.assertEqual(game.piece_id, piece_id + 1)
        self.assertTrue(any(any(row) for row in game.board))

    def test_gravity_moves_then_locks(self):
        game = TetrisGame(seed=0)
        start = game.piece
        game.gravity()
        self.assertEqual(game.piece.y, start.y + 1)
        for _ in range(30):
            game.gravity()
        self.assertGreaterEqual(game.piece_id, 2)

    def test_seeded_games_are_deterministic(self):
        first, second = TetrisGame(seed=5), TetrisGame(seed=5)
        for _ in range(20):
            first.gravity()
            second.gravity()
        self.assertEqual(first.board, second.board)
        self.assertEqual(first.score, second.score)


class TestRenderer(unittest.TestCase):
    def test_native_shape_and_background(self):
        frame = render_native(empty_board())
        self.assertEqual(frame.shape, (400, 200, 3))
        self.assertEqual(frame.dtype, np.uint8)
        self.assertEqual(tuple(frame[2, 2]), (10, 12, 17))
        self.assertEqual(tuple(frame[0, 20]), (20, 22, 26))  # grid line, 10/255 alpha

    def test_piece_is_drawn_and_84_is_grayscale(self):
        game = TetrisGame(seed=0)
        frame = render_native(game.board, game.piece)
        empty = render_native(game.board, None)
        self.assertFalse(np.array_equal(frame, empty))
        small = render_84(game.board, game.piece)
        self.assertEqual(small.shape, (84, 84))
        self.assertEqual(small.dtype, np.uint8)
        self.assertGreater(int(small.max()), 100)


class TestPlacement(unittest.TestCase):
    def test_prefers_line_clear(self):
        board = empty_board()
        board[-1] = [1] * 6 + [0] * 4
        best = best_placement(board, "I")
        self.assertGreaterEqual(best.lines, 1)

    def test_empty_board_prefers_flat(self):
        best = best_placement(empty_board(), "T")
        self.assertEqual(best.features["holes"], 0)
        self.assertLessEqual(best.features["aggregate_height"], 4)

    def test_deterministic(self):
        board = empty_board()
        first = best_placement(board, "S")
        second = best_placement(board, "S")
        self.assertEqual((first.rotation, first.x, first.y), (second.rotation, second.x, second.y))

    def test_board_features(self):
        board = empty_board()
        board[19][0] = 1
        features = board_features(board)
        self.assertEqual(features["max_height"], 1)
        self.assertEqual(features["holes"], 0)
        board[18][0] = 0
        board[10][0] = 1
        self.assertGreater(board_features(board)["holes"], 0)


class TestPlanner(unittest.TestCase):
    def test_plan_reaches_target_on_empty_board(self):
        game = TetrisGame(seed=0)
        target = best_placement(game.board, game.piece.type)
        plan = plan_actions(game.board, game.piece, target)
        self.assertEqual(plan[-1], HARD_DROP)
        piece = game.piece
        for action in plan[:-1]:
            if action == ROTATE_CW:
                moved = try_rotate(game.board, piece, 1)
            elif action == ROTATE_CCW:
                moved = try_rotate(game.board, piece, -1)
            else:
                moved = try_move(game.board, piece, -1 if action == LEFT else 1, 0)
            if moved is not None:
                piece = moved
        self.assertEqual(piece.rotation, target.rotation)
        self.assertEqual(piece.x, target.x)


class TestGeneration(unittest.TestCase):
    def test_contiguous_teacher_episode(self):
        episodes = generate_teacher_steps(episodes=1, max_pieces=5, gravity_every=4, seed=0)
        self.assertEqual(len(episodes), 1)
        steps = episodes[0]
        self.assertGreater(len(steps), 0)
        self.assertGreaterEqual(sum(1 for step in steps if step.action == HARD_DROP), 4)
        for step in steps:
            self.assertEqual(step.frame.shape, (84, 84))
            self.assertEqual(step.frame.dtype, np.uint8)
            self.assertIn(step.action, range(7))
            self.assertEqual(step.keys, ACTION_KEYS[step.action])

    def test_generation_is_fast(self):
        started = time.perf_counter()
        generate_teacher_steps(episodes=2, max_pieces=10, gravity_every=8, seed=0)
        self.assertLess(time.perf_counter() - started, 5.0)

    def test_dagger_labels_with_teacher(self):
        calls = []

        def policy(frame):
            calls.append(frame.shape)
            return LEFT

        episodes = generate_dagger_steps(policy, episodes=1, max_pieces=3, gravity_every=4, seed=0)
        self.assertEqual(len(episodes), 1)
        self.assertGreater(len(calls), 0)
        self.assertGreater(len(episodes[0]), 0)
        self.assertTrue(all(step.action in range(7) for step in episodes[0]))

    def test_dagger_rejects_bad_arguments(self):
        with self.assertRaises(ValueError):
            generate_dagger_steps(lambda frame: 0, epsilon=2.0)
        with self.assertRaises(ValueError):
            generate_dagger_steps("not callable")

    def test_dagger_action_cap_terminates_stuck_policy(self):
        episodes = generate_dagger_steps(
            lambda frame: LEFT,
            episodes=1,
            max_pieces=1,
            gravity_every=0,
            max_actions_per_piece=3,
            seed=0,
        )
        self.assertEqual(len(episodes), 1)
        self.assertLessEqual(len(episodes[0]), 4)  # three policy steps, then a forced drop ends it


class TestRng(unittest.TestCase):
    def test_mulberry32_is_deterministic(self):
        first = mulberry32(7)
        second = mulberry32(7)
        values = [first() for _ in range(5)]
        self.assertEqual(values, [second() for _ in range(5)])
        self.assertTrue(all(0.0 <= value < 1.0 for value in values))
        self.assertNotEqual(values, [mulberry32(8)() for _ in range(5)])


class TestActionNames(unittest.TestCase):
    def test_names_match_bridge_order(self):
        self.assertEqual(ACTION_NAMES[0], "NOOP")
        self.assertEqual(ACTION_NAMES[6], "HARD_DROP")


if __name__ == "__main__":
    unittest.main()
