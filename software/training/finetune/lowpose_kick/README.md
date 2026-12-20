# lowpose_kick — kicks in the low pose (2026-12-16)

Why: on the real duck both kicks fall right after the kick; robotd logs show every
kick start clamps head_yaw / neck_pitch / hip targets to the card joint limits
(sim never clamped). User asked for a softer kick and better weight balance.

Tasks: `Mjlab-BallKick-Flat-MicroDuck-HD1910-LowPose` (right),
`Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-LowPose` (left)
(`tasks/__init__.py`: `_low_kick` = `_robust_kick` + below + `_card_limits`).

Changes vs the 12-14 `-Robust` kicks:
- stance height target 0.110 (was 0.115); neck/head target HOME + (−0.40, −0.20) = head pushed
  forward like the HeadFwd walk (user 12-16), ~2.7 cm forward, CoM +1.3 cm, face ~11° down
- ball target speed 0.5 m/s (was 1.0) → smaller swing
- `kick_com_off_support` (−2.0): while the kicking foot is in the air,
  1 − exp(−d²/0.03²), d = CoM-xy to support-foot-xy (cost only; lifting a foot never pays)
- `feet_impact` (−0.5): per-foot contact force above 12 N (~1.5× body weight), /10 N
- motor strength kp 0.75–1.10 per robot, battery 6.0–7.8 V
- targets clipped to the card calibration limits (`CARD_JOINT_LIMITS`)
- unchanged: head payload 50–120 g, pushes ±0.4 m/s, delay 2–8 steps

Run: `chain.sh` waits for the walk eval, then `queue.sh` (4096 envs, 1500 iters each,
from the -Robust model_13497, run-name `lowpose_kick`), then `eval/survive.txt`
(fall fraction, new vs old, both on the LowPose task = card limits).

## Card install (2026-12-16 20:3x, user OK)
- Export: `export/kick_{left,right}.onnx` (model_14996). `build_package.py` -> `sd_package/models/`.
- Installed: kick_left 989bf2dc27ffac678531dfd7edabf4b0, kick_right 9e3d2ed4fc5afa90f78ef200a20d0662;
  robotd.toml backup `robotd.toml.before-lowpose-kick`.
- Studio pad_combo.py ("줍기 (부리로 물기)") copied from duck-studio; backup `pad_combo.py.before-pick-bite`.
- Undo: `sudo bash sd_package/rollback.sh`.
