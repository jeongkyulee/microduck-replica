# kick_soft — light kicks (2026-12-18)

Why: user, after the 12-17 card (head-down kicks): "or try kicking just a little".
Real falls so far come ~0.8 s after a kick starts (hand-off back to the walk); sim shows 0 %.

Change: tasks `...-HD1910-LowPose-Soft` = 12-17 head-down kick (`_low_kick_head_down`) +
- ball target speed 0.5 -> 0.2 m/s (ball_forward_velocity weight 15, overshoot -8)
- new cost `kick_foot_swing_cost` (weight -1): kicking foot lift > 1.5 cm or xy speed > 0.45 m/s.
  12-17 head-down right kick measured: lift 3.6 cm, peak foot speed 0.92 m/s.

Run: `queue.sh` (resume from 12-17 head-down model_16495, 1500 iters each, right then left,
then the hand-off probe with the walk v5 on the card -> eval.txt; probe now also prints peak foot speed).

## Result (2026-12-18 01:58)
Runs: right `ball_kick_right/2026-12-18_00-48-38_kick_soft/model_17994.pt`,
left `ball_kick_left/2026-12-18_01-20-10_kick_soft/model_17994.pt`. Exports: `export/kick_{left,right}.onnx` (61 -> 14).
Hand-off probe with walk v5 (eval.txt), kicking foot (head-down 12-17 -> soft):
- right: lift 3.6 -> 1.1 cm, peak speed 0.92 -> 0.62 m/s; falls 1 % (D=0.5) / 0 % (D=1.0)
- left:  lift 3.4 -> 1.0 cm, peak speed -> 0.64 m/s; falls 0 % / 0 %
Ball still kicked: ball_forward_velocity at ~87 % of its max (head-down: ~94 %).
Support foot during the right kick: lift 1.8 cm, peak 0.95 m/s (head-down: 1.6 cm / 0.77) -> slightly busier.
Not on the card yet.
