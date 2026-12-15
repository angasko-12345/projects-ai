"""Live Edge validation of a trained Tetris key policy.

Two modes, both recorded in the report:

- ``locked``: the page is paused and one gravity tick runs every
  ``gravity_every`` decisions through ``window.__uga.step(1)``. The same action
  sequence is replayed in the Python mirror, so the final lines/score must
  match the page exactly -- a parity assertion, not a vibe check.
- ``realtime``: the page's own clock drives gravity (``paused=0``), a normal
  Edge episode. There is no parity claim here: the timing model differs from
  the mirror's decision-counted gravity, so only lines/score are recorded.

Playwright is optional and imported lazily by the bridge; without a browser
this module raises :class:`~environment.browser_env.BrowserUnavailableError`.

    python -m training.tetris_live_eval \
        --checkpoint checkpoints/tetris_ppo_3seed/seed-0/ppo.pt \
        --seed 100 --episodes 2 --mode both --channel msedge
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from agent.fast_policy import FastPolicyAgent
from environment.browser_tetris import TetrisBrowserEnv, tetris_action_index
from training.tetris_teacher import TetrisGame


def replay_mirror(actions: list[int], *, seed: int, gravity_every: int) -> dict:
    """Replay an action sequence in the mirror and return its final state.

    This is the deterministic half of the locked parity check: the page owns
    the action list, the mirror only re-simulates it.
    """
    if gravity_every <= 0:
        raise ValueError(f"gravity_every must be positive, got {gravity_every!r}")
    game = TetrisGame(seed)
    for index, action in enumerate(actions):
        game.apply_action(action)
        if (index + 1) % gravity_every == 0:
            game.gravity()
        if game.game_over:
            break
    return {"lines": game.lines, "score": game.score, "game_over": game.game_over}


def _locked_episode(
    agent: FastPolicyAgent,
    env: TetrisBrowserEnv,
    *,
    seed: int,
    max_actions: int,
    gravity_every: int,
) -> dict:
    observation, _info = env.reset(seed=seed)
    agent.reset()
    actions: list[int] = []
    started = time.perf_counter()
    for step in range(max_actions):
        action = agent.act(observation)
        index = tetris_action_index(action)
        observation, _reward, terminated, truncated, info = env.step(index)
        actions.append(index)
        if (step + 1) % gravity_every == 0 and not (terminated or truncated):
            env.advance(1)
            observation = env.observe()
        if terminated or truncated:
            break
    elapsed = time.perf_counter() - started
    mirror = replay_mirror(actions, seed=seed, gravity_every=gravity_every)
    return {
        "mode": "locked",
        "seed": seed,
        "actions": len(actions),
        "page_lines": int(info["lines"]),
        "page_score": int(info["score"]),
        "mirror_lines": mirror["lines"],
        "mirror_score": mirror["score"],
        "parity": (int(info["lines"]), int(info["score"])) == (mirror["lines"], mirror["score"]),
        "wall_clock_s": round(elapsed, 3),
        "actions_per_s": round(len(actions) / elapsed, 1) if elapsed else None,
    }


def _realtime_episode(
    agent: FastPolicyAgent,
    env: TetrisBrowserEnv,
    *,
    seed: int,
    max_actions: int,
    tick_ms: int = 0,
) -> dict:
    observation, _info = env.reset(seed=seed)
    agent.reset()
    started = time.perf_counter()
    steps = 0
    info: dict = {}
    for _ in range(max_actions):
        action = agent.act(observation)
        decision_started = time.perf_counter()
        observation, _reward, terminated, truncated, info = env.step(tetris_action_index(action))
        steps += 1
        if tick_ms:
            time.sleep(max(0.0, tick_ms / 1000.0 - (time.perf_counter() - decision_started)))
        if terminated or truncated:
            break
    elapsed = time.perf_counter() - started
    return {
        "mode": "realtime",
        "seed": seed,
        "actions": steps,
        "page_lines": int(info.get("lines", 0)),
        "page_score": int(info.get("score", 0)),
        "game_over": bool(info.get("game_over", False)),
        "wall_clock_s": round(elapsed, 3),
        "actions_per_s": round(steps / elapsed, 1) if elapsed else None,
    }


def evaluate(
    checkpoint: str | Path,
    *,
    seeds: list[int],
    mode: str = "both",
    max_actions_locked: int = 200,
    max_actions_realtime: int = 200,
    gravity_every: int = 8,
    headless: bool = True,
    channel: str | None = None,
    executable_path: str | None = None,
    viewport: tuple[int, int] = (500, 460),
) -> dict:
    """Run the requested live modes for each seed and return a JSON-safe report."""
    if mode not in {"locked", "realtime", "both"}:
        raise ValueError(f"mode must be locked, realtime or both, got {mode!r}")
    agent = FastPolicyAgent.from_checkpoint(checkpoint)
    episodes = []
    for seed in seeds:
        if mode in {"locked", "both"}:
            env = TetrisBrowserEnv(
                seed=seed,
                paused=True,
                headless=headless,
                channel=channel,
                executable_path=executable_path,
                viewport=viewport,
            )
            try:
                episodes.append(
                    _locked_episode(
                        agent,
                        env,
                        seed=seed,
                        max_actions=max_actions_locked,
                        gravity_every=gravity_every,
                    )
                )
            finally:
                env.close()
        if mode in {"realtime", "both"}:
            env = TetrisBrowserEnv(
                seed=seed,
                paused=False,
                headless=headless,
                channel=channel,
                executable_path=executable_path,
                viewport=viewport,
            )
            try:
                episodes.append(
                    _realtime_episode(agent, env, seed=seed, max_actions=max_actions_realtime)
                )
            finally:
                env.close()
    return {
        "checkpoint": str(checkpoint),
        "gravity_every": gravity_every,
        "episodes": episodes,
        "all_locked_parity": all(
            entry["parity"] for entry in episodes if entry["mode"] == "locked"
        ),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Live Edge validation of a Tetris PPO policy.")
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--seed", type=int, nargs="+", default=[100])
    parser.add_argument("--episodes", type=int, default=1, help="seeds per checkpoint")
    parser.add_argument("--mode", choices=("locked", "realtime", "both"), default="both")
    parser.add_argument("--max-actions-locked", type=int, default=200)
    parser.add_argument("--max-actions-realtime", type=int, default=200)
    parser.add_argument("--gravity-every", type=int, default=8)
    parser.add_argument("--channel", default=None, help="browser channel, e.g. msedge")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--out-json", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = evaluate(
        args.checkpoint,
        seeds=args.seed[: args.episodes],
        mode=args.mode,
        max_actions_locked=args.max_actions_locked,
        max_actions_realtime=args.max_actions_realtime,
        gravity_every=args.gravity_every,
        headless=not args.headed,
        channel=args.channel,
    )
    if args.out_json:
        path = Path(args.out_json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
