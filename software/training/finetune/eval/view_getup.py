"""Open the MuJoCo viewer with every robot starting fallen, so you can watch get-ups.
Usage: view_getup.py TASK CKPT   (FACE_DOWN=0.3 share of face-down starts, EP=6 seconds per try,
NUM=4 robots, PRONE=1.0 share starting fallen; PRONE=0 EP=20 to just watch walking). Wraps mjlab's play: same viewer, only the reset events are changed."""
import os, sys
import mjlab.scripts.play as play
import mjlab_microduck.tasks  # noqa
_orig = play.load_env_cfg
def _cfg(task, play=True):
    c = _orig(task, play=play)
    c.events["random_prone_init"].params.update(prone_prob=float(os.environ.get("PRONE", "1.0")), crouch_prob=0.0,
        face_down_prob=float(os.environ.get("FACE_DOWN", "0.3")))
    c.events.pop("push_robot", None)
    c.episode_length_s = float(os.environ.get("EP", "6"))
    if os.environ.get("PRONE", "1.0") != "0":
        c.commands["twist"].rel_standing_envs = 1.0
    if "VX" in os.environ:   # fixed command: VX forward m/s, VY sideways m/s, WZ turn rad/s
        vx, vy, wz = (float(os.environ.get(k, "0")) for k in ("VX", "VY", "WZ"))
        for k in list(c.curriculum): c.curriculum.pop(k)
        tw = c.commands["twist"]; tw.ranges.lin_vel_x = (vx, vx); tw.ranges.lin_vel_y = (vy, vy); tw.ranges.ang_vel_z = (wz, wz)
        tw.rel_standing_envs = 1.0 if vx == vy == wz == 0 else 0.0; tw.resampling_time_range = (1000.0, 1000.0)
        if hasattr(tw, "heading_command"): tw.heading_command = False
        tw.ranges.heading = None
        for k in ("rel_turn_in_place_envs", "zero_command_prob"):
            if hasattr(tw, k): setattr(tw, k, 0.0)
    return c
play.load_env_cfg = _cfg
task, ckpt = sys.argv[1], sys.argv[2]
sys.argv = ["play", task, "--checkpoint-file", ckpt, "--num-envs", os.environ.get("NUM", "4"), "--viewer", "native"]
play.main()
