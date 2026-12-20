"""Roulade check: % that go over (trunk inverted at some point) and end upright, plus head_yaw use.
YAWCLAMP=1.5708 clamps the head_yaw action target like the card calibration (approx: clamps the joint target).
PAYLOAD=0.12 fixes the head payload mass (kg). Usage: roulade_probe.py CKPT"""
import math, os, sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task = os.environ.get("TASK", "Mjlab-Roulade-Flat-MicroDuck-HD1910"); ckpt = sys.argv[1]
torch.inference_mode().__enter__()
c = load_env_cfg(task, play=False); c.scene.num_envs = 256
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations):
    if k != "time_out": c.terminations.pop(k)
for k in [k for k in c.events if "push" in k]: c.events.pop(k)
if os.environ.get("PAYLOAD"):   # head payload mass in kg; mass scales by exp(2*alpha), so alpha = ln(mass / 0.065)/2
    m = float(os.environ["PAYLOAD"]); a = math.log(m / 0.065) / 2.0
    c.events["randomize_head_payload_mass"].params["alpha_range"] = (a, a)
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
p = r.get_inference_policy(device="cuda:0")
rob = env.scene["robot"]; yi = list(rob.joint_names).index("head_yaw")
act = env.action_manager; n = env.num_envs
clamp = float(os.environ["YAWCLAMP"]) if os.environ.get("YAWCLAMP") else None
term = act._terms[list(act._terms)[0]] if hasattr(act, "_terms") else None
inv_t = torch.full((n,), float("nan"), device="cuda:0")
inverted = torch.zeros(n, dtype=torch.bool, device="cuda:0"); maxyaw = torch.zeros(n, device="cuda:0")
obs = e.get_observations(); steps = int(c.episode_length_s / env.step_dt) - 2
for i in range(steps):
    a = p(obs)
    if clamp is not None:
        # joint target = default + scale*action; clamp the head_yaw target to ±clamp
        names = list(term._joint_names) if hasattr(term, "_joint_names") else list(rob.joint_names)
        j = names.index("head_yaw"); sc = term._scale[:, j] if torch.is_tensor(term._scale) else term._scale
        off = term._offset[:, j] if torch.is_tensor(term._offset) else term._offset
        lo, hi = (-clamp - off) / sc, (clamp - off) / sc
        a[:, j] = torch.maximum(torch.minimum(a[:, j], torch.maximum(lo, hi)), torch.minimum(lo, hi))
    obs, *_ = e.step(a)
    g = rob.data.projected_gravity_b[:, 2]
    new = (g > 0.5) & ~inverted; inv_t[new] = (i + 1) * env.step_dt
    inverted |= g > 0.5
    maxyaw = torch.maximum(maxyaw, rob.data.joint_pos[:, yi].abs())
up = rob.data.projected_gravity_b[:, 2] < -0.9
print(f"RES {os.path.basename(os.path.dirname(ckpt))} payload={os.environ.get('PAYLOAD','rand')} yawclamp={clamp}")
print(f"  went over {inverted.float().mean()*100:.0f}%   over+upright at end {(inverted & up).float().mean()*100:.0f}%   max|head_yaw| median {torch.rad2deg(maxyaw.median()):.0f} deg, p90 {torch.rad2deg(maxyaw.quantile(.9)):.0f} deg")
ok = ~torch.isnan(inv_t)
if ok.any(): print(f"  time to go over: median {inv_t[ok].median():.2f}s  p10 {inv_t[ok].quantile(.1):.2f}s  p90 {inv_t[ok].quantile(.9):.2f}s  (card skill window 1.0 s)")
