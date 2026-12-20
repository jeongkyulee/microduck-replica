"""Fall-recovery probe: every env starts lying down (prone), zero velocity command, no terminations.
Success = trunk tilt < 25 deg and z > 0.09 m at any point within T seconds (same gate as recovery_success).
Usage: getup_probe.py TASK CKPT [seconds]"""
import math, sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls

task, ckpt = sys.argv[1], sys.argv[2]
T = float(sys.argv[3]) if len(sys.argv) > 3 else 10.0
c = load_env_cfg(task, play=False)
c.scene.num_envs = 512
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
c.episode_length_s = T + 5
ev = c.events["random_prone_init"]
ev.params.update(prone_prob=1.0, face_down_prob=0.5, crouch_prob=0.0)
tw = c.commands["twist"]
for name in ("lin_vel_x", "lin_vel_y", "ang_vel_z", "heading"):
    if hasattr(tw.ranges, name): setattr(tw.ranges, name, (0.0, 0.0))
if hasattr(tw, "rel_standing_envs"): tw.rel_standing_envs = 1.0
for k in [k for k in c.events if "push" in k]: c.events.pop(k)
import os, dataclasses
VIN = os.environ.get("VIN")
if VIN:
    v = float(VIN)
    rob = c.scene.entities["robot"]
    rob.articulation.actuators = tuple(dataclasses.replace(a, vin_range=(v, v), vin_min=min(v, a.vin_min)) for a in rob.articulation.actuators)
    print("VIN fixed at", v)

env = ManagerBasedRlEnv(cfg=c, device="cuda:0")
e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
p = r.get_inference_policy(device="cuda:0")
robot = env.scene["robot"]
n = env.num_envs
up_at = torch.full((n,), float("nan"), device="cuda:0")
obs = e.get_observations()
steps = int(T / env.step_dt)
face = None
cos_up = math.cos(math.radians(25))
with torch.inference_mode():
    for i in range(steps):
        obs, _, _, _ = e.step(p(obs))
        q = robot.data.root_link_quat_w
        if i in (0, 5, 25):
            zz = robot.data.root_link_pos_w[:, 2] - env.scene.terrain.env_origins[:, 2]
            ct = 1 - 2 * (robot.data.root_link_quat_w[:, 1] ** 2 + robot.data.root_link_quat_w[:, 2] ** 2)
            print(f'DBG step {i}: tilt_deg median {torch.rad2deg(torch.arccos(ct.clamp(-1,1))).median().item():.0f}  frac>60deg {(ct < 0.5).float().mean().item():.2f}  z median {zz.median().item():.3f}')
        if face is None:   # body forward axis z-component: <0 nose down (face-down), >0 nose up (on its back)
            w, x, y, z_ = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
            face = 2 * (x * z_ - w * y)
        z = robot.data.root_link_pos_w[:, 2] - env.scene.terrain.env_origins[:, 2]
        cos_tilt = 1 - 2 * (q[:, 1] ** 2 + q[:, 2] ** 2)
        up = (cos_tilt > cos_up) & (z > 0.09)
        new = up & torch.isnan(up_at)
        up_at[new] = (i + 1) * env.step_dt

ok = ~torch.isnan(up_at)
def rep(mask, label):
    m = mask.sum().item()
    s = (ok & mask).sum().item()
    t = up_at[ok & mask]
    med = t.median().item() if len(t) else float("nan")
    print(f"  {label}: {s}/{m} = {100*s/max(1,m):.0f}% up within {T:.0f}s, median {med:.1f}s")
print(f"RES VIN={VIN or 'train(7.4-8.0)'} {ckpt.split('/')[-2]}/{ckpt.split('/')[-1]}")
rep(torch.ones_like(ok), "all")
rep(face < 0, "nose down (face-down)")
rep(face >= 0, "nose up (on back)")
