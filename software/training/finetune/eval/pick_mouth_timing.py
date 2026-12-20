"""Ground pick: mouth-tip height vs phase (period 4 s) -> when to open / close the beak.
Usage: pick_mouth_timing.py TASK CKPT"""
import math, sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task, ckpt = sys.argv[1], sys.argv[2]
torch.inference_mode().__enter__()
c = load_env_cfg(task, play=False); c.scene.num_envs = 256
for k in list(c.curriculum): c.curriculum.pop(k)
for k in [k for k in c.events if "push" in k]: c.events.pop(k)
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
p = r.get_inference_policy(device="cuda:0"); rob = env.scene["robot"]
site = list(rob.site_names).index("mouth_tip")
cmd_name = [n for n in env.command_manager.active_terms][0]
obs = e.get_observations(); ph, zz = [], []
for t in range(600):
    obs, *_ = e.step(p(obs))
    if t < 50: continue
    cmd = env.command_manager.get_command(cmd_name)
    phase = (torch.atan2(cmd[:, 1], cmd[:, 0]) / (2 * math.pi)) % 1.0
    up = rob.data.projected_gravity_b[:, 2] < -0.7
    z = rob.data.site_pos_w[:, site, 2] - env.scene.terrain.env_origins[:, 2]
    ph.append(phase[up]); zz.append(z[up])
ph = torch.cat(ph); zz = torch.cat(zz)
print(f"RES {ckpt.split('/')[-2]} command={cmd_name}")
for b in range(40):
    m = (ph >= b / 40) & (ph < (b + 1) / 40)
    if m.any(): print(f"  t={b/40*4:4.1f}s  mouth z {zz[m].mean()*100:5.1f} cm")
