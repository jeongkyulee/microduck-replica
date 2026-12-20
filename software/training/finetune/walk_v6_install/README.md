# walk_v6_install — walk v6 onto the duck over Wi-Fi SSH (2026-12-18)

Why: real recording (real_logs/, getup_rec1) shows the duck stuck on its back pitched ~130 deg
(head low, legs up) with the walk policy frozen. Sim reproduces that rest pose with the real joints
(eval/real_lying_pose_check.py). From it (getup_style REALPOSE=1): v5 34 % up, legs barely move
(hip_pitch peak 1.2 rad/s); v6 91 % up (9.6 rad/s). v6 also follows forward/back/left commands.
Model: batch_1218 walk v6 model_25491 -> 077e716880f4ca76f3c628ced0c1217e "걷기 v6 (앞뒤옆 걷기, 12-18)".
Install: scp sd_package to the robot, `sudo bash install_remote.sh` (backup robotd.toml.before-v6, restarts robotd).
