"""Walk + side-push probe (2026-12-20): real duck on v10 stands and takes pushes well but falls on its
SIDE when walking forward. Walk forward (cmd vx) on a flat floor with the env's DR on; at 2.5 s and
5.5 s every env gets a sideways push of MAG m/s (half left, half right). Fall = trunk tilt > 60 deg.
Reports fall %, side falls among them (|gravity_y| > |gravity_x|), achieved vx, lateral sway rate.
Usage: walk_push_probe.py TASK CKPT [VX=0.2] [MAGS=0,0.3,0.5]   env NENV (default 512)"""
import math, os, sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.envs.mdp.events import push_by_setting_velocity
from mjlab.managers.scene_entity_config import SceneEntityCfg
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls

task, ckpt = sys.argv[1], sys.argv[2]
VX = float(sys.argv[3]) if len(sys.argv) > 3 else 0.2
MAGS = [float(m) for m in (sys.argv[4] if len(sys.argv) > 4 else "0,0.3,0.5").split(",")]
T, PUSH_T = 8.0, (2.5, 5.5)
torch.inference_mode().__enter__()
c = load_env_cfg(task, play=False); c.scene.num_envs = int(os.environ.get("NENV", 512))
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
for k in [k for k in c.events if "push" in k or k in ("real_lying_pose_init", "tilted_ground_spawn_lift")]: c.events.pop(k)
if "random_prone_init" in c.events: c.events["random_prone_init"].params.update(prone_prob=0.0, crouch_prob=0.0)
c.scene.terrain.terrain_type = "plane"; c.scene.terrain.terrain_generator = None
c.scene.sensors = tuple(s for s in c.scene.sensors if getattr(s, "name", "") != "trunk_ground")
c.episode_length_s = T + 10
tw = c.commands["twist"]; tw.resampling_time_range = (1000.0, 1000.0); tw.rel_standing_envs = 0.0
for k in ("rel_world_envs", "rel_forward_envs", "rel_heading_envs", "rel_turn_in_place_envs", "zero_command_prob"):
    if hasattr(tw, k): setattr(tw, k, 0.0)
if hasattr(tw, "heading_command"): tw.heading_command = False
tw.ranges.heading = None
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0"); p = r.get_inference_policy(device="cuda:0")
rob = env.scene["robot"]; cmd = env.command_manager.get_command("twist"); n = env.num_envs
side = torch.where(torch.arange(n, device="cuda:0") % 2 == 0, 1.0, -1.0)
cos60 = math.cos(math.radians(60))
print(f"RES {ckpt.split('/')[-2]}/{ckpt.split('/')[-1]}  walk vx {VX}")
for mag in MAGS:
    e.reset(); obs = e.get_observations()
    for _ in range(50):
        cmd[:] = 0; obs, *_ = e.step(p(obs))
    p0 = rob.data.root_link_pos_w[:, :2].clone()
    q = rob.data.root_link_quat_w; y0 = torch.atan2(2*(q[:,0]*q[:,3]+q[:,1]*q[:,2]), 1-2*(q[:,2]**2+q[:,3]**2))
    fell = torch.zeros(n, dtype=torch.bool, device="cuda:0"); sidefall = torch.zeros_like(fell); roll = []
    for i in range(int(T / env.step_dt)):
        cmd[:, 0], cmd[:, 1], cmd[:, 2] = VX, 0.0, 0.0
        if mag > 0 and any(i == int(t / env.step_dt) for t in PUSH_T):
            # sideways in the robot's own frame
            q = rob.data.root_link_quat_w; yw = torch.atan2(2*(q[:,0]*q[:,3]+q[:,1]*q[:,2]), 1-2*(q[:,2]**2+q[:,3]**2))
            for s in (1.0, -1.0):
                ids = torch.nonzero(side == s).flatten()
                vx_w = (-torch.sin(yw[ids]) * mag * s); vy_w = (torch.cos(yw[ids]) * mag * s)
                v = rob.data.root_link_vel_w[ids].clone(); v[:, 0] += vx_w; v[:, 1] += vy_w
                rob.write_root_link_velocity_to_sim(v, env_ids=ids)
        obs, *_ = e.step(p(obs))
        g = rob.data.projected_gravity_b
        down = (-g[:, 2]) < cos60
        sidefall |= down & ~fell & (g[:, 1].abs() > g[:, 0].abs())
        fell |= down
        roll.append(rob.data.root_link_ang_vel_b[:, 0])
    d = rob.data.root_link_pos_w[:, :2] - p0
    fx = (d[:, 0]*torch.cos(y0) + d[:, 1]*torch.sin(y0)) / T
    ok = ~fell
    print(f"  push {mag:.1f} m/s  fall {fell.float().mean()*100:3.0f}%  (side {sidefall.float().mean()*100:3.0f}%)  "
          f"got vx {fx[ok].median() if ok.any() else float('nan'):+.3f}  roll-rate rms {torch.stack(roll).pow(2).mean().sqrt():.2f} rad/s")
