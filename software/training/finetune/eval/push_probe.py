"""Push-recovery probe: stand still (zero command) for 2 s, get one sudden push of a set speed
(front / back / left / right, a quarter of the envs each), then 3 s to recover. Fall = trunk tilt > 60 deg.
Usage: push_probe.py TASK CKPT"""
import math, sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.envs.mdp.events import push_by_setting_velocity
from mjlab.managers.scene_entity_config import SceneEntityCfg
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls

task, ckpt = sys.argv[1], sys.argv[2]
MAGS = [0.3, 0.5, 0.7, 0.9]
c = load_env_cfg(task, play=False)
c.scene.num_envs = 512
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
for k in [k for k in c.events if "push" in k or "prone" in k]: c.events.pop(k)
c.episode_length_s = 30
tw = c.commands["twist"]
for name in ("lin_vel_x", "lin_vel_y", "ang_vel_z", "heading"):
    if hasattr(tw.ranges, name): setattr(tw.ranges, name, (0.0, 0.0))
if hasattr(tw, "rel_standing_envs"): tw.rel_standing_envs = 1.0

env = ManagerBasedRlEnv(cfg=c, device="cuda:0")
e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
p = r.get_inference_policy(device="cuda:0")
robot = env.scene["robot"]
n = env.num_envs
dirs = {"front": (1, 0), "back": (-1, 0), "left": (0, 1), "right": (0, -1)}
group = torch.arange(n, device="cuda:0") % 4
cos60 = math.cos(math.radians(60))
print(f"RES {ckpt.split('/')[-2]}")
torch.inference_mode().__enter__()
for mag in MAGS:
    env.reset()                       # fresh upright start for each push size
    obs = e.get_observations()
    fell = torch.zeros(n, dtype=torch.bool, device="cuda:0")
    pre_fell = torch.zeros(n, dtype=torch.bool, device="cuda:0")
    if True:
        for i in range(int(5.0 / env.step_dt)):
            if i == int(2.0 / env.step_dt):
                for gi, (dx, dy) in enumerate(dirs.values()):
                    ids = torch.nonzero(group == gi).flatten()
                    vx, vy = dx * mag, dy * mag
                    push_by_setting_velocity(env, ids, {"x": (vx, vx), "y": (vy, vy)}, SceneEntityCfg("robot"))
            obs, _, _, _ = e.step(p(obs))
            q = robot.data.root_link_quat_w
            down = (1 - 2 * (q[:, 1] ** 2 + q[:, 2] ** 2)) < cos60
            if i < int(2.0 / env.step_dt): pre_fell |= down
            else: fell |= down
    ok = ~pre_fell
    parts = []
    for gi, name in enumerate(dirs):
        m = ok & (group == gi)
        parts.append(f"{name} {100 * (fell & m).sum().item() / max(1, m.sum().item()):3.0f}%")
    print(f"  push {mag:.1f} m/s  fall: " + "  ".join(parts) + f"   (fell before push: {pre_fell.sum().item()})")
