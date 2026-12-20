"""Stand-still jitter probe: zero command, no pushes. Measures how much the policy
keeps moving when it should be still (action change per step, joint speed,
trunk angular speed, foot lift-offs, dominant leg-action frequency).
Usage: stand_jitter.py TASK CKPT"""
import math, sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls

task, ckpt = sys.argv[1], sys.argv[2]
c = load_env_cfg(task, play=False)
c.scene.num_envs = 256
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
rob = env.scene["robot"]; names = rob.joint_names
leg = [i for i, n in enumerate(names) if any(s in n for s in ("hip", "knee", "ankle")) and not n.startswith("passive")]
head = [i for i, n in enumerate(names) if any(s in n for s in ("neck", "head")) and not n.startswith("passive")]
torch.inference_mode().__enter__()
env.reset(); obs = e.get_observations()
for nm in env.command_manager.active_terms: env.command_manager.get_command(nm).zero_()
prev = None; da_leg, da_head, jv_leg, jv_head, wb, acts = [], [], [], [], [], []
fs = env.scene.sensors.get("feet_ground_contact")
lift = torch.zeros(env.num_envs, device="cuda:0"); last_c = None
T = int(8.0 / env.step_dt)
for t in range(T):
    for nm in env.command_manager.active_terms: env.command_manager.get_command(nm).zero_()
    a = p(obs); obs, *_ = e.step(a)
    if t < int(3.0 / env.step_dt): prev = a.clone(); continue
    up = rob.data.projected_gravity_b[:, 2] < -0.9
    d = (a - prev).abs(); prev = a.clone()
    da_leg.append(d[up][:, :10].mean() if a.shape[1] >= 14 else d[up].mean())
    da_head.append(d[up][:, 5:9].mean())
    jv = rob.data.joint_vel.abs()
    jv_leg.append(jv[up][:, leg].mean()); jv_head.append(jv[up][:, head].mean())
    wb.append(rob.data.root_link_ang_vel_b[up].norm(dim=1).mean())
    acts.append(a[:, [0, 1, 2, 3, 4, 9, 10, 11, 12, 13]].clone())
    if fs is not None:
        cc = fs.data.found.reshape(env.num_envs, -1) > 0
        if last_c is not None: lift += ((last_c & ~cc).sum(1)).float()
        last_c = cc
dur = (T - int(3.0 / env.step_dt)) * env.step_dt
A = torch.stack(acts)  # (T, N, 10)
A = A - A.mean(0, keepdim=True)
spec = torch.fft.rfft(A, dim=0).abs().mean((1, 2)); freqs = torch.fft.rfftfreq(A.shape[0], env.step_dt)
top = spec[1:].argmax() + 1
m = lambda xs: torch.stack(xs).mean().item()
print(f"RES {ckpt.split('/')[-2]}/{ckpt.split('/')[-1]}")
print(f"  action change/step  legs {m(da_leg):.4f} rad  head {m(da_head):.4f} rad")
print(f"  joint speed         legs {m(jv_leg):.3f} rad/s  head {m(jv_head):.3f} rad/s")
print(f"  trunk ang speed     {m(wb):.3f} rad/s")
print(f"  foot lift-offs      {(lift / dur).mean().item():.2f} /s per robot")
print(f"  leg action rms      {A.pow(2).mean().sqrt().item():.4f} rad, peak freq {freqs[top].item():.1f} Hz")
