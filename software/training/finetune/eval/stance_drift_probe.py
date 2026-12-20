"""Standing stance vs card limits + straight-walk drift.
Usage: stance_drift_probe.py TASK CKPT [VX=0.2]
Standing (zero command, 6 s): per joint mean target / position and the share of steps whose
target sits within 0.03 rad of a card limit (clipped).  Walking (vx, 10 s): heading change (deg),
sideways drift (m) and forward distance per robot (median, p90 of |heading|). FLAT=1 (default) = flat floor."""
import os, sys, math, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab_microduck.tasks import CARD_JOINT_LIMITS
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task, ckpt = sys.argv[1], sys.argv[2]; VX = float(sys.argv[3]) if len(sys.argv) > 3 else 0.2
torch.inference_mode().__enter__()
for vx in (0.0, VX):
    c = load_env_cfg(task, play=False); c.scene.num_envs = 256
    for k in list(c.curriculum): c.curriculum.pop(k)
    for k in list(c.terminations): c.terminations.pop(k)
    for k in [k for k in c.events if "push" in k or "prone" in k]: c.events.pop(k)
    c.episode_length_s = 30
    if os.environ.get("FLAT", "1") == "1" and getattr(c.scene, "terrain", None) is not None:
        c.scene.terrain.terrain_type = "plane"; c.scene.terrain.terrain_generator = None
    tw = c.commands["twist"]; tw.ranges.lin_vel_x = (vx, vx); tw.ranges.lin_vel_y = (0.0, 0.0); tw.ranges.ang_vel_z = (0.0, 0.0)
    tw.rel_standing_envs = 1.0 if vx == 0 else 0.0; tw.resampling_time_range = (100.0, 100.0)
    if hasattr(tw, "heading_command"): tw.heading_command = False
    tw.ranges.heading = None
    env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
    r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
    r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
    p = r.get_inference_policy(device="cuda:0"); rob = env.scene["robot"]
    term = env.action_manager.get_term(env.action_manager.active_terms[0]); names = list(term._target_names)
    jn = list(rob.joint_names); jid = [jn.index(n) for n in names]
    lo = torch.tensor([CARD_JOINT_LIMITS[n][0] for n in names], device="cuda:0"); hi = torch.tensor([CARD_JOINT_LIMITS[n][1] for n in names], device="cuda:0")
    obs = e.get_observations()
    for _ in range(100): obs, *_ = e.step(p(obs))   # settle 2 s
    q0 = rob.data.root_link_quat_w.clone(); p0 = rob.data.root_link_pos_w[:, :2].clone()
    tg, qs, near = [], [], []
    for _ in range(300 if vx == 0 else 500):
        for nm in ("head_pose", "body_pose"):
            if nm in env.command_manager.active_terms: env.command_manager.get_command(nm).zero_()
        obs, *_ = e.step(p(obs))
        t = term._processed_actions; tg.append(t.mean(0)); qs.append(rob.data.joint_pos[:, jid].mean(0))
        near.append(((t - lo).abs() < 0.03) | ((hi - t).abs() < 0.03))
    up = rob.data.projected_gravity_b[:, 2] < -0.9
    if vx == 0:
        T = torch.stack(tg).mean(0); Q = torch.stack(qs).mean(0); N = torch.stack(near).float().mean((0, 1))
        print("RES standing: joint  target  pos  card-limit  share-at-limit")
        for i, n in enumerate(names):
            print(f"  {n:16s} {T[i]:+.3f} {Q[i]:+.3f}  ({lo[i]:+.3f},{hi[i]:+.3f})  {N[i]*100:5.1f}%")
    else:
        def yaw(q): return torch.atan2(2*(q[:,0]*q[:,3]+q[:,1]*q[:,2]), 1-2*(q[:,2]**2+q[:,3]**2))
        dyaw = torch.rad2deg(torch.remainder(yaw(rob.data.root_link_quat_w) - yaw(q0) + math.pi, 2*math.pi) - math.pi)[up]
        d = (rob.data.root_link_pos_w[:, :2] - p0)[up]; y0 = yaw(q0)[up]
        fwd = d[:, 0]*torch.cos(y0) + d[:, 1]*torch.sin(y0); side = -d[:, 0]*torch.sin(y0) + d[:, 1]*torch.cos(y0)
        print(f"RES walk vx={vx} 10 s: heading change median {dyaw.median():+.1f} deg, |.| median {dyaw.abs().median():.1f} p90 {dyaw.abs().quantile(0.9):.1f};"
              f" forward {fwd.median():.2f} m, sideways median {side.median():+.2f} |.| p90 {side.abs().quantile(0.9):.2f} m  (n={int(up.sum())})")
        N = torch.stack(near).float().mean((0, 1)); print("  share-at-limit walking:", {n: f"{N[i]*100:.0f}%" for i, n in enumerate(names) if N[i] > 0.02})
