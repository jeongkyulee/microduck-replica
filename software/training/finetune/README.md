# Fine-tune the card policies for the heavier head (duck-1372)

This is a faster alternative to `retrain/`, which trains from scratch. It
starts from kissqy's V167 HD1910 card policies and adapts them to the 50–80 g
front-of-head payload described in `retrain/README.md`.

## Starting points

| Name | Source | Start iter | What is recovered |
|---|---|---|---|
| walk | `policies/walk/policy.onnx` | 9599 | actor only |
| sitstand | `policies/sitstand/policy.onnx` | 9999 | actor only |
| ground_pick | `policies/ground_pick/policy.onnx` | 9999 | actor only |
| roulade | `policies/roulade/policy.onnx` | 9999 | actor only |
| kick_left | `policies/kick_left/policy.onnx` | 9999 | actor only |
| kick_right | `checkpoint.pt` inside `models/67ad…/export-data.zip` of `console/updates/Microduck-Robotd-FT6-R17.tar.gz` | 9999 | full (actor + critic + optimizer) |

- **Source:** all files come from github.com/kissqy/Microduck-kissqy at
  commit `525a215a`, under `microduck-hd1910/firmware/`. Their sha256 values
  match `training-studio/training_studio/pretrained_models.json`.
- **License:** personal, non-commercial. That is why `kissqy_onnx/` is
  git-ignored. Don't redistribute it.
- **Conversion:** `scripts/onnx_to_checkpoint.py` turns each source into
  `logs/rsl_rl/<experiment>/kissqy_init/model_<iter>.pt`.
- **ONNX recovery:** the export graph is Sub(mean) → Div(std + 0.01) →
  61-512-256-128-14 ELU MLP, so the actor and its obs normalizer come back
  exactly. Checked against kick_right's real checkpoint: max difference 2e-6.
- **What ONNX cannot give back:**
  - The action std. It is set to 0.25; kick_right ended at 0.22–0.35.
  - The critic. It starts fresh.
- **Safety:** the downloaded `checkpoint.pt` is read with `weights_only=True`
  and re-saved, so the trainer never unpickles a third-party file.
- **Curriculum:** the step counter is set to (iter + 1) × 24, so curricula
  resume at their final stage.

## How the fine-tune runs

- `MicroduckOnPolicyRunner.load()` sees the `microduck_actor_only` flag. It
  then loads only the actor and leaves the critic and optimizer fresh.
- `MICRODUCK_ACTOR_FREEZE_ITERS=N` keeps the actor fixed for the first N PPO
  updates, so the fresh critic learns the value function first.
  - Actor gradients are zeroed and the weights restored after each update.
  - KL stays exactly 0, so the adaptive learning rate doesn't drift.
  - At unfreeze, the actor's Adam state is dropped and the learning rate reset.
    The first attempt skipped this: Adam's step count kept advancing on the
    zeroed grads, so the first real steps were 3–6× too big and the actions
    exploded (action_rate_l2 ≈ −5e4). That run is in
    `archive/walk_exploded.log`; `tests/test_actor_freeze.py` guards against
    a repeat.
- **Defaults:** 1500 iterations per task with a 100-update freeze. kick_right
  has its real critic, so it skips the freeze.
  - Override with `ITERS=… FREEZE=… finetune/run_finetune.sh`.

```bash
setsid nohup finetune/run_finetune.sh > finetune/runner.log 2>&1 < /dev/null &   # from software/training
cat finetune/status.txt
```

- **Where results go:** `logs/rsl_rl/<experiment>/<date>_finetune/`.
- **Don't overlap with `retrain/`:** a 4096-env run takes ~17 GB of the 32 GB
  GPU, so run one of them at a time.

## Baseline: the card walk policy, unchanged, on the heavier head

80 iterations, 512 envs, actor frozen, so this is pure evaluation. The policy
still sampled with std 0.25, so rewards are noisier than in deployment.

- **Survival:** episodes averaged ~908 of ~1000 steps. Most hit the time-out;
  some ended `fallen_too_long`.
- **Weak spots:** `head_pose_bias` −0.45, `body_ang_vel` −0.36 and
  `fallen_tax` −0.16. In plain words, the head droops, the body wobbles more,
  and the duck sometimes fails to get back up. That is what the fine-tune
  should fix.

Logs from this setup day are in `logs/_finetune_tests/`.

## Roulade follow-up: neck after landing

The roulade landing rewards score the legs only, so the neck is free once the
roll completes. The card policy left it at random angles. With the
front-of-head payload, the fine-tune (`2026-12-12_17-21-49_finetune`) learned to
park the head turned about 139° backwards as a counterweight. Measured at the
end of 64 episodes: `head_yaw` was 2.42 rad (std 0.03), `neck_pitch` −0.75 and
`head_pitch` −1.22.

The fix is `roulade_neck_pose_after_roll`, weight `ROULADE_NECK_POSE_WEIGHT`
(1.5). It scores the neck back at HOME, half linear and half Gaussian, behind
the same completion gate as the landing annuity. Tests are in
`tests/test_roulade_neck_pose.py`.

The term is in the roulade cfg from the start of the HD-1910 fine-tune (below),
so no separate follow-up run is needed.

## Actuator: HD-1910, not XL330

The duck runs Feetech HD-1910 servos. The base tasks simulate the Dynamixel
XL330 (`motor_name="xl330"`, `kp_fw=200`). The card policies were trained on the
LuwuDynamics 1910 M6 BAM model (`kp_fw=5`; see `src/mjlab_microduck/robot/hd1910/`).

The first fine-tune round ran on XL330 by mistake. Its runs are archived in
`logs/_xl330_finetune/` and its logs in `finetune/archive/xl330/`. Run
deterministically with 512 envs for 1000 steps, the card policies fail far more
often on XL330:

| Card policy | XL330: episodes ending in a fall | HD-1910: episodes ending in a fall |
|---|---|---|
| walk (VelStand-Rough-Backlash) | 77% | 8% |
| ground pick | 81% | 5% |

`run_finetune.sh` now trains the `<task>-HD1910` twins. These are registered in
`tasks/__init__.py` (`HD1910_TWIN_TASKS`) using `use_hd1910_actuators`. Backlash
models keep encoder-through-backlash feedback. The run name is
`finetune_hd1910`. Tests are in `tests/test_hd1910_twins.py`.

The paused from-scratch retrain (`retrain/`) also used XL330, so it should not
be resumed as-is.

## eval/ — headless checks (2026-12-13)

Run from `software/training` with `uv run --frozen python finetune/eval/<script> <TASK> <CKPT> ...`.

| Script | What it measures |
|---|---|
| `survive.py TASK CKPT STEPS` | fraction of episodes ending in a fall (512 envs, curricula off) |
| `rise_probe.py` | sit 3 s → stand command: stand success and lowest head height (head-plant check) |
| `getup_probe.py TASK CKPT [s]` | every env starts lying down, zero command: % upright within N s. `VIN=6.6` fixes battery voltage |
| `push_probe.py TASK CKPT` | stand 2 s, one push of 0.3/0.5/0.7/0.9 m/s front/back/left/right, % falls |

Walk results so far (HD-1910 twin; card = kissqy_init/model_9599, ft = 12-12 finetune model_11098):
- survive, normal: card 7%, ft 3% · `-Robust` task (delay 2–8, 6.8–8.2 V, pushes ±0.5): card 35%, ft 27%
- getup (10 s): card 85%, ft 88% (also at 7.0 V / 6.6 V)
- push falls at 0.5 / 0.7 / 0.9 m/s: card 1% / 10% / 75%, ft 5% / 20% / 60%
- robust (12-13 `robust_hd1910` model_12097, resumed from ft with delay 2–8, 6.8–8.2 V, pushes ±0.5, 1000 it):
  survive normal 2%, `-Robust` 5% · getup 86% (median 0.6 s) · push falls 0% / 1% / 6% / 32% at 0.3 / 0.5 / 0.7 / 0.9 m/s

## Robust walk on the card (2026-12-13)

`export_robust/walk.onnx` → `sd_package_robust/` (card metadata from the original
walk dir). Studio library id `64a2626d7dda420fa928742db2f197d9`, named
"밀어도 잘 버티는 걷기 (HD-1910, 12-13)". The card `robotd.toml` walk slot points to it;
the backup is `robotd.toml.before-robust-walk` (undo: `sudo bash sd_package_robust/rollback.sh`).
The other five slots stay on the 12-12 fine-tune.

The card calibration also limits `head_yaw` to ±90° (was ±170°; backup
`hd1910-calibration.toml.before-yaw-limit`). The 12-12 roulade fine-tune parked the head about 139° back.

## Low-CoM walk + side-roll get-up (2026-12-13 evening)

- `-HD1910-Low` (`_low_walk`): robust walk + `trunk_height_upright_gaussian` (target 0.103 m, w 1.5).
  Run `low_hd1910` model_13096: trunk 11.9 → 10.3 cm, knees ~6° → ~36°, tilt unchanged.
  Survive normal 4%, robust 4%; getup 82%; push falls 0/0.5/5/20% at 0.3/0.5/0.7/0.9 m/s.
- `GetUpSide` (`_getup_side`): all episodes start lying, zero commands, 6.4–7.6 V.
  Rewards: `getup_roll_toward_head` (sign(head_yaw)·w_z while fallen, 90° budget),
  `getup_head_turn`, `head_yaw_soft_limit`. At w 2.0/0.5 the policy ignored them (in sim it pops up
  in ~0.6 s even at 5 V). At 6.0/1.5 (`getup_side2_hd1910` model_13250): 84% up in 4 s;
  39% of rises roll toward the head (`eval/getup_style.py`).
- On the card (`sd_package_low_getup/install.py`): low walk is the walk slot (backup
  `robotd.toml.before-low-walk`). The get-up is only a Studio library entry (walk slot) for manual tests.
  robotd runs skills only while the policy is driving, so get-up as a skill is not wired yet.
- 12-13 20:30 (user): reverted on the card. Walk slot back to the robust walk; the two new entries moved to `/var/lib/microduck-studio/models-hold/` (move back into `models/` and rerun the walk-line edit to restore).

## Back get-up + real-robot settings (2026-12-13 night)

- `GetUpBack` (`_getup_back`): every episode starts flat on the back (the get-up-side model got
  0% up from there in 3 s, matching the real robot). Adds `getup_back_rise_block` (−4 for sitting
  straight up before reaching side/belly) and a π roll budget. `getup_back_hd1910` model_14000:
  84% up in 6 s from the back, 98% of rises roll toward the head. Face-down still ~92% (model_13500).
  On the card as a Studio library entry "등에서 굴러 일어나기 시험용" (walk slot, manual test only).
- Card `robotd.toml` had `action_scale = 0.7` (walking) since the kissqy factory config, plus the default
  `voltage_adapt = true`. The models are trained at 1.0 without voltage scaling, so set to
  `action_scale = 1.0`, `voltage_adapt = false` (backup `robotd.toml.before-scale-1`). Likely part of
  the "sim strong, real weak" gap (sim pops up / rolls over in 0.4–0.6 s; real can't).
- Roulade sim check (`eval/roulade_probe.py`): 80% over in 0.36 s; a heavier head still goes over
  (145 g: 87%) but lands upright less (47%). head_yaw max ~73–81°, so the ±90° clamp is not the cause.
