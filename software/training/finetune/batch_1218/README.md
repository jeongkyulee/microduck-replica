# batch_1218 — walk v6 (2026-12-18)

User (real duck, v5 card): still can't get up from the back; walks forward but sideways/backward
need fixing, more heading correction, better balance, wobbles after getting up.

Sim measurements of v5 (walk_v5_dirs.txt, stress_v5.txt):
- dir_walk_probe: cmd vx 0.2 -> 0.05 m/s; vx -0.15 -> 0.00; vy +-0.15 -> 0.00 (steps in place).
  Same for 12-14 walk_getup3 and 12-16 lowpose_steady -> never learned. Command reaches the obs (checked).
- Cause: track_linear_velocity std sqrt(0.1)=0.32 m/s -> stepping in place keeps 80 % of it,
  while action_rate (-1.7/episode) is the largest term.
- Back get-up in sim: 73-94 % even with kp x0.45, 6.0 V, or after lying still 1.5 s first
  -> the real failure is not motor strength; needs a real video / card logs.

v6 = v5 + track_linear_velocity w4 std 0.15, track_lin_vel_fine w2, track_angular_velocity w3
std sqrt(0.15), track_yaw_rate_fine w2.5, body_ang_vel -0.1, post_getup_wobble_cost -0.2
(2 s after rising, |w_xy|), standing envs 0.4 -> 0.25.
Run: queue.sh (resume v5 model_22992, 2500 iters, ~4 s/iter), then probes -> eval.txt.

## Result (15:06) — model_25491 (eval.txt)
vx 0.2 -> 0.18 (v5 0.05), 0.3 -> 0.26; vx -0.15 -> -0.07 (v5 0); vy +0.15 -> +0.07 (v5 0);
vy -0.15 -> 0.00 (still steps in place, asymmetric); yaw err median 1-6 deg/s, p90 13-16.
Sway while walking up (0.64 -> 0.97 rad/s at 0.2 m/s) because it now actually walks.
Back get-up 87 % (v5 73 %), still side roll. Not exported; v7 (situp_1218) continues from it.
