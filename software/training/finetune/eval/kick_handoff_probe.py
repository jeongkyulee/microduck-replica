"""Card-like kick hand-off: walk policy stands 2 s -> kick policy for D s -> walk policy 3 s.
robotd runs a kick skill for its `duration` (0.5 s on the card) and then swaps back to the walk.
Usage: kick_handoff_probe.py WALK_TASK WALK_CKPT KICK_TASK KICK_CKPT [D1,D2,...]
Reports the fall share (trunk tilt > 60 deg at any time after the kick starts) per D, flat floor,
no pushes, no ball (the kick policy is blind to the ball anyway)."""
import sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
wt, wc, kt, kc = sys.argv[1:5]; DS = [float(x) for x in (sys.argv[5] if len(sys.argv) > 5 else "0.5,1.0,1.5,2.0,3.0").split(",")]
torch.inference_mode().__enter__()
c = load_env_cfg(wt, play=False); c.scene.num_envs = 512
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
for k in [k for k in c.events if "push" in k or "prone" in k]: c.events.pop(k)
c.scene.terrain.terrain_type = "plane"; c.scene.terrain.terrain_generator = None
c.episode_length_s = 60
tw = c.commands["twist"]; tw.ranges.lin_vel_x = (0., 0.); tw.ranges.lin_vel_y = (0., 0.); tw.ranges.ang_vel_z = (0., 0.); tw.rel_standing_envs = 1.0
if hasattr(tw, "heading_command"): tw.heading_command = False
tw.ranges.heading = None
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
def pol(task, ck):
    r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
    r.load(ck, load_cfg={"actor": True}, strict=True, map_location="cuda:0"); return r.get_inference_policy(device="cuda:0")
walk, kick = pol(wt, wc), pol(kt, kc); rob = env.scene["robot"]
def zero():
    for nm in ("head_pose", "body_pose"):
        if nm in env.command_manager.active_terms: env.command_manager.get_command(nm).zero_()
for D in DS:
    e.reset()
    obs = e.get_observations()
    for _ in range(100): zero(); obs, *_ = e.step(walk(obs))
    ok0 = rob.data.projected_gravity_b[:, 2] < -0.9
    fell = torch.zeros_like(ok0); sid = [rob.site_names.index(n) for n in ('left_foot', 'right_foot')]
    z0 = rob.data.site_pos_w[:, sid, 2].clone(); lift = torch.zeros_like(z0); spd = torch.zeros_like(z0)
    for t in range(int(D * 50) + 150):
        zero(); obs, *_ = e.step((kick if t < int(D * 50) else walk)(obs))
        fell |= rob.data.projected_gravity_b[:, 2] > -0.5
        if t < int(D * 50): lift = torch.maximum(lift, rob.data.site_pos_w[:, sid, 2] - z0); spd = torch.maximum(spd, rob.data.site_lin_vel_w[:, sid, :2].norm(dim=-1))
    print(f"RES kick D={D:.1f}s  fall {fell[ok0].float().mean()*100:.0f}%  (n={int(ok0.sum())})  foot lift L/R {lift[ok0].mean(0)[0]*100:.1f}/{lift[ok0].mean(0)[1]*100:.1f} cm  peak foot speed L/R {spd[ok0].mean(0)[0]:.2f}/{spd[ok0].mean(0)[1]:.2f} m/s")
