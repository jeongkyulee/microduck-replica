"""Neck/head joint deltas from HOME while standing (zero command) vs walking forward (vx).
Usage: head_walk_probe.py TASK CKPT [VX=0.2]"""
import sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task, ckpt = sys.argv[1], sys.argv[2]; VX = float(sys.argv[3]) if len(sys.argv) > 3 else 0.2
torch.inference_mode().__enter__()
out = {}
for vx in (0.0, VX):
    c = load_env_cfg(task, play=False); c.scene.num_envs = 128
    for k in list(c.curriculum): c.curriculum.pop(k)
    for k in list(c.terminations): c.terminations.pop(k)
    for k in [k for k in c.events if "push" in k or "prone" in k]: c.events.pop(k)
    c.episode_length_s = 30
    tw = c.commands["twist"]; tw.ranges.lin_vel_x = (vx, vx); tw.ranges.lin_vel_y = (0.0, 0.0); tw.ranges.ang_vel_z = (0.0, 0.0)
    tw.rel_standing_envs = 1.0 if vx == 0 else 0.0
    if hasattr(tw, "heading_command"): tw.heading_command = False
    tw.ranges.heading = None
    env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
    r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
    r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
    p = r.get_inference_policy(device="cuda:0"); rob = env.scene["robot"]
    names = list(rob.joint_names); ids = [names.index(n) for n in ("neck_pitch", "head_pitch", "head_yaw", "head_roll")]
    obs = e.get_observations(); acc = []; vxs = []
    for t in range(300):
        for nm in ("head_pose", "body_pose"):
            if nm in env.command_manager.active_terms: env.command_manager.get_command(nm).zero_()
        obs, *_ = e.step(p(obs))
        if t > 100:
            up = rob.data.projected_gravity_b[:, 2] < -0.9
            acc.append((rob.data.joint_pos[:, ids] - rob.data.default_joint_pos[:, ids])[up]); vxs.append(rob.data.root_link_lin_vel_b[up][:, 0])
    d = torch.cat(acc).mean(0).tolist(); v = torch.cat(vxs).mean().item()
    print(f"RES vx_cmd={vx:.2f} (actual {v:+.3f} m/s)  neck {d[0]:+.2f} head_pitch {d[1]:+.2f} yaw {d[2]:+.2f} roll {d[3]:+.2f}  [{ckpt.split('/')[-2]}]")
    env.close() if hasattr(env, "close") else None
