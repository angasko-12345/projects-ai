"""Opt-in live proof for the native desktop path against a real Pong window."""

try:
    from . import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect
except ImportError:  # run as script or discovered top-level: no package context
    import _bootstrap  # noqa: F401 - imported for its sys.path bootstrap side effect

import os
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

import numpy as np

from agent.web_game_agent import frame_changed
from environment.browser_env import KeyAction
from environment.desktop_env import (
    DesktopGameEnv,
    DesktopStateError,
    DesktopWindowNotFoundError,
    desktop_available,
)
from environment.onboarding import onboard

PRODUCT_ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(
    sys.platform == "win32" and desktop_available(), "needs a live Windows desktop"
)
@unittest.skipUnless(
    os.environ.get("UGA_LIVE_DESKTOP") == "1",
    "set UGA_LIVE_DESKTOP=1 to run the live desktop proof",
)
class TestLiveDesktopPong(unittest.TestCase):
    def _poll_for_env(self, title, proc):
        deadline = time.monotonic() + 10.0
        last_error = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self.fail(f"extern_pong.py exited early with code {proc.returncode}")
            env = DesktopGameEnv(title, refocus=True)
            try:
                env.reset()
                return env
            except (DesktopStateError, DesktopWindowNotFoundError) as exc:
                last_error = exc
                env.close()
                time.sleep(0.2)
        self.fail(f"window {title!r} never appeared: {last_error}")

    def _capture(self, env):
        frame = env.observe().frame
        self.assertIsNotNone(frame)
        return frame.copy()

    def _changed(self, before, after):
        # Pong's only moving pixels are the small ball/paddle, so the mean
        # absolute difference over a whole frame is far below the generic
        # 1.5 threshold; a small threshold still separates frozen from moving.
        return bool(frame_changed(before, after, threshold=0.01))

    def test_live_pong_capture_tempo_and_pause_key(self):
        title = f"UGALive-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        proc = subprocess.Popen(
            [
                sys.executable,
                "games/extern_pong.py",
                "--title",
                title,
                "--geometry",
                "+180+180",
                "--auto-quit",
                "60",
            ],
            cwd=str(PRODUCT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        env = None
        try:
            env = self._poll_for_env(title, proc)

            frame = self._capture(env)
            deadline = time.monotonic() + 3.0
            while not frame.any() and time.monotonic() < deadline:
                time.sleep(0.1)
                frame = self._capture(env)
            self.assertEqual(frame.dtype, np.uint8)
            self.assertEqual(frame.ndim, 3)
            self.assertEqual(frame.shape[2], 3)
            self.assertGreater(frame.shape[0], 0)
            self.assertGreater(frame.shape[1], 0)
            rect = env.driver.client_rect()
            self.assertEqual(frame.shape[:2], (rect[3], rect[2]))
            self.assertTrue(frame.any(), "captured frame is all black")

            # The default tempo threshold (1.5 mean abs diff on a strided
            # sample) cannot see Pong's 6px ball; 0.05 still requires motion
            # well above a frozen frame. Retrying covers the ~1 s MISS
            # banner, during which the running game legitimately holds still.
            report = None
            for _attempt in range(3):
                report = onboard(env, tempo_checks=1, check_ms=150, threshold=0.05)
                if report.tempo.tempo == "real_time":
                    break
                time.sleep(0.3)
            self.assertIsNotNone(report)
            self.assertIsNone(report.playfield)
            self.assertEqual(report.tempo.tempo, "real_time")
            self.assertEqual(report.tempo.source, "frame")

            # Running frames differ. The first pair is the specified 250 ms
            # apart; polling only covers a pair taken inside the frozen
            # MISS banner, when a running game also holds still.
            f1 = self._capture(env)
            time.sleep(0.25)
            f2 = self._capture(env)
            deadline = time.monotonic() + 3.0
            while not self._changed(f1, f2) and time.monotonic() < deadline:
                time.sleep(0.15)
                f1, f2 = f2, self._capture(env)
            self.assertTrue(self._changed(f1, f2), "frames did not differ while running")

            # P pauses Pong. If the window is not foreground the driver must
            # raise ForegroundLostError here rather than type elsewhere;
            # let that fail the test loudly instead of weakening the lock.
            env.execute(KeyAction(keys=("p",), hold_ms=50))
            time.sleep(0.15)
            f3 = self._capture(env)
            time.sleep(0.25)
            f4 = self._capture(env)
            self.assertTrue(np.array_equal(f3, f4), "frames differed while paused")
            self.assertFalse(self._changed(f3, f4))

            env.execute(KeyAction(keys=("p",), hold_ms=50))
            time.sleep(0.25)
            f5 = self._capture(env)
            deadline = time.monotonic() + 3.0
            while not self._changed(f4, f5) and time.monotonic() < deadline:
                time.sleep(0.15)
                f5 = self._capture(env)
            self.assertTrue(self._changed(f4, f5), "frames did not differ after resume")
        finally:
            if env is not None:
                env.close()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
