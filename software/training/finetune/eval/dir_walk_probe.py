"""Directional walk probe: fixed command (vx, vy, wz) for T s from standing, flat floor, no pushes.
Reports achieved velocity in the start-heading frame, heading drift, falls, trunk sway.
Usage: dir_walk_probe.py TASK CKPT "vx,vy,wz;vx,vy,wz;..." [T=8]"""
import math, sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task, ck, cmds = sys.argv[1], sys.argv[2], [tuple(float(x) for x in s.split(",")) for s in sys.argv[3].split(";")]
T = float(sys.argv[4]) if len(sys.argv) > 4 else 8.0
torch.inference_mode().__enter__()
c = load_env_cfg(task, play=False); c.scene.num_envs = 256
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
for k in [k for k in c.events if "push" in k]: c.events.pop(k)
if "random_prone_init" in c.events: c.events["random_prone_init"].params.update(prone_prob=0.0, crouch_prob=0.0)
c.scene.terrain.terrain_type = "plane"; c.scene.terrain.terrain_generator = None
c.episode_length_s = T + 10
tw = c.commands["twist"]; tw.resampling_time_range = (1000.0, 1000.0); tw.rel_standing_envs = 0.0
for k in ("rel_world_envs", "rel_forward_envs", "rel_heading_envs"):
    if hasattr(tw, k): setattr(tw, k, 0.0)
if hasattr(tw, "heading_command"): tw.heading_command = False
tw.ranges.heading = None
for k in ("rel_turn_in_place_envs", "zero_command_prob"):
    if hasattr(tw, k): setattr(tw, k, 0.0)
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ck, load_cfg={"actor": True}, strict=True, map_location="cuda:0"); p = r.get_inference_policy(device="cuda:0")
rob = env.scene["robot"]; cmd = env.command_manager.get_command("twist")
def yaw():
    q = rob.data.root_link_quat_w; return torch.atan2(2*(q[:,0]*q[:,3]+q[:,1]*q[:,2]), 1-2*(q[:,2]**2+q[:,3]**2))
for vx, vy, wz in cmds:
    e.reset(); obs = e.get_observations()
    for _ in range(50):
        cmd[:] = 0; obs, *_ = e.step(p(obs))
    p0 = rob.data.root_link_pos_w[:, :2].clone(); y0 = yaw(); yp = y0.clone(); dyaw = torch.zeros_like(y0)
    fell = torch.zeros_like(y0, dtype=torch.bool); sway = []
    for i in range(int(T / env.step_dt)):
        cmd[:, 0], cmd[:, 1], cmd[:, 2] = vx, vy, wz
        obs, *_ = e.step(p(obs))
        y = yaw(); dyaw += torch.atan2(torch.sin(y - yp), torch.cos(y - yp)); yp = y
        fell |= rob.data.projected_gravity_b[:, 2] > -0.5
        sway.append(rob.data.root_link_ang_vel_b[:, :2].norm(dim=1))
    d = rob.data.root_link_pos_w[:, :2] - p0; c0, s0 = torch.cos(y0), torch.sin(y0)
    fx, fy = (d[:, 0]*c0 + d[:, 1]*s0) / T, (-d[:, 0]*s0 + d[:, 1]*c0) / T
    ok = ~fell; wd = (dyaw / T - wz)
    print(f"RES cmd ({vx:+.2f},{vy:+.2f},{wz:+.2f})  got vx {fx[ok].median():+.3f} vy {fy[ok].median():+.3f} m/s  "
          f"yaw err {math.degrees(wd[ok].median()):+.1f} deg/s (|.| p90 {math.degrees(wd[ok].abs().quantile(.9)):.1f})  "
          f"fall {fell.float().mean()*100:.0f}%  sway rms {torch.stack(sway).pow(2).mean().sqrt():.2f} rad/s")
