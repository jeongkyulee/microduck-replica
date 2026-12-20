# situp_1218 — walk v7: sit-up get-up from the back (2026-12-18)

User: the side roll (v5) does not get the real duck up; "on the back, kick the legs and fold
forward to sit up, then stand" (chose this over legs-over-head and side roll).
12-13 lesson: the real duck cannot sit straight up by strength alone, the sim could.

v7 = walk v6 (batch_1218) + `_situp`:
- removed getup_back_rise_block (-4) and getup_side_roll_any (+3)
- back_side_roll_cost -1.0 (back-start episodes: on the side or face-down costs)
- back_start_weak_motors: back-start episodes get kp x0.55-0.85 so a slow sit-up fails and the
  rise needs leg-swing momentum. upright_progress / height_progress (existing) pay the rise.
Run: queue.sh waits for v6, smoke test, resume from v6 final, 2000 iters, probes -> eval.txt
(back start at KP 1 / 0.7 / 0.55: % up, % sat up without rolling, peak hip_pitch speed; walk dirs).

## Result (17:33) — model_27490 (eval.txt): sit-up NOT learned
Back start up 82-85 % at KP 1 / 0.7 / 0.55, but "sat up without rolling" 0 %: still side-rolls
(back_side_roll -1.0 too weak against the roll it already knew; resumed policy kept its habit).
Walk regressed vs v6: vx 0.2 -> 0.15, vy +0.15 -> 0.00 (v6 0.07), vx -0.15 -> -0.085.
Not exported. Next idea: hard gate (end back-start episodes that roll onto the side) and/or a
separate sit-up skill.
