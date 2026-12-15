"""Live Edge parity for Breakout: mirror frames must equal page frames."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401

import unittest

import numpy as np

from environment.browser_env import browser_available
from environment.browser_breakout import BreakoutBrowserEnv
from training.breakout_mirror import TICKS_PER_DECISION, BreakoutGame, render_native

ACTIONS = [0, 1, 1, 2, 0, 2, 1, 0, 2, 2, 1, 0]


@unittest.skipUnless(browser_available(), "Playwright with a usable browser is not installed")
class TestLiveBreakoutParity(unittest.TestCase):
    def test_mirror_frames_and_state_match_edge(self):
        env = BreakoutBrowserEnv(seed=0, paused=True, headless=True)
        try:
            obs, _info = env.reset()
            game = BreakoutGame(seed=0)
            np.testing.assert_array_equal(obs.frame, render_native(game))
            for action in ACTIONS:
                obs, _reward, terminated, truncated, _info = env.step(action)
                game.step(action, TICKS_PER_DECISION)
                np.testing.assert_array_equal(obs.frame, render_native(game))
                if terminated or truncated:
                    break
            page = env.page_state()
            self.assertEqual(page["score"], game.score)
            self.assertEqual(page["lives"], game.lives)
            self.assertEqual(page["bricks"], game.bricks_left())
            self.assertEqual(page["ballX"], game.ball_x)
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
