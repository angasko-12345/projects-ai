# Issue #15: pixel-PPO boundary study (negative result)

Status: **negative engineering milestone, 2026-12-15.** Controlled-game CPU
pixel-PPO did not produce a learning curve on either game. Issue #15 is not
closed by this document. Raw pilot points:
`experiments/issue15_ppo_boundary_results.json`.

## What was attempted

Two of our own browser games, each trained in an exact Python mirror and each
validated against the live page in Edge:

- **Tetris** (`games/web/tetris.html` + `training/tetris_teacher.py`): 7 key
  actions, gravity every 8 decisions, BC warm start, five seed-0 PPO pilots.
- **Breakout** (`games/web/breakout.html` + `training/breakout_mirror.py`):
  3 actions (`NOOP`/`LEFT`/`RIGHT`), 4 physics ticks per decision, from
  scratch, two seed-0 PPO pilots.

Both mirrors are pixel-exact: `tests/test_tetris_live.py` and
`tests/test_breakout_live.py` compare mirror frames with live Edge screenshots
and assert array equality. Hardware is a Ryzen 5 4600G with CPU-only torch;
the 84x84 CNN mirror runs at roughly 100-130 steps/s, and live Edge at about
10 steps/s (key press plus screenshot).

## Results

Tetris: BC warm start, greedy eval of 10 episodes x 400 actions on fixed
seeds 100-109. Every pilot starts at 0.5 lines / 476 score.

| pilot | change | iterations | mid | final |
|---|---|---|---|---|
| 1 | original reward, critic warm-up 5, lr 2.5e-4, 4 epochs | 100 | 0.0 / 331 | 0.0 / 171 |
| 2 | delta shaping + terminal penalty, lr 1e-4, 2 epochs | 30 | 0.4 / 495 | 0.1 / 383 |
| 3 | + score-aligned reward, critic warm-up 8 | 30 | 0.4 / 527 | 0.2 / 494 |
| 4 | score-aligned, full budget | 100 | 0.5 / 554 | 0.2 / 471 |
| 5 | + teacher-potential shaping | 30 | 0.5 / 515 | 0.2 / 385 |

References: uniform-random policy 0.0 lines / 221 score (20 episodes);
scripted Dellacherie planner 111.7 lines / 86,271 score (3 episodes,
privileged); 3x random score bar 664.

Breakout: from scratch, greedy eval of 20 episodes x 1000 decisions on fixed
seeds 100-119. Uniform-random reference: 4.15 bricks.

| pilot | change | iterations | start | mid | final |
|---|---|---|---|---|---|
| A | entropy 0.01, lr 2.5e-4 | 100 | 7.50 bricks | 7.00 | 7.00 |
| B | entropy 0.05, lr 1e-4 | 30 | 7.50 bricks | 7.00 | 7.50 |

Two additional from-scratch controls cleared **zero lines**: key-level Tetris
PPO after 15,360 steps, and placement-level Tetris PPO (40-way masked macro
action, one decision per locked piece) after 20,480 pieces.

## Findings

- No pilot ended above its own start. The best mid point (Tetris pilot 4,
  554 score) is +16% over the BC start and still below the 664 bar; it did not
  hold to the end.
- Critic warm-up removed the catastrophic early drop (pilot 1's 171). After
  that, finals cluster near 471-494 regardless of reward variant.
- Aligning the reward with the page score and adding potential-based teacher
  shaping changed neither the shape nor the ceiling.
- Breakout entropy collapses from 1.10 to 0.14 and the policy freezes at
  exactly 7 bricks / 134 decisions on every eval seed; raising the entropy
  coefficient keeps entropy at ~1.09 but stops learning entirely.
- The common bottleneck is sample-efficient credit assignment from pixels:
  a single CPU env, 512-decision batches and a small CNN give weak, noisy
  advantages, and the policy settles into a deterministic local optimum.

## Why Tier 1 VLM and Tier 2 DAgger/BC outperformed CPU pixel PPO here

- **Tier 1 (VLM planner)** uses a pretrained multimodal model plus DOM/text
  state. It needs no task-specific training and no sample budget at all; its
  cost is per-decision inference, not a learning curve.
- **Tier 2 DAgger/BC** is supervised imitation of a scripted teacher: every
  visited frame carries a dense action label, so there is no long-horizon
  credit assignment and no exploration problem. The live DAgger/BC policy is
  reported at `lines=2, score=732` in the task thread (not re-measured here).
- **PPO from pixels** must discover paddle control (Breakout) or placement
  sequences (Tetris) from a scalar reward. The 50k-decision budgets here are
  orders of magnitude below the Atari-scale millions of frames that pixel PPO
  is known to need, and there is no replay, no pretraining and no parallel
  envs on this CPU budget. All three facts point the same way: PPO is the
  wrong tool at this scale, not a broken one.

## What is kept

- `games/web/breakout.html`, `training/breakout_mirror.py`,
  `environment/browser_breakout.py`, `training/breakout_ppo.py` and their
  tests, including the live Edge pixel-parity proof.
- The Tetris critic warm-up, start/mid/final eval schedule, multi-seed report
  writer and step-locked live evaluator, with tests.
- The full UGA suite stays green; checkpoints and CSV telemetry are
  gitignored.

This is a boundary, not a capability claim: no pixel-PPO policy from this work
is presented as having learned the game.

## Reproducing

```bat
cd universal-game-agent
:: Tetris warm start
python -m training.tetris_teacher --episodes 40 --max-pieces 120 --out data/bc_teacher
python -m training.bc_policy --data data/bc_teacher --per-class 3000 --noop-ratio 1.0 --epochs 25 --out checkpoints/bc/teacher.pt
:: Tetris pilot (repeat with the reward flags of each row)
python -m training.tetris_ppo_curve --bc-checkpoint checkpoints/bc/teacher.pt --seeds 0 --iterations 30 --eval-at 15 --critic-warmup 8 --learning-rate 1e-4 --epochs 2 --reward-score 0.1 --out-dir checkpoints/tetris_ppo_pilot5
:: Breakout pilot
python -m training.breakout_ppo --seeds 0 --iterations 100 --eval-at 50 --eval-episodes 20 --out-dir checkpoints/breakout_pilot
```
