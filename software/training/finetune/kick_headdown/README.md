# kick_headdown — kicks with the head bowed (2026-12-17)

Why: real duck test of walk v4 (12-17): standing steady, sit/stand fine, but kick_left / kick_right
still fall. robotd syslog (v4 session): kick_left from standing at 15:05:19.9 -> fallen at 15:05:20.8
(0.8 s, i.e. right after the 0.5 s kick hands back to the walk). Other kicks were pressed while lying.
Sim hand-off probe (v4 walk + 12-16 kicks, D=0.5/1.0): 0% falls -> sim2real gap, not reproduced.
User: "머리를 숙이고 해야 할 거 같어".

Change: tasks `...-HD1910-LowPose-HeadDown` = 12-16 `_low_kick` + neck/head target HOME + (-0.50, 0.0)
(was (-0.40, -0.20)). Measured (allcollisions, +100 g head): head ~3 cm lower, ~1 cm further forward,
face ~29 deg down, CoM +1.0 cm further forward than the 12-16 kick (+2.4 cm vs HOME).
Measure script: head_offset_measure.py in this folder.

Run: `queue.sh` (resume from 12-16 model_14996, 1500 iters each, right then left, then hand-off probe -> eval.txt).
GPU shared with another user's job: ~4.8 s/iter.
