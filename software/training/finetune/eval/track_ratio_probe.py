"""How much of the commanded leg swing the joints achieve while walking (sim), to compare with the
real duck (2026-12-18 recording: target std ~0.5 rad, joint std ~0.2 rad at vx 0.3).
Usage: track_ratio_probe.py TASK CKPT [vx=0.3] [KP=1] [VIN=]"""
import os, sys, dataclasses, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task, ck = sys.argv[1], sys.argv[2]; vx = float(sys.argv[3]) if len(sys.argv) > 3 else 0.3
torch.inference_mode().__enter__()
c = load_env_cfg(task); c.scene.num_envs = 32
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
for k in [k for k in c.events if "push" in k]: c.events.pop(k)
if "random_prone_init" in c.events: c.events["random_prone_init"].params.update(prone_prob=0.0, crouch_prob=0.0)
c.events.pop("real_lying_pose_init", None)
c.scene.terrain.terrain_type = "plane"; c.scene.terrain.terrain_generator = None
tw = c.commands["twist"]; tw.ranges.lin_vel_x = (vx, vx); tw.ranges.lin_vel_y = (0., 0.); tw.ranges.ang_vel_z = (0., 0.)
tw.rel_standing_envs = 0.0; tw.resampling_time_range = (1000., 1000.); tw.heading_command = False; tw.ranges.heading = None
for k in ("rel_turn_in_place_envs", "rel_world_envs", "rel_forward_envs"):
    if hasattr(tw, k): setattr(tw, k, 0.0)
if os.environ.get("VIN"):
    v = float(os.environ["VIN"]); rob = c.scene.entities["robot"]
    rob.articulation.actuators = tuple(dataclasses.replace(a, vin_range=(v, v), vin_min=min(v, a.vin_min)) for a in rob.articulation.actuators)
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ck, load_cfg={"actor": True}, strict=True, map_location="cuda:0"); p = r.get_inference_policy(device="cuda:0")
if os.environ.get("KP"):
    from mjlab_microduck.tasks.mdp import randomize_motor_strength
    k = float(os.environ["KP"]); randomize_motor_strength(env, None, (k, k))
rob = env.scene["robot"]; term = env.action_manager.get_term("joint_pos")
names = ["left_hip_pitch", "left_knee", "left_ankle", "right_hip_pitch", "right_knee", "right_ankle"]
tn = list(term._target_names); cols = [tn.index(n) for n in names]; jid = [list(rob.joint_names).index(n) for n in names]
obs = e.get_observations(); J, Tg = [], []; p0 = None
for i in range(400):
    obs, *_ = e.step(p(obs))
    if i == 100: p0 = rob.data.root_link_pos_w[:, :2].clone()
    if i >= 100:
        J.append(rob.data.joint_pos[:, jid].clone()); Tg.append(term.processed_actions[:, cols].clone() if hasattr(term, "processed_actions") else term._processed_actions[:, cols].clone())
J, Tg = torch.stack(J), torch.stack(Tg)
ratio = (J.std(0) / Tg.std(0).clamp(min=1e-6)).mean(0)
d = (rob.data.root_link_pos_w[:, :2] - p0).norm(dim=1) / (300 * env.step_dt)
print(f"RES vx={vx} KP={os.environ.get('KP','1')} VIN={os.environ.get('VIN','train')}  speed {d.median():.3f} m/s")
for n, a, b, rr in zip(names, J.std(0).mean(0).tolist(), Tg.std(0).mean(0).tolist(), ratio.tolist()):
    print(f"  {n:16s} joint std {a:.2f}  target std {b:.2f}  ratio {rr:.2f}")
