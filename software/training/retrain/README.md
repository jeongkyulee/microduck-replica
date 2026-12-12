# Retrain for duck-1372 (heavier head)

This folder holds the retraining of the card's six non-roller behaviours for the
built duck (duck-1372). It weighs 840 g against the 737 g sim model, and its
extra head mass sits at the front, near the camera.

## What changed in the code

| Where | What |
|---|---|
| `src/mjlab_microduck/robot/microduck_constants.py` | `HEAD_PAYLOAD_*`: a 65 g point mass (`head_payload` body) welded to the head. At HOME it sits 4.0 cm forward and 23.6 cm up, with the camera at 4.9 cm. It is added to every robot spec except the ball. Set `HEAD_PAYLOAD_MASS = 0.0` to get the stock model back. |
| `src/mjlab_microduck/tasks/microduck_velocity_env_cfg.py` | `add_head_payload_randomization(cfg)` randomizes the payload. Mass is 50–80 g, fixed per env. CoM moves ±1 cm forward/back, ±0.5 cm sideways and ±0.6 cm up/down, re-drawn every reset. Ranges: `HEAD_PAYLOAD_MASS_RANGE` and `HEAD_PAYLOAD_COM_RANGES`. |
| sitstand / ground_pick / roulade / ball_kick cfgs | Each calls `add_head_payload_randomization(cfg)`. These cfgs are standalone, so each needs the call. |
| `tasks/__init__.py`, `microduck_ball_kick_env_cfg.py` | New task `Mjlab-BallKickLeft-Flat-Backlash-MicroDuck` (`kick_foot="left"`). Its RL cfg is `MicroduckBallKickLeftRlCfg`, logging to `ball_kick_left`. |
| `tests/test_head_payload_cfg.py` | Locks in the payload position and mass, the DR wiring on all 6 tasks, and the left-kick registration. |

To change the head estimate, edit `HEAD_PAYLOAD_MASS`, `HEAD_PAYLOAD_WORLD_POS`
and the two ranges, run `tests/test_head_payload_cfg.py`, then retrain.
A running training has already read its cfg, so it won't see the edit.

## The runs

`run_all.sh` trains these one at a time. A 4096-env run uses ~17 GB of the
RTX 5090's 32 GB, so three in parallel ran out of memory.

| Name | Task | Iters | Envs | Card model it replaces |
|---|---|---|---|---|
| walk | Mjlab-VelStand-Rough-Backlash-MicroDuck | 9600 | 2560 | walk |
| sitstand | Mjlab-SitStand-Flat-MicroDuck | 10000 | 4096 | sitstand |
| ground_pick | Mjlab-GroundPick-Flat-Backlash-MicroDuck | 10000 | 4096 | ground_pick |
| roulade | Mjlab-Roulade-Flat-MicroDuck | 10000 | 4096 | roulade |
| kick_right | Mjlab-BallKick-Flat-MicroDuck | 10000 | 4096 | kick_right |
| kick_left | Mjlab-BallKickLeft-Flat-Backlash-MicroDuck | 10000 | 4096 | kick_left |

The iteration counts and backlash/plain variants match the card models in
`pretrained_models.json`. The four roller tasks are skipped because this duck
has no roller feet.

```bash
setsid nohup retrain/run_all.sh > retrain/runner.log 2>&1 < /dev/null &   # start (from software/training)
cat retrain/status.txt                    # START/END per run, with exit codes
grep "Learning iteration" retrain/walk.log | tail -1; grep ETA retrain/walk.log | tail -1
```

Each run writes its checkpoints to `logs/rsl_rl/<experiment>/<date>_<run>/model_*.pt`.
The experiments are `velstand`, `microduck_sitstand`, `ground_pick`,
`microduck_roulade`, `ball_kick_right` and `ball_kick_left`.
`logs/_aborted-2026-12-12/` holds the smoke and aborted runs from setup day.
They are safe to delete.

Per-run logs, `status.txt` and `archive/` are git-ignored.

## After training

1. Check each run: every penalty `Episode_Reward/*` stays ≤ 0, the main task
   term grows, and `nan_state` stays at 0.
2. Watch it in sim: `uv run play <TASK> --checkpoint-file logs/rsl_rl/.../model_XXXX.pt`.
3. Export: `uv run scripts/export.py <TASK> --checkpoint-file logs/rsl_rl/.../model_XXXX.pt --onnx-file <name>.onnx`.
   It bakes in the obs normalizer, so never hand-convert a checkpoint.
4. Rehearse on CPU with `scripts/infer_policy.py`, then test on the real duck
   while holding it.
