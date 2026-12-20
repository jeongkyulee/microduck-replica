"""Mean trunk height (root z) and knee angle while upright, under normal walk commands."""
import sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task, ckpt = sys.argv[1], sys.argv[2]
torch.inference_mode().__enter__()
c = load_env_cfg(task, play=False); c.scene.num_envs = 256
for k in list(c.curriculum): c.curriculum.pop(k)
e = RslRlVecEnvWrapper(ManagerBasedRlEnv(cfg=c, device="cuda:0"))
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
p = r.get_inference_policy(device="cuda:0")
rob = e.unwrapped.scene["robot"]; names = rob.joint_names
ki = [names.index(n) for n in ("left_knee", "right_knee")]; hi = [names.index(n) for n in ("left_hip_pitch", "right_hip_pitch")]
LJ = [names.index(n) for n in ("left_hip_pitch","left_knee","left_ankle","right_hip_pitch","right_knee","right_ankle")]
obs = e.get_observations(); zs, ks, hs, js, ts = [], [], [], [], []
for t in range(400):
    obs, *_ = e.step(p(obs))
    if t < 100: continue
    g = rob.data.projected_gravity_b[:, 2]; up = g < -0.94
    z = rob.data.root_link_pos_w[:, 2] - e.unwrapped.scene.terrain.env_origins[:, 2]
    zs.append(z[up]); ks.append(rob.data.joint_pos[up][:, ki].mean(1)); hs.append(rob.data.joint_pos[up][:, hi].mean(1)); js.append(rob.data.joint_pos[up][:, LJ]); ts.append(torch.rad2deg(torch.arccos((-g[up]).clamp(-1, 1))))
z = torch.cat(zs); k = torch.cat(ks); h = torch.cat(hs)
print(f"RES {ckpt.split('/')[-2]} trunk_z mean {z.mean():.4f} p10 {z.quantile(.1):.4f} p90 {z.quantile(.9):.4f}  knee {k.mean():.3f}  hip_pitch {h.mean():.3f}")
j = torch.cat(js).mean(0); print("  joints L hip/knee/ankle R hip/knee/ankle:", " ".join(f"{v:+.3f}" for v in j.tolist()), f" tilt_deg mean {torch.cat(ts).mean():.1f}")
