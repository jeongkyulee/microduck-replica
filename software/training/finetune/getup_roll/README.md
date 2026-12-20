# getup_roll — walk v5: side roll from the back without relying on the head (2026-12-17)

Real duck, walk v4 (robotd diag 49-3bdcbf78, 12-17): lying on the back (tilt 100-123 deg) it holds
head_yaw ~0.55-0.7 rad, right knee pinned at the card limit (+1.5), and never rolls. Roulade doesn't help either (user).
Sim, same policy, back starts: 83% up, median 0.68 s, 95% roll toward a head turned ~1.1 rad (also with VIN 6.8 / KP 0.75).
User: teach a side roll from the back, swinging a leg up for momentum.

Task `...-HeadFwd5` = v4 (`_hf4`) + `_leg_roll`:
- removed getup_roll_toward_head / getup_head_turn (they pay for a big head turn)
- `getup_side_roll_any` (+3.0): |w_z| while fallen in back-start episodes, budget pi/2 per get-up (refills only once up)
- `fallen_head_yaw_cap` (-5.0): relu(|head_yaw| - 0.6) while fallen (what the real duck reached)
Check (`check_hf5.py`, v4 policy, 3 s back starts): side_roll_any 0.80 rad, head_yaw_cap 0.41 -> both fire.

Run: `queue.sh` waits for "ALL DONE (kick_headdown)", 1500 iters from v4 model_21493, then eval.txt.
