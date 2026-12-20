# lowpose — lower stance, lowered head, steady standing (2026-12-15/16)

Why: the real duck (heavy head, 50–120 g extra) can't get up from its back,
falls after kicks, and trembles when standing still.

Task: `Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose`
(`tasks/__init__.py`: `_low_pose` → `_head120` + `_steady_stand`).

Changes vs head120 walk:
- trunk height target 0.110 m (was ~0.119), `trunk_height_low` w=1.5 std 0.01
- zero head command = HOME + (neck +0.50, head_pitch +0.85) rad
  (head CoM −2 cm, face ~20° down; runtime/obs layout unchanged)
- `stand_still` (+2.0): trunk sway (angular speed, var 4) × trunk drift (xy speed, var 0.02)
  Gaussians, only at zero command AND upright (0 while fallen). A first version with
  leg joint-speed / action-change factors read exactly 0 in training (PPO exploration
  noise std ~0.23 rad swamps them) and was replaced after ~6 min.
- `stand_feet_lifted` (−0.5 per foot) at zero command AND upright
- standing envs 40 % (was 25 %)
- motor strength: kp scale 0.75–1.10 per robot (`randomize_motor_strength`),
  battery 6.0–7.8 V (vin_min 5.6)
- unchanged from head120: payload 50–120 g, delay 2–8 steps, pushes ±0.5 m/s

Pre-change sim probe at zero command (`finetune/eval/stand_jitter.py`):

| ckpt | leg Δaction/step | leg joint speed | trunk ang speed | foot lift-offs/s |
|---|---|---|---|---|
| walk_getup3 12500 (old card) | 0.0170 | 0.148 | 0.320 | 1.41 |
| head120 13999 (card now) | 0.0149 | 0.058 | 0.193 | 0.73 |

Run: `queue.sh` (2560 envs, 2000 iters from head120 model_13999), run-name
`lowpose_steady`, log `logs/walk.log`. First attempt (without the steady terms)
was stopped at ~5 min and deleted.

Next: eval (stand_jitter, walk_eval, height_probe) → kicks in the same pose
(softer kick, CoM over support foot, landing) → package/install.

## Real-duck log findings (SD card, 2026-12-16)

From `/var/log/duck-diag/51-5678fa63.jsonl` + syslog (head120 walk 9b3825ae on the card):
- runtime target low-pass was ACTIVE: `active_target_filters` head 0.5 / legs 0.7
  (robotd default; robotd.toml had no keys). Training is unfiltered.
  → card robotd.toml now has `"head_lowpass" = 1.0`, `"legs_lowpass" = 1.0`
  (backup `robotd.toml.before-lowpass-off`, script `lowpass_off.sh`-style edit).
- lying on the back: policy running, head yaw ~+0.8 rad (it knows it is down), legs
  pinned near joint limits (right hip_pitch 1.56 of 1.57), barely moving;
  `command_clamps_total` +235 per 2 s snapshot (upright: ~5). Temps 40 °C, 7.7 V: no overload.
- every kick start logs "joint targets clamped" (head_yaw, neck_pitch, hip_yaw/pitch).
- sim ctrlrange is ±10 rad (targets never clamped); card clamps targets to the
  calibration limits (`eval/card_hd1910-calibration.toml`; ankle ±1.22 vs sim ±1.57,
  head_yaw ±1.57 vs ±2.97, head_roll ±0.35 vs ±0.44, neck_pitch max 1.22 vs 1.05).
- sim back get-up of head120 walk with card clamp/filter (`getup_style.py REAL=… FILT=1`):
  plain 90 %, filter 88 %, clamp 75 %, both 81 %.

Next: continue training with targets clamped to the card limits (+ limit-pinning cost while fallen).

## Results (sim, 2026-12-16)

Stage 1 `lowpose_steady/model_15998`, stage 2 `lowpose_cardlimits/model_16997`
(card clamp + leg pinning cost, 1000 iters). Card-clamped evals (`eval_clip_compare.txt`,
CardLimits task; getup with `REAL=` clamp, `eval.txt` / `eval_cardlimits.txt`):

| | head120 (card) | stage 1 | stage 2 |
|---|---|---|---|
| trunk z (m) | 0.119 | 0.110 | 0.109 |
| stand: trunk ang speed (rad/s) | 0.222 | 0.033 | 0.045 |
| stand: leg action rms / peak freq | 0.065 / 1.8 Hz | 0.013 / 22 Hz (chatter) | 0.019 / 0.2 Hz |
| back get-up, clamp | 77 % | 84 % | 83 % |
| back get-up, clamp + kp 0.75 + 6.0 V | 78 % (1.7 s) | 76 % (1.0 s) | 75 % (0.9 s) |
| face-down get-up, clamp | 83 % | 84 % | 88 % |
| push 0.5 / 0.7 / 0.9 m/s falls | 6 / 24 / 74 % | 3 / 18 / 74 % | 8 / 23 / 59 % |

Stage 2 removed the 22 Hz stand chatter; push/get-up within probe noise (±4 %).
Next stage: `queue_headfwd.sh` (head forward while walking) from stage 2.

## 2026-12-16 evening: HeadFwd v1 results (card-clamped evals)
| | stage 2 (cardlimits) | HeadFwd v1 |
|---|---|---|
| head standing (neck, head_pitch) target 0,0 | -0.57, +0.87 (target was +0.50,+0.85) | **-0.63**, +0.09 |
| head walking vx 0.2, target -0.40,-0.20 | +0.27, +0.77 | -0.29, -0.16 |
| trunk ang speed standing | 0.082 | 0.067 |
| foot lift-offs standing /s | 0.67 | 1.79 |
| back get-up / weak motors / face-down | 83 / 75 / 88 % | 80 / 83 / 72 % |
| push falls 0.5/0.7/0.9 (avg) | 13/34/63 % | 5/27/62 % |

Standing neck ignores its target (wide std=0.5 makes a 0.6 rad error cheap) -> HeadFwd2:
fine_std 0.12, weight 3 (`queue_headfwd2.sh`, eval in `eval/eval_headfwd2.txt`).
Kicks (finetune/lowpose_kick/eval/survive.txt): fall rate right 28% -> 0%, left 7% -> 1%.

## HeadFwd2 result (20:10) — standing neck got WORSE (-1.33 rad)
eval/eval_headfwd2.txt: walk neck/head -0.52/-0.14 (ok), stand neck -1.33 (target 0); trunk sway 0.032
(best), lift-offs 0.54/s, back get-up 73 %, weak motors 79 %, face-down 87 %, push 0.7 m/s ~24 %.
Debug (scratchpad stand_dbg.py): the policy *commands* the neck forward (target -1.09 rel, sag 0.2 more).
Both ankles sit on the card limit (+-1.2217, target clipped) and both hip_yaw on theirs. Standing ankle
angle vs neck across runs: stage2 1.11 / -0.57, v1 1.16 / -0.63, v2 1.19 (= limit) / -1.33.
=> at trunk z 0.110 the crouch needs more ankle than the card allows, so the heavy head is used as a
counterweight. Fix candidates: stand a bit higher (z ~0.115-0.12) or accept head-forward standing.

## HeadFwd3 result (21:31): stand z 0.115
| | v1 | v2 | v3 (z 0.115) |
|---|---|---|---|
| standing neck (target 0) | -0.63 | -1.33 | -0.58 |
| walking neck/head (target -0.40/-0.20) | -0.29/-0.16 | -0.52/-0.14 | -0.34/-0.15 |
| trunk ang speed standing | 0.067 | 0.032 | 0.090 |
| foot lift-offs standing /s | 1.79 | 0.54 | 1.07 |
| back / weak motors / face-down get-up | 80/83/72 | 73/79/87 | 75/74/82 |
| push falls 0.5 / 0.7 m/s | 5 / 27 | 5 / 24 | 2 / 42 |
| trunk z | 0.110 | 0.110 | 0.114 |
v3: the policy straightened the knees (knee rel 0.32 -> 0.17) instead of freeing the ankles
(still +0.48 rel, ~0.05 from the card limit), so the head still leans ~0.6 rad forward.

## Card install (2026-12-16 ~21:40, user OK "일단 해 보자")
HeadFwd3 model_19994 -> `export/walk.onnx` -> library id 3f2f557cbee64bbce182be5a1fa8d789
("걷기 (낮은 자세, 걸을 때 머리 내밀기, 12-16)"). Backup robotd.toml.before-lowpose-walk;
undo `sudo bash sd_package/rollback.sh`.

## Real duck after v3 (22:00): standing steady; but legs spread, walk not straight, trembles, no back get-up
stance_drift_probe.py (flat floor, cmd vx 0.2, 10 s):
| model | standing hip_yaw / hip_roll on card limit | heading change abs median | forward |
|---|---|---|---|
| head120 | 0 / 0 % | 55 deg | 0.51 m |
| steady (stage 1) | 0 / 0 % | 76 deg (rough) | 0.12 m (rough) |
| cardlimits (stage 2) | 40-100 / 0-50 % | 60 deg (rough) | 0.15 m (rough) |
| v3 | 100 / 65-73 % | 95 deg | 0.19 m |
Splay starts with the card-limit clip: a clipped joint ignores the action noise, so pinning is a
cheap way to look steady. Heading drift is old (wide yaw-rate std 0.71).
HeadFwd4 (`queue_headfwd4.sh`, 1500 iterations from v3): `upright_limit_target_cost` -3 (leg targets
within 0.08 rad of a card limit while upright), `track_yaw_rate_fine` +1.5 (std 0.15), and
`track_lin_vel_fine` +1.0 (std 0.12).
22:12: user says spread legs are fine -> anti-splay term dropped, HeadFwd4 restarted with only the
narrow yaw/velocity tracking. Real duck veers RIGHT consistently (sim drift is random per robot) ->
hardware asymmetry; the loose yaw tracking never corrected it.
22:20: the user then said spread legs make it tip over backwards when crouched -> anti-splay back
(-3), HeadFwd4 restarted again. Kick hand-off in sim (`eval/kick_handoff_probe.py`: walk v3 stands,
kick for D s, walk again; flat): 0-1 % falls for D = 0.5-3 s, right foot lifts 2.3 cm. The real
"kicks then falls" is NOT reproduced in sim -> need the card logs (duck-diag) for a kick.

## Real log 22:2x (duck-diag 49-1d01354e.jsonl + syslog), v3 walk + low-pose kicks
- **Walk runs with a low-pass the policy never saw**: active_target_filters head 0.5 / legs 0.7 comes
  from the model's own `deployment-execution.json` (copied from the bundled-walk template). Turning off
  robotd.toml [policy] *_lowpass did nothing for the walk (Studio tune.py: walk smoothing lives per model).
- On its back the walk is FROZEN: every joint constant to 0.01 rad for 38 s (tilt 139 deg), about 100 target
  clamps/s, load low. It is a fixed point, not a weak motor. -> `fallen_still_cost` (-1) added to HeadFwd4.
- kick_left at 23:01:57 -> fallen at 23:01:58 (onto its back). Sim hand-off doesn't fall -> real CoM
  probably further back than sim (head payload in sim 50-120 g; ask what is on the head now).
- Standing: hip_yaw -0.42/+0.43 (card limit), as in sim.
- 22:32 card: walk deployment-execution.json lowpass 0.5/0.7 -> 1.0/1.0 (backup .before-filter-off); build_package.py now forces 1.0.

## 2026-12-17 card: walk v4 (HeadFwd4)
- HeadFwd4 model_21493 -> `export/walk.onnx` (v3 kept as `export/walk_v3.onnx`) -> library id 05dd6b4e43a9f376b344812fc0845369, lowpass 1.0/1.0.
- Installed over 3f2f557c (v3). Backup `robotd.toml.before-lowpose-walk-v4`; undo `sudo bash sd_package/rollback.sh`.
- Sim (eval/eval_headfwd4.txt): 10 s heading change median 21 deg (p90 71), forward 0.80 m at 0.2 m/s cmd, no joints at card limit when standing.
