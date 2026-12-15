"""Live Edge parity checks for the Tetris teacher (skipped without a browser).

Kept out of test_tetris_teacher.py so that file stays a fast, browser-free
unit suite; this module is the pixel-exactness proof.
"""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import unittest

import numpy as np

from environment.browser_env import BrowserUnavailableError, browser_available
from environment.browser_tetris import DEFAULT_TETRIS_HTML, TetrisBrowserEnv
from environment.preprocessing import preprocess_frame_u8
from training.tetris_teacher import Piece, TetrisGame, cells_for, render_84, render_native


def infer_piece(current):
    cells = sorted(tuple(cell) for cell in current["cells"])
    rotation = next(r for r in range(4) if sorted(cells_for(current["type"], r)) == cells)
    return Piece(current["type"], rotation, current["x"], current["y"])


@unittest.skipUnless(browser_available(), "Playwright with a usable browser is not installed")
class TestLiveTeacherParity(unittest.TestCase):
    def test_renderer_gravity_and_column_alignment(self):
        env = TetrisBrowserEnv(
            html_path=DEFAULT_TETRIS_HTML,
            seed=0,
            bot=False,
            paused=True,
            viewport=(500, 460),
            headless=True,
        )
        try:
            try:
                env.reset()
            except BrowserUnavailableError as exc:
                self.skipTest(str(exc))

            env.bridge.driver.evaluate("() => window.__uga.setBot(true)")
            env.advance(12)
            env.bridge.driver.evaluate("() => window.__uga.setBot(false)")
            state = env.page_state()
            matrix = state["matrix"]
            current = state["current"]
            live = env.observe().frame
            self.assertEqual(live.shape, (400, 200, 3))

            locked = [row[:] for row in matrix]
            for cx, cy in current["cells"]:
                x, y = current["x"] + cx, current["y"] + cy
                if y >= 0:
                    locked[y][x] = 0
            merged = render_native(matrix)
            split = render_native(locked, infer_piece(current))
            np.testing.assert_array_equal(live, merged)
            np.testing.assert_array_equal(split, merged)

            live84 = preprocess_frame_u8(live)
            np.testing.assert_array_equal(live84, render_84(matrix))

            occupied = 0
            for row in range(20):
                for column in range(10):
                    if not matrix[row][column]:
                        continue
                    occupied += 1
                    out_row = min(int((row + 0.5) * 4.2), 83)
                    out_col = min(int((column + 0.5) * 8.4), 83)
                    self.assertGreaterEqual(
                        int(live84[out_row, out_col]),
                        100,
                        f"cell ({row},{column}) did not land in its column",
                    )
            self.assertGreater(occupied, 0)
            for column in range(10):
                if any(matrix[row][column] for row in range(20)):
                    continue
                x0 = int(np.floor(column * 8.4))
                x1 = int(np.ceil((column + 1) * 8.4))
                self.assertLess(
                    int(live84[:, x0:x1].max()), 100, f"empty column {column} has bright bleed"
                )

            env.bridge.driver.evaluate("() => window.__uga.reset(0)")
            game = TetrisGame(seed=0)
            page = env.page_state()["current"]
            self.assertEqual(
                (page["type"], page["x"], page["y"]), (game.piece.type, game.piece.x, game.piece.y)
            )
            for _ in range(8):
                env.advance(1)
                game.gravity()
                page = env.page_state()["current"]
                if page is None or game.piece is None:
                    break
                self.assertEqual(
                    (page["type"], page["x"], page["y"]),
                    (game.piece.type, game.piece.x, game.piece.y),
                )
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
