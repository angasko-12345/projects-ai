"""Synthetic tests for the adaptive explorer agent."""

import tests._bootstrap  # noqa: F401

import json
import time
import unittest
from types import SimpleNamespace

import numpy as np

from agent.adaptive_explorer import (
    AdaptiveExplorerAgent,
    _label,
    estimate_shift,
    subtract_shift,
    subtract_shift_signed,
)
from environment.browser_env import KeyAction, MouseDelta, Observation


def frame_from_gray(gray: np.ndarray) -> np.ndarray:
    array = np.asarray(gray, dtype=np.uint8)
    return np.repeat(array[:, :, None], 3, axis=2)


def make_obs(gray: np.ndarray | None = None, dom_state=None, step: int = 0) -> Observation:
    frame = frame_from_gray(gray) if gray is not None else None
    return Observation(frame=frame, dom_state=dom_state, url="", step=step)


def striped_gray(height: int = 80, width: int = 120, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    profile = np.zeros(width, dtype=np.uint8)
    col = 0
    value = 40
    while col < width:
        run = int(rng.integers(3, 10))
        profile[col : col + run] = value
        value = 110 if value == 40 else 40
        col += run
    return np.tile(profile[None, :], (height, 1)).astype(np.uint8)


def sprite_gray(
    col: int, row: int, height: int = 80, width: int = 120, seed: int = 11
) -> np.ndarray:
    gray = striped_gray(height=height, width=width, seed=seed)
    col0 = max(0, min(width - 10, int(col)))
    row0 = max(0, min(height - 10, int(row)))
    gray[row0 : row0 + 10, col0 : col0 + 10] = 255
    return gray


def dom_with_score(score: float = 0, terminal: bool = False, elements=()) -> dict:
    text = f"Score: {score:g}"
    if terminal:
        text += " Game over"
    return {"text": text, "elements": list(elements), "canvases": [], "labels": []}


def key_of(action) -> str:
    if isinstance(action, KeyAction) and action.keys:
        return action.keys[0]
    return ""


def move_sprite(col: int, row: int, action) -> tuple[int, int]:
    if not isinstance(action, KeyAction) or not action.keys:
        return col, row
    step = 18 if action.hold_ms >= 250 else 8
    key = action.keys[0]
    if key == "ArrowLeft":
        col -= step
    elif key == "ArrowRight":
        col += step
    elif key == "ArrowUp":
        row -= step
    elif key == "ArrowDown":
        row += step
    elif key == "Space":
        row -= 12
    return max(0, min(110, col)), max(0, min(70, row))


class _BreakoutLike:
    """Ball autonomous, paddle moved only by L/R/a/d (displacement by hold)."""

    def __init__(
        self,
        ball_vx: int = 2,
        ball_vy: int = 2,
        catch_score: int = 1,
        reset_y: int = 20,
        ceiling_y: int = 0,
    ):
        self.width, self.height = 240, 180
        self.bg = striped_gray(height=180, width=240, seed=5)
        for r in range(5):
            for c in range(8):
                self.bg[20 + r * 10 : 28 + r * 10, c * 30 + 1 : c * 30 + 29] = 180
        self.paddle_x = 96
        self.ball_x, self.ball_y = 118, reset_y
        self.ball_vx, self.ball_vy = ball_vx, ball_vy
        self.reset_y = reset_y
        self.ceiling_y = ceiling_y
        self.catch_score = catch_score
        self.score = 0
        self.catches = 0
        self.misses = 0
        self.approaches = 0
        self.step_count = 0
        self._pending_terminal = False

    def obs(self):
        gray = self.bg.copy()
        gray[self.ball_y : self.ball_y + 8, self.ball_x : self.ball_x + 8] = 255
        gray[165:171, self.paddle_x : self.paddle_x + 48] = 255
        dom = dom_with_score(float(self.score), terminal=self._pending_terminal)
        return make_obs(gray, dom_state=dom, step=self.step_count)

    def step(self, action):
        self._pending_terminal = False
        if isinstance(action, KeyAction) and action.keys:
            disp = max(1, int(round(6.0 * float(action.hold_ms) / 80.0))) if action.hold_ms else 6
            key = action.keys[0]
            if key in ("ArrowLeft", "a"):
                self.paddle_x -= disp
            elif key in ("ArrowRight", "d"):
                self.paddle_x += disp
            self.paddle_x = max(0, min(192, self.paddle_x))
        prev_y = self.ball_y
        self.ball_x += self.ball_vx
        self.ball_y += self.ball_vy
        if self.ball_x < 0:
            self.ball_x = 0
            self.ball_vx = abs(self.ball_vx)
        if self.ball_x > 232:
            self.ball_x = 232
            self.ball_vx = -abs(self.ball_vx)
        if self.ball_y < self.ceiling_y:
            self.ball_y = self.ceiling_y
            self.ball_vy = abs(self.ball_vy)
        if self.ball_vy > 0 and prev_y + 8 < 165 <= self.ball_y + 8:
            self.approaches += 1
            overlap = self.ball_x + 8 > self.paddle_x and self.ball_x < self.paddle_x + 48
            if overlap:
                self.catches += 1
                self.score += self.catch_score
                self.ball_vy = -abs(self.ball_vy)
                self.ball_y = 157
            else:
                self.misses += 1
                self._pending_terminal = True
                self.ball_x, self.ball_y = 118, self.reset_y
                self.ball_vx = abs(self.ball_vx)
                self.ball_vy = abs(self.ball_vy)
        self.step_count += 1
        return self.obs()


class _ScrollEnv:
    """Scrolling texture, fixed player, spikes approaching at 4px/step."""

    def __init__(self, spawn_steps, spike_x0: int = 205):
        self.width, self.height = 220, 120
        self.base = striped_gray(height=120, width=220, seed=9)
        self.base[100:120, :] = 35
        self.player_x, self.player_y = 28, 86
        self.vy = 0.0
        self.grounded = True
        self.spike_x0 = spike_x0
        self.spawn_steps = set(spawn_steps)
        self.spike_x = None
        self._approached = False
        self.step_count = 0
        self.approaches = 0
        self.cleared = 0
        self.deaths = 0
        self._pending_terminal = False

    def obs(self):
        gray = np.roll(self.base, shift=-4 * self.step_count, axis=1).copy()
        top = max(0, int(round(self.player_y)))
        gray[top : top + 14, self.player_x : self.player_x + 10] = 255
        if self.spike_x is not None:
            x0 = max(0, int(self.spike_x))
            x1 = min(self.width, int(self.spike_x) + 6)
            if x1 > x0:
                gray[88:100, x0:x1] = 255
        dom = dom_with_score(float(self.cleared), terminal=self._pending_terminal)
        return make_obs(gray, dom_state=dom, step=self.step_count)

    def step(self, action):
        self._pending_terminal = False
        self.step_count += 1
        if self.step_count in self.spawn_steps:
            self.spike_x = self.spike_x0
            self._approached = False
        if (
            isinstance(action, KeyAction)
            and action.keys
            and action.keys[0] in ("Space", "ArrowUp")
            and self.grounded
        ):
            self.vy = -20.0
            self.grounded = False
        if not self.grounded:
            self.player_y += self.vy
            self.vy += 2.6
            if self.player_y >= 86:
                self.player_y = 86.0
                self.vy = 0.0
                self.grounded = True
        if self.spike_x is not None:
            self.spike_x -= 4
            overlap_x = self.spike_x < self.player_x + 10 and self.spike_x + 6 > self.player_x
            if overlap_x and self.player_y + 14 > 88:
                self.deaths += 1
                self._pending_terminal = True
                self.spike_x = None
                self.player_y = 86.0
                self.vy = 0.0
                self.grounded = True
            elif overlap_x and not self._approached:
                self._approached = True
                self.approaches += 1
            elif self.spike_x + 6 <= self.player_x:
                self.cleared += 1
                self.spike_x = None
        return self.obs()


class TestShiftEstimation(unittest.TestCase):
    def test_recovers_known_rightward_ground_scroll(self) -> None:
        prev = striped_gray(height=80, width=120, seed=7)
        cur = np.roll(prev, shift=7, axis=1)
        dx, dy, confidence = estimate_shift(prev, cur)
        self.assertLessEqual(abs(dx - 7), 1)
        self.assertEqual(dy, 0)
        self.assertGreater(confidence, 0.5)

    def test_recovers_known_downward_scroll(self) -> None:
        rng = np.random.default_rng(3)
        profile = np.zeros(80, dtype=np.uint8)
        row = 0
        value = 30
        while row < 80:
            run = int(rng.integers(3, 9))
            profile[row : row + run] = value
            value = 120 if value == 30 else 30
            row += run
        prev = np.tile(profile[:, None], (1, 120)).astype(np.uint8)
        cur = np.roll(prev, shift=5, axis=0)
        dx, dy, confidence = estimate_shift(prev, cur)
        self.assertLessEqual(abs(dy - 5), 1)
        self.assertEqual(dx, 0)
        self.assertGreater(confidence, 0.5)

    def test_scrolling_only_residual_stays_below_moving_threshold(self) -> None:
        prev = striped_gray(seed=21)
        cur = np.roll(prev, shift=7, axis=1)
        dx, dy, _confidence = estimate_shift(prev, cur)
        residual = subtract_shift(prev, cur, (dx, dy))
        self.assertEqual(residual.dtype, np.uint8)
        moved_fraction = float(np.mean(residual > 20))
        self.assertLess(moved_fraction, 0.02)

    def test_static_sprite_residual_stays_in_forward_band(self) -> None:
        height, width = 80, 120
        background = striped_gray(height=height, width=width, seed=31)
        prev = background.copy()
        prev[30:40, 100:110] = 255
        cur_background = np.roll(background, shift=7, axis=1)
        cur = cur_background.copy()
        cur[30:40, 100:110] = 255
        dx, dy, _confidence = estimate_shift(prev, cur)
        self.assertLessEqual(abs(dx - 7), 1)
        residual = subtract_shift(prev, cur, (dx, dy, 1.0))
        mask = residual > 20
        cols = np.flatnonzero(mask.any(axis=0))
        self.assertGreater(len(cols), 0)
        self.assertGreaterEqual(int(cols.min()), 80)
        moved_fraction = float(np.mean(mask))
        self.assertGreater(moved_fraction, 0.0)
        self.assertLess(moved_fraction, 0.10)

    def test_signed_residual_separates_pos_and_neg(self) -> None:
        prev = sprite_gray(20, 30)
        cur = sprite_gray(28, 30)
        signed = subtract_shift_signed(prev, cur, (0, 0))
        self.assertGreater(int(signed[30:40, 36:38].min()), 20)
        self.assertLess(int(signed[30:40, 20:22].max()), -20)


class TestLabel(unittest.TestCase):
    def test_label_performance_and_velocity(self) -> None:
        mask = np.zeros((260, 460), dtype=bool)
        mask[20:50, 30:80] = True
        mask[120:170, 300:380] = True
        signed = np.zeros((260, 460), dtype=np.int16)
        signed[120:170, 300:340] = -100
        signed[120:170, 340:380] = 100
        comps = _label(mask, signed)
        self.assertGreaterEqual(len(comps), 2)
        big = max(comps, key=lambda c: c["area"])
        self.assertGreater(big["velocity"][0], 0)
        _label(mask, signed)  # warmup
        start = time.perf_counter()
        for _ in range(5):
            _label(mask, signed)
        elapsed = (time.perf_counter() - start) / 5.0
        self.assertLessEqual(elapsed, 0.025)


class TestCameraPolarity(unittest.TestCase):
    def _run_case(self, sign: int) -> AdaptiveExplorerAgent:
        height, width = 80, 120
        rng = np.random.default_rng(5)
        col_profile = rng.choice(np.array([30, 70, 110, 160], dtype=np.uint8), size=width)
        row_profile = rng.choice(np.array([0, 25, 60], dtype=np.uint8), size=height)
        base = np.clip(
            col_profile[None, :].astype(int) + row_profile[:, None].astype(int), 0, 255
        ).astype(np.uint8)
        gray = base.copy()
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        obs = make_obs(gray)
        for step in range(14):
            action = agent.act(obs)
            shift_x = 0
            if isinstance(action, MouseDelta) and action.dx != 0:
                shift_x = 8 * sign if action.dx > 0 else -8 * sign
            if shift_x:
                gray = np.roll(gray, shift=(0, shift_x), axis=(0, 1))
            obs = make_obs(gray, step=step + 1)
        return agent

    def test_rightward_mouse_shift_is_positive_yaw_polarity(self) -> None:
        agent = self._run_case(1)
        self.assertEqual(agent.describe()["yaw_polarity"], 1)

    def test_leftward_mouse_shift_is_negative_yaw_polarity(self) -> None:
        agent = self._run_case(-1)
        self.assertEqual(agent.describe()["yaw_polarity"], -1)


class TestProbeInterleaving(unittest.TestCase):
    def test_probe_baselines_then_avatar_pair_and_phase_transition(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        col, row = 20, 30
        obs = make_obs(sprite_gray(col, row))
        actions = []
        exit_act = None
        for step in range(20):
            action = agent.act(obs)
            actions.append(action)
            if exit_act is None and agent.describe()["phase"] != "probe":
                exit_act = step + 1
            col, row = move_sprite(col, row, action)
            obs = make_obs(sprite_gray(col, row), step=step + 1)
            if exit_act is not None and step >= exit_act + 2:
                break
        self.assertIsNotNone(exit_act)
        self.assertLessEqual(exit_act, 12)
        self.assertEqual(actions[0], KeyAction(keys=(), hold_ms=0))
        self.assertEqual(actions[1], KeyAction(keys=(), hold_ms=0))
        described = agent.describe()
        json.dumps(described)
        self.assertIn("key:ArrowRight", described["avatar_movers"])
        self.assertIn("key:ArrowLeft", described["avatar_movers"])
        self.assertNotEqual(described["classifications"].get("key:Space"), "avatar_mover")
        self.assertEqual(described["phase"], "real_time")
        self.assertGreaterEqual(described["probe_scored"], 4)
        right_evidence = [
            entry
            for entry in described["probe_evidence"]
            if entry["base_label"] == "key:ArrowRight"
        ]
        self.assertTrue(right_evidence)
        self.assertTrue(right_evidence[0]["localized_motion"])
        self.assertGreater(right_evidence[0]["moved_fraction"], 0.0)

    def test_board_changer_probe_enters_turn_based_mode(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=4, probe_seconds=1000.0)
        level = 0
        obs = make_obs(np.full((80, 120), level, dtype=np.uint8))
        for step in range(5):
            action = agent.act(obs)
            if key_of(action):
                level = 255 if level == 0 else 0
            obs = make_obs(np.full((80, 120), level, dtype=np.uint8), step=step + 1)
        described = agent.describe()
        self.assertEqual(described["classifications"]["key:ArrowLeft"], "board_changer")
        self.assertEqual(described["phase"], "turn_based")


class TestProbeDisambiguation(unittest.TestCase):
    def test_autonomous_ball_is_not_a_false_avatar_mover(self) -> None:
        # Static background + autonomous bouncing ball + a paddle moved
        # only by L/R(/a/d). Canary: false avatar movers == 0.
        env = _BreakoutLike(ball_vx=2, ball_vy=2)
        # keep the ball in the upper field so it never reaches the paddle
        env.ball_y = 20
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        obs = env.obs()
        exit_act = None
        for step in range(12):
            action = agent.act(obs)
            if agent.describe()["phase"] != "probe" and exit_act is None:
                exit_act = step + 1
            # move ball autonomously, bouncing in upper field
            env.ball_x += env.ball_vx
            env.ball_y += env.ball_vy
            if env.ball_x < 0:
                env.ball_x = 0
                env.ball_vx = abs(env.ball_vx)
            if env.ball_x > 232:
                env.ball_x = 232
                env.ball_vx = -abs(env.ball_vx)
            if env.ball_y < 0:
                env.ball_y = 0
                env.ball_vy = abs(env.ball_vy)
            if env.ball_y > 120:
                env.ball_y = 120
                env.ball_vy = -abs(env.ball_vy)
            if isinstance(action, KeyAction) and action.keys:
                key = action.keys[0]
                if key in ("ArrowLeft", "a"):
                    env.paddle_x = max(0, env.paddle_x - 6)
                elif key in ("ArrowRight", "d"):
                    env.paddle_x = min(192, env.paddle_x + 6)
            env.step_count += 1
            obs = env.obs()
        self.assertIsNotNone(exit_act)
        self.assertLessEqual(exit_act, 12)
        described = agent.describe()
        true_movers = {"key:ArrowLeft", "key:ArrowRight", "key:a", "key:d"}
        false_movers = [m for m in described["avatar_movers"] if m not in true_movers]
        self.assertEqual(false_movers, [])
        classifications = described["classifications"]
        for base in ("key:Space", "key:ArrowUp", "key:ArrowDown", "mouse:0,-120"):
            self.assertNotEqual(classifications.get(base), "avatar_mover")
        self.assertIn("key:ArrowLeft", described["avatar_movers"])
        self.assertIn("key:ArrowRight", described["avatar_movers"])


class TestTracker(unittest.TestCase):
    def test_crossing_blobs_with_occlusion_keep_identity(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        col, row = 20, 60
        obs = make_obs(sprite_gray(col, row))
        for step in range(20):
            action = agent.act(obs)
            if agent.describe()["phase"] != "probe":
                break
            col, row = move_sprite(col, row, action)
            obs = make_obs(sprite_gray(col, row), step=step + 1)
        self.assertEqual(agent.describe()["phase"], "real_time")
        # Two crossing blobs plus a 5-frame occlusion of blob 1.
        # Canary: id swaps == 0 and max position error < gate.
        blob1 = [8.0, 8.0]  # x, y top-left, vx=3, vy=1
        blob2 = [100.0, 8.0]  # vx=-2, vy=1
        width, height = 120, 80
        target_id_before = None
        error_after = None
        for step in range(34):
            gray = sprite_gray(col, row, height=height, width=width, seed=11)
            occluded = 24 <= step <= 28
            if not occluded:
                gx = int(round(blob1[0]))
                gy = int(round(blob1[1]))
                gray[gy : gy + 10, gx : gx + 10] = 255
            gx2 = int(round(blob2[0]))
            gy2 = int(round(blob2[1]))
            gray[gy2 : gy2 + 10, gx2 : gx2 + 10] = 200
            obs = make_obs(gray, step=step)
            action = agent.act(obs)
            col, row = move_sprite(col, row, action)
            described = agent.describe()
            target = described.get("target")
            if step == 9 and target is not None:
                target_id_before = int(target["id"])
            if step >= 28 and target_id_before is not None and target is not None:
                if int(target["id"]) == target_id_before:
                    true_cx = blob1[0] + 5.0
                    true_cy = blob1[1] + 5.0
                    err = float(
                        np.hypot(target["centroid"][0] - true_cx, target["centroid"][1] - true_cy)
                    )
                    error_after = err if error_after is None else max(error_after, err)
            blob1[0] += 3.0
            blob1[1] += 1.0
            blob2[0] -= 2.0
            blob2[1] += 1.0
        self.assertIsNotNone(target_id_before)
        self.assertIsNotNone(error_after)
        gate = max(24.0, 2.5 * float(np.hypot(3.0, 1.0)) + 0.05 * width)
        self.assertLess(float(error_after), gate)


class TestServo(unittest.TestCase):
    def test_bouncing_ball_catch_rate(self) -> None:
        # Canary: catch rate >= 4/5 approaches over 300 steps.
        env = _BreakoutLike(ball_vx=2, ball_vy=6)
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        obs = env.obs()
        for _step in range(300):
            action = agent.act(obs)
            obs = env.step(action)
        self.assertGreaterEqual(env.approaches, 5)
        self.assertGreaterEqual(env.catches / max(1, env.approaches), 0.8)


class TestScrollJump(unittest.TestCase):
    def test_scroll_spikes_are_cleared_with_timed_jumps(self) -> None:
        # Canary: clear rate >= 4/5, every (post-probe) jump in eta [1,6],
        # and 0 jumps on spike-free stretches.
        env = _ScrollEnv(spawn_steps={25, 145, 265, 385, 505, 625})
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        obs = env.obs()
        probe_exit_step = None
        jump_etas: list[float | None] = []
        for step in range(1, 721):
            action = agent.act(obs)
            described = agent.describe()
            if probe_exit_step is None and described["phase"] != "probe":
                probe_exit_step = step
            if (
                probe_exit_step is not None
                and step > probe_exit_step
                and isinstance(action, KeyAction)
                and action.keys
                and action.keys[0] in ("Space", "ArrowUp")
            ):
                if env.spike_x is None:
                    jump_etas.append(None)
                else:
                    gap = (float(env.spike_x) + 3.0) - 33.0 - 8.0
                    jump_etas.append(gap / 4.0)
            obs = env.step(action)
        self.assertIsNotNone(probe_exit_step)
        self.assertGreaterEqual(env.approaches, 5)
        self.assertGreaterEqual(env.cleared / max(1, env.approaches), 0.8)
        for eta in jump_etas:
            self.assertIsNotNone(eta)
            self.assertGreaterEqual(float(eta), 1.0)
            self.assertLessEqual(float(eta), 6.0)


class TestProbeBudget(unittest.TestCase):
    def test_contact_at_decision_20_exits_probe_early_and_jumps(self) -> None:
        # Canary: probe_exit_decision <= 12 and jumps before first contact >= 1.
        env = _ScrollEnv(spawn_steps={1}, spike_x0=118)
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        obs = env.obs()
        probe_exit_step = None
        jumps_before_contact = 0
        contact_step = None
        for step in range(1, 41):
            action = agent.act(obs)
            described = agent.describe()
            if probe_exit_step is None and described["phase"] != "probe":
                probe_exit_step = step
            is_jump = (
                isinstance(action, KeyAction)
                and bool(action.keys)
                and action.keys[0] in ("Space", "ArrowUp")
            )
            if (
                is_jump
                and contact_step is None
                and (probe_exit_step is None or step > probe_exit_step)
            ):
                jumps_before_contact += 1
            if env.spike_x is not None and env.spike_x - 4 < 38 and contact_step is None:
                contact_step = step
            obs = env.step(action)
            if env.cleared >= 1 or env.deaths >= 1:
                break
        self.assertIsNotNone(probe_exit_step)
        self.assertLessEqual(int(probe_exit_step), 12)
        self.assertIsNotNone(contact_step)
        self.assertGreaterEqual(jumps_before_contact, 1)


class TestBandit(unittest.TestCase):
    def test_no_jump_pulls_without_vertical_mover(self) -> None:
        # Canary: jump pulls == 0 after step 50 in a no-y-mover scene.
        env = _BreakoutLike(ball_vx=2, ball_vy=8, catch_score=2, reset_y=110, ceiling_y=110)
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        obs = env.obs()
        counts_at_50 = None
        for step in range(1, 121):
            action = agent.act(obs)
            if step == 50:
                counts_at_50 = dict(agent.describe()["arm_counts"])
            obs = env.step(action)
        self.assertIsNotNone(counts_at_50)
        final_counts = agent.describe()["arm_counts"]
        jump_after = (
            int(final_counts.get("jump:tap", 0))
            - int(counts_at_50.get("jump:tap", 0))
            + int(final_counts.get("jump:hold", 0))
            - int(counts_at_50.get("jump:hold", 0))
        )
        self.assertEqual(jump_after, 0)

    def test_intercept_family_dominates_by_step_150(self) -> None:
        # Canary: best-family pull share >= 0.8 by step 150 in an
        # intercept-favourable scene (fast approaches, catch pays).
        env = _BreakoutLike(ball_vx=2, ball_vy=8, catch_score=2, reset_y=110, ceiling_y=110)
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        obs = env.obs()
        for _step in range(150):
            action = agent.act(obs)
            obs = env.step(action)
        described = agent.describe()
        families = described["bandit"]["families"]
        total = int(sum(families.values()))
        self.assertGreater(total, 50)
        best_share = max(int(v) for v in families.values()) / float(total)
        self.assertEqual(max(families, key=lambda k: families[k]), "intercept")
        self.assertGreaterEqual(best_share, 0.8)


class TestTurnBasedNovelty(unittest.TestCase):
    def test_identical_states_are_not_repiked_while_tokens_remain(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=3, probe_seconds=1000.0, stall_steps=1000)
        obs = make_obs(np.full((80, 120), 60, dtype=np.uint8), dom_state=dom_with_score(0))
        turned_actions = []
        for step in range(12):
            action = agent.act(obs)
            if step >= 2:
                turned_actions.append(action)
            obs = make_obs(
                np.full((80, 120), 60, dtype=np.uint8),
                dom_state=dom_with_score(0),
                step=step + 1,
            )
        described = agent.describe()
        self.assertEqual(described["phase"], "turn_based")
        self.assertEqual(len(set(turned_actions[:5])), 5)
        self.assertEqual(described["states_visited"], 1)
        self.assertGreaterEqual(max(described["state_visits"].values()), 5)


class TestSelectionLoopGuard(unittest.TestCase):
    @staticmethod
    def _dom() -> dict:
        return {
            "text": "",
            "elements": [
                {"tag": "div", "text": "a1", "x": 0.1, "y": 0.1},
                {"tag": "div", "text": "a2", "x": 0.2, "y": 0.2},
                {"tag": "div", "text": "a3", "x": 0.3, "y": 0.3},
            ],
            "canvases": [],
            "labels": [],
        }

    def test_selected_element_is_not_immediately_reclicked(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=3, probe_seconds=1000.0, stall_steps=1000)
        info = agent._obs_info(
            make_obs(np.full((80, 120), 60, dtype=np.uint8), dom_state=self._dom())
        )
        agent._pending = {"kind": "token", "token": "click:0"}
        agent._last_transition = {"changed": True}
        agent._turnbased_action(info)
        self.assertNotEqual(agent._pending["token"], "click:0")

    def test_paired_token_encodes_two_clicks(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=3, probe_seconds=1000.0, stall_steps=1000)
        info = agent._obs_info(
            make_obs(np.full((80, 120), 60, dtype=np.uint8), dom_state=self._dom())
        )
        action = agent._token_to_action("click:0,2", info)
        self.assertEqual([(click.x, click.y) for click in action.clicks], [(0.1, 0.1), (0.3, 0.3)])


class TestVlmEscalationGate(unittest.TestCase):
    def test_disabled_vlm_never_calls_escalation(self) -> None:
        calls = []

        def escalation(obs):
            calls.append(obs)
            return KeyAction(keys=("Enter",), hold_ms=10)

        agent = AdaptiveExplorerAgent(
            seed=0,
            probe_steps=2,
            probe_seconds=1000.0,
            stall_steps=3,
            allow_vlm=False,
            escalation=escalation,
        )
        obs = make_obs(np.full((80, 120), 60, dtype=np.uint8), dom_state=dom_with_score(0))
        for step in range(50):
            agent.act(obs)
            obs = make_obs(
                np.full((80, 120), 60, dtype=np.uint8),
                dom_state=dom_with_score(0),
                step=step + 1,
            )
        self.assertEqual(calls, [])

    def test_enabled_vlm_escalates_once_on_stall_and_passes_action_through(self) -> None:
        sentinel = KeyAction(keys=("Enter",), hold_ms=123)
        calls = []

        def escalation(obs):
            calls.append(obs)
            return sentinel

        agent = AdaptiveExplorerAgent(
            seed=0,
            probe_steps=2,
            probe_seconds=1000.0,
            stall_steps=3,
            allow_vlm=True,
            escalation=escalation,
        )
        obs = make_obs(np.full((80, 120), 60, dtype=np.uint8), dom_state=dom_with_score(0))
        returned = None
        for step in range(10):
            action = agent.act(obs)
            if calls:
                returned = action
                break
            obs = make_obs(
                np.full((80, 120), 60, dtype=np.uint8),
                dom_state=dom_with_score(0),
                step=step + 1,
            )
        self.assertIs(returned, sentinel)
        self.assertEqual(len(calls), 1)


class TestAbortAndClock(unittest.TestCase):
    def test_abort_exception_propagates_from_act(self) -> None:
        class AbortSignal(Exception):
            pass

        class FakeAbort:
            def check(self):
                raise AbortSignal("stop")

        agent = AdaptiveExplorerAgent(seed=0, probe_steps=4, abort=FakeAbort())
        obs = make_obs(np.full((80, 120), 60, dtype=np.uint8))
        with self.assertRaises(AbortSignal):
            agent.act(obs)

    def test_probe_seconds_deadline_ends_probe_on_injected_clock(self) -> None:
        class FakeClock:
            def __init__(self) -> None:
                self.now = 100.0

            def __call__(self) -> float:
                return self.now

        clock = FakeClock()
        agent = AdaptiveExplorerAgent(seed=0, probe_seconds=5.0, probe_steps=24, clock=clock)
        obs = make_obs(np.full((80, 120), 60, dtype=np.uint8), dom_state=dom_with_score(0))
        first = agent.act(obs)
        second = agent.act(obs)
        clock.now += 6.0
        agent.act(obs)
        described = agent.describe()
        self.assertEqual(first, KeyAction(keys=(), hold_ms=0))
        self.assertEqual(second, KeyAction(keys=(), hold_ms=0))
        self.assertNotEqual(described["phase"], "probe")
        self.assertLess(described["probe_scored"], 24)


class TestOcrInjection(unittest.TestCase):
    def test_injected_ocr_regions_supply_hud_text(self) -> None:
        calls = []

        def fake_ocr(frame):
            calls.append(frame)
            return [
                SimpleNamespace(
                    text="Score: 42",
                    confidence=0.9,
                    center=lambda: (0.25, 0.75),
                )
            ]

        agent = AdaptiveExplorerAgent(seed=0, probe_steps=4, ocr=fake_ocr)
        obs = make_obs(np.full((80, 120), 60, dtype=np.uint8))
        agent.act(obs)
        described = agent.describe()
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(described["ocr_texts"], ["Score: 42"])
        self.assertEqual(described["last_hud"].get("score"), 42.0)
        self.assertEqual(described["ocr_regions"][0]["center"], [0.25, 0.75])


def _spec_record(
    base,
    axis,
    sign,
    velocity,
    bbox,
    screen_excess=1.0,
    c1=True,
    c5=True,
    preliminary="avatar_mover",
):
    return {
        "base_label": base,
        "label": base + "@80",
        "action": KeyAction(keys=(base[len("key:") :],), hold_ms=80),
        "act": 0,
        "hud_delta": 0.0,
        "moved_fraction": 0.004,
        "localized_motion": True,
        "best_event": {
            "bbox": bbox,
            "area": int((bbox[2] - bbox[0]) * (bbox[3] - bbox[1])),
            "centroid": ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0),
            "velocity": velocity,
            "v_excess": velocity,
            "pos_centroid": None,
            "neg_centroid": None,
            "pos_bbox": None,
            "neg_bbox": None,
            "matched_baseline": False,
        },
        "velocity": velocity,
        "v_excess": velocity,
        "axis": axis,
        "sign": sign,
        "c1": c1,
        "c5": c5,
        "c2": True,
        "c3": True,
        "off_ok": True,
        "speed_est": float(max(abs(float(velocity[0])), abs(float(velocity[1])))),
        "screen_excess": float(screen_excess),
        "matched_baseline": False,
        "preliminary": preliminary,
    }


class TestSpecFixes(unittest.TestCase):
    def test_key_table_invariant_no_non_avatar_mover(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        agent._last_info = {"gray_work": np.zeros((180, 240), dtype=np.uint8)}
        paddle_bbox = (90, 165, 144, 171)
        space_bbox = (100, 100, 112, 116)
        agent._base_order = ["key:ArrowRight", "key:Space"]
        agent._repeat_records = {
            "key:ArrowRight": [
                _spec_record("key:ArrowRight", "x", 1, (48.0, 0.0), paddle_bbox),
                _spec_record("key:ArrowRight", "x", 1, (48.0, 0.0), paddle_bbox),
            ],
            "key:Space": [
                _spec_record(
                    "key:Space",
                    "y",
                    -1,
                    (0.0, -9.0),
                    space_bbox,
                    preliminary="noop_like",
                ),
                _spec_record(
                    "key:Space",
                    "y",
                    -1,
                    (0.0, 0.0),
                    space_bbox,
                    c1=False,
                    c5=False,
                    preliminary="noop_like",
                ),
            ],
        }
        agent._recompute_classifications()
        self.assertEqual(agent._classifications.get("key:Space"), "noop_like")
        self.assertEqual(agent._classifications.get("key:ArrowRight"), "avatar_mover")
        self.assertNotIn("key:Space", agent._key_table)
        self.assertIn("key:ArrowRight", agent._key_table)
        for base in agent._key_table:
            self.assertEqual(agent._classifications.get(base), "avatar_mover")

    def test_static_strip_candidate_rejected_blob_chosen(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        agent._last_info = {"gray_work": np.zeros((180, 240), dtype=np.uint8)}
        strip_bbox = (0, 70, 240, 90)
        blob_bbox = (100, 70, 112, 82)
        agent._base_order = ["key:ArrowLeft", "key:ArrowRight"]
        agent._repeat_records = {
            "key:ArrowLeft": [
                _spec_record("key:ArrowLeft", "x", -1, (0.0, 0.0), strip_bbox),
                _spec_record("key:ArrowLeft", "x", -1, (0.0, 0.0), strip_bbox),
            ],
            "key:ArrowRight": [
                _spec_record("key:ArrowRight", "x", 1, (6.0, 0.0), blob_bbox),
                _spec_record("key:ArrowRight", "x", 1, (6.0, 0.0), blob_bbox),
            ],
        }
        agent._recompute_classifications()
        self.assertIsNotNone(agent._ctrl)
        ctrl_bbox = agent._ctrl["bbox"]
        self.assertLessEqual(int(ctrl_bbox[2]) - int(ctrl_bbox[0]), 40)
        self.assertGreater(float(agent._ctrl["x"]), 90.0)
        self.assertLess(float(agent._ctrl["x"]), 122.0)
        strip_only = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        strip_only._last_info = {"gray_work": np.zeros((180, 240), dtype=np.uint8)}
        strip_only._base_order = ["key:ArrowLeft"]
        strip_only._repeat_records = {
            "key:ArrowLeft": [
                _spec_record("key:ArrowLeft", "x", -1, (0.0, 0.0), strip_bbox),
                _spec_record("key:ArrowLeft", "x", -1, (0.0, 0.0), strip_bbox),
            ]
        }
        strip_only._recompute_classifications()
        self.assertIsNone(strip_only._ctrl)
        self.assertEqual(
            strip_only._servo_action("intercept", "tap", {}),
            KeyAction(keys=(), hold_ms=0),
        )

    def test_unconfirmed_vertical_jump_before_contact(self) -> None:
        # Spike spawns just after probe exit so the median background is
        # established before it appears; it contacts about 20 decisions
        # after spawning at spike_x0=118.
        env = _ScrollEnv(spawn_steps={13}, spike_x0=118)
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        obs = env.obs()
        probe_exit_step = None
        contact_step = None
        post_probe_jump_etas: list[float] = []
        for step in range(1, 61):
            action = agent.act(obs)
            described = agent.describe()
            if probe_exit_step is None and described["phase"] != "probe":
                probe_exit_step = step
            is_jump = (
                isinstance(action, KeyAction)
                and bool(action.keys)
                and action.keys[0] in ("Space", "ArrowUp")
            )
            if (
                is_jump
                and probe_exit_step is not None
                and step > probe_exit_step
                and contact_step is None
                and env.spike_x is not None
            ):
                gap = (float(env.spike_x) + 3.0) - 33.0 - 8.0
                post_probe_jump_etas.append(gap / 4.0)
            if env.spike_x is not None and env.spike_x - 4 < 38 and contact_step is None:
                contact_step = step
            obs = env.step(action)
            if env.cleared >= 1 or env.deaths >= 1:
                break
        self.assertIsNotNone(probe_exit_step)
        self.assertIsNotNone(contact_step)
        self.assertTrue(post_probe_jump_etas)
        lead = float(agent._jump_lead_base())
        self.assertTrue(
            any(1.0 <= float(eta) <= lead for eta in post_probe_jump_etas),
            post_probe_jump_etas,
        )
        for key in ("Space", "ArrowUp"):
            if key in agent._classifications:
                self.assertNotEqual(agent._classifications.get("key:" + key), "avatar_mover")
        latch_agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        latch_agent._last_info = {"gray_work": np.zeros((120, 220), dtype=np.uint8)}
        latch_agent._base_order = ["key:Space"]
        latch_agent._repeat_records = {
            "key:Space": [
                _spec_record(
                    "key:Space",
                    "y",
                    -1,
                    (0.0, -9.0),
                    (28, 86, 38, 100),
                    screen_excess=5.0,
                    c1=False,
                    c5=False,
                    preliminary="noop_like",
                )
            ]
        }
        latch_agent._classifications = {"key:Space": "noop_like"}
        latch_agent._jump_airtime = 25.0
        self.assertEqual(float(latch_agent._jump_lead_base()), 12.0)
        self.assertEqual(float(latch_agent._effective_lead("tap")), 11.0)
        self.assertEqual(float(latch_agent._effective_lead("hold")), 13.0)
        latch_agent._hazard_eta = 3.0
        latch_agent._hazard_track = {"id": 42, "x": 60.0, "y": 94.0, "vx": -4.0, "vy": 0.0}
        first = latch_agent._survival_action({})
        self.assertEqual(first, KeyAction(keys=("Space",), hold_ms=80))
        second = latch_agent._survival_action({})
        self.assertEqual(second, KeyAction(keys=(), hold_ms=0))

    def test_servo_does_not_starve_at_40px(self) -> None:
        agent = AdaptiveExplorerAgent(seed=0, probe_steps=24, probe_seconds=1000.0)
        agent._phase = "real_time"
        agent._last_info = {"gray_work": np.zeros((180, 240), dtype=np.uint8)}
        agent._classifications = {
            "key:ArrowLeft": "avatar_mover",
            "key:ArrowRight": "avatar_mover",
        }
        agent._key_table = {
            "key:ArrowLeft": {
                "axis": "x",
                "sign": -1,
                "speed_tap": 48.0,
                "speed_hold": 150.0,
                "bbox": (33, 85, 87, 95),
                "home_cy": None,
                "kind": "key",
                "key": "ArrowLeft",
                "mouse_dx": 0,
                "mouse_dy": 0,
                "provisional": False,
            },
            "key:ArrowRight": {
                "axis": "x",
                "sign": 1,
                "speed_tap": 48.0,
                "speed_hold": 150.0,
                "bbox": (33, 85, 87, 95),
                "home_cy": None,
                "kind": "key",
                "key": "ArrowRight",
                "mouse_dx": 0,
                "mouse_dy": 0,
                "provisional": False,
            },
        }
        agent._ctrl = {
            "x": 60.0,
            "y": 90.0,
            "vx": 0.0,
            "vy": 0.0,
            "bbox": (33, 85, 87, 95),
            "area": 540,
            "hits": 10,
            "misses": 0,
            "axis": "x",
            "full_axis_size": 54.0,
        }
        agent._target = {
            "id": 1,
            "x": 100.0,
            "y": 90.0,
            "vx": 0.0,
            "vy": 0.0,
            "bbox": (94, 85, 106, 95),
            "area": 120,
            "hits": 10,
            "misses": 0,
        }
        deadband = max(3.0, 0.35 * 54.0)
        pattern = [4.5, -0.75, 2.62, -1.69]
        presses = 0
        decisions = 0
        while decisions < 30:
            if abs(100.0 - float(agent._ctrl["x"])) <= deadband:
                break
            decisions += 1
            agent._ctrl["vx"] = pattern[decisions % len(pattern)]
            action = agent._servo_action("intercept", "tap", {})
            if key_of(action) == "ArrowRight":
                presses += 1
                agent._ctrl["x"] = float(agent._ctrl["x"]) + 6.0
                old = agent._ctrl["bbox"]
                agent._ctrl["bbox"] = (int(old[0]) + 6, int(old[1]), int(old[2]) + 6, int(old[3]))
        self.assertGreaterEqual(decisions, 3)
        self.assertGreaterEqual(presses / float(decisions), 0.8)
        self.assertLessEqual(abs(100.0 - float(agent._ctrl["x"])), deadband)


if __name__ == "__main__":
    unittest.main()
