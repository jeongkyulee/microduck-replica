# walk_v8 (2026-12-18 evening)

User, real duck with walk v6 over Wi-Fi: gets up better, but if it keeps lying it should keep trying;
wobbles backwards after standing up -> head slightly bowed; joystick still not straight; kicks fall.

Real data: getup_rec1/2 (scratch) + syslog: stuck on the back ~130 deg (head low, legs up), walk
policy frozen (v5) or tries then stops (v6: one 60 s lie after a roulade).
v8 = v6 + real_lying_pose_init (50 % of back-lying resets: pitch 110-145 deg, recorded joints +-0.25)
+ fallen_still -2 (was -1) + standing head offset neck -0.15 / head_pitch -0.05.
queue.sh waits for >= 22 GB free GPU (another user's job), smoke, resume v6 model_25491, 2500 iters,
probes -> eval.txt (REALPOSE get-up over 10 s, flat back get-up, walk directions).

Not training: Studio web-joystick heading hold now corrects the 1 s averaged heading error
(K 0.8, cap 0.35 rad/s, give-up 57 deg) instead of chasing the +-10 deg step sway
(duck-studio studio/pad_drive.py, deployed; backup pad_drive.py.before-1218 on the robot).
The physical gamepad (padd, binary) has no heading hold.
