"""Fast tests for the Breakout mirror: physics, determinism and renderer."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401

import unittest

import numpy as np

from training.breakout_mirror import (
    BACKGROUND,
    HEIGHT,
    LEFT,
    NOOP,
    PADDLE_STEP,
    PADDLE_W,
    PADDLE_Y,
    RIGHT,
    TICKS_PER_DECISION,
    WIDTH,
    BreakoutGame,
    render_84,
    render_native,
)

ACTIONS = [0, 1, 1, 2, 0, 2, 1, 0, 2, 2, 1, 0, 1, 2, 0]


class TestBreakoutGame(unittest.TestCase):
    def test_seeded_start_is_deterministic_and_seed_dependent(self):
        first = BreakoutGame(seed=3).snapshot()
        second = BreakoutGame(seed=3).snapshot()
        other = BreakoutGame(seed=4).snapshot()
        self.assertEqual(first, second)
        self.assertNotEqual(first["ballX"], other["ballX"])

    def test_same_actions_give_same_state_and_frames(self):
        first, second = BreakoutGame(seed=0), BreakoutGame(seed=0)
        for action in ACTIONS:
            first.step(action)
            second.step(action)
            np.testing.assert_array_equal(render_native(first), render_native(second))
        self.assertEqual(first.snapshot(), second.snapshot())

    def test_paddle_moves_and_clamps(self):
        game = BreakoutGame(seed=0)
        start = game.paddle_x
        game.act(LEFT)
        self.assertEqual(game.paddle_x, start - PADDLE_STEP)
        for _ in range(100):
            game.act(LEFT)
        self.assertEqual(game.paddle_x, 0)
        for _ in range(100):
            game.act(RIGHT)
        self.assertEqual(game.paddle_x, WIDTH - PADDLE_W)

    def test_noop_keeps_paddle(self):
        game = BreakoutGame(seed=0)
        start = game.paddle_x
        game.act(NOOP)
        self.assertEqual(game.paddle_x, start)

    def test_unknown_action_rejected(self):
        with self.assertRaises(ValueError):
            BreakoutGame(seed=0).act(9)

    def test_brick_hit_scores(self):
        game = BreakoutGame(seed=0)
        game.ball_x, game.ball_y = 5, 30
        game.vx, game.vy = 0, -2
        before = game.bricks_left()
        game.tick()
        self.assertEqual(game.bricks_left(), before - 1)
        self.assertEqual(game.score, 1)

    def test_life_loss_then_done(self):
        game = BreakoutGame(seed=0)
        for expected_lives in (2, 1, 0):
            game.ball_x, game.ball_y = 50, HEIGHT - 2
            game.vx, game.vy = 1, 2
            game.tick()
            self.assertEqual(game.lives, expected_lives)
        self.assertTrue(game.done)

    def test_paddle_bounce_never_vertical(self):
        for ball_x in (96, 116, 140):
            game = BreakoutGame(seed=0)
            game.paddle_x = 96
            game.ball_x = ball_x
            game.ball_y = PADDLE_Y - 8 - 2
            game.vx, game.vy = 0, 2
            game.tick()
            self.assertEqual(game.vy, -2)
            self.assertNotEqual(game.vx, 0)

    def test_ticks_must_be_positive(self):
        with self.assertRaises(ValueError):
            BreakoutGame(seed=0).step(0, 0)


class TestRenderer(unittest.TestCase):
    def test_native_shape_and_background(self):
        frame = render_native(BreakoutGame(seed=0))
        self.assertEqual(frame.shape, (HEIGHT, WIDTH, 3))
        self.assertEqual(frame.dtype, np.uint8)
        self.assertEqual(tuple(frame[HEIGHT - 1, 0]), BACKGROUND)

    def test_bricks_paddle_and_ball_are_drawn(self):
        game = BreakoutGame(seed=0)
        frame = render_native(game)
        brick_pixel = tuple(frame[20 + 1 + 1, 1 + 1])
        self.assertNotEqual(brick_pixel, BACKGROUND)
        self.assertNotEqual(tuple(frame[PADDLE_Y + 1, game.paddle_x + 1]), BACKGROUND)
        self.assertNotEqual(tuple(frame[game.ball_y + 1, game.ball_x + 1]), BACKGROUND)

    def test_84_is_grayscale(self):
        small = render_84(BreakoutGame(seed=0))
        self.assertEqual(small.shape, (84, 84))
        self.assertEqual(small.dtype, np.uint8)
        self.assertGreater(int(small.max()), 50)

    def test_default_ticks_per_decision(self):
        game = BreakoutGame(seed=0)
        before = game.snapshot()
        game.step(0)
        self.assertEqual(TICKS_PER_DECISION, 4)
        self.assertNotEqual(before["ballY"], game.snapshot()["ballY"])


if __name__ == "__main__":
    unittest.main()
