"""Slope probe (walk v9): every env on ONE constant slope (uphill = +x), no pushes.
Runs: stand facing uphill / across, walk uphill / downhill / across (forward cmd).
Reports fall %, achieved speed along the commanded direction, slide while standing,
and trunk height above ground right after spawn (spawn sanity).
Usage: slope_probe.py TASK CKPT "deg1,deg2,..." [T=8] [VX=0.2]
Env: NENV (default 128)."""
import math, os, sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
from mjlab.terrains.terrain_generator import TerrainGeneratorCfg
from mjlab_microduck.tasks.slope_terrain import TiltedPlaneTerrainCfg

task, ck = sys.argv[1], sys.argv[2]
degs = [float(x) for x in sys.argv[3].split(",")]
T = float(sys.argv[4]) if len(sys.argv) > 4 else 8.0
VX = float(sys.argv[5]) if len(sys.argv) > 5 else 0.2
torch.inference_mode().__enter__()
RUNS = [("stand, face uphill", 0.0, 0.0), ("stand, face across", math.pi / 2, 0.0),
        ("walk uphill", 0.0, VX), ("walk downhill", math.pi, VX), ("walk across", math.pi / 2, VX)]

for deg in degs:
    c = load_env_cfg(task, play=False); c.scene.num_envs = int(os.environ.get("NENV", 128))
    for k in list(c.curriculum): c.curriculum.pop(k)
    for k in list(c.terminations): c.terminations.pop(k)
    for k in [k for k in c.events if "push" in k]: c.events.pop(k)
    if "random_prone_init" in c.events: c.events["random_prone_init"].params.update(prone_prob=0.0, crouch_prob=0.0)
    if "real_lying_pose_init" in c.events: c.events["real_lying_pose_init"].params.update(prob=0.0)
    c.scene.terrain.terrain_type = "generator"
    c.scene.terrain.terrain_generator = TerrainGeneratorCfg(
        size=(8.0, 8.0), border_width=20.0, num_rows=1, num_cols=1, curriculum=False,
        sub_terrains={"tilted": TiltedPlaneTerrainCfg(proportion=1.0, deg_min=deg, deg_max=deg,
                                                      axis_yaw_range=(-math.pi / 2, -math.pi / 2))},
        add_lights=False)
    c.scene.terrain.max_init_terrain_level = None
    rb = c.events["reset_base"].params["pose_range"]; rb["x"] = (0.0, 0.0); rb["y"] = (0.0, 0.0)
    c.episode_length_s = T + 10
    tw = c.commands["twist"]; tw.resampling_time_range = (1000.0, 1000.0); tw.rel_standing_envs = 0.0
    for k in ("rel_world_envs", "rel_forward_envs", "rel_heading_envs", "rel_turn_in_place_envs", "zero_command_prob"):
        if hasattr(tw, k): setattr(tw, k, 0.0)
    if hasattr(tw, "heading_command"): tw.heading_command = False
    tw.ranges.heading = None
    env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
    r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
    r.load(ck, load_cfg={"actor": True}, strict=True, map_location="cuda:0"); p = r.get_inference_policy(device="cuda:0")
    rob = env.scene["robot"]; cmd = env.command_manager.get_command("twist")
    rbt = env.event_manager.get_term_cfg("reset_base")
    for name, yaw0, vx in RUNS:
        rbt.params["pose_range"]["yaw"] = (yaw0, yaw0)
        e.reset(); obs = e.get_observations()
        z0 = rob.data.root_link_pos_w[:, 2].clone()
        for _ in range(50):  # 1 s settle at zero command
            cmd[:] = 0; obs, *_ = e.step(p(obs))
        p0 = rob.data.root_link_pos_w[:, :2].clone()
        fell = torch.zeros(env.num_envs, dtype=torch.bool, device=env.device)
        for i in range(int(T / env.step_dt)):
            cmd[:, 0], cmd[:, 1], cmd[:, 2] = vx, 0.0, 0.0
            obs, *_ = e.step(p(obs))
            fell |= rob.data.projected_gravity_b[:, 2] > -0.5
        d = rob.data.root_link_pos_w[:, :2] - p0
        fwd = (d[:, 0] * math.cos(yaw0) + d[:, 1] * math.sin(yaw0)) / T
        ok = ~fell
        dz = rob.data.root_link_pos_w[:, 2] - z0
        if vx == 0.0:
            slide = d.norm(dim=1)[ok] * 100
            extra = f"slide median {slide.median():.1f} cm, p90 {slide.quantile(.9):.1f} cm over {T:.0f}s" if ok.any() else "all fell"
        else:
            extra = f"got {fwd[ok].median():+.3f} m/s (cmd {vx:+.2f})" if ok.any() else "all fell"
        print(f"RES {deg:4.1f}deg  {name:20s} fall {fell.float().mean()*100:3.0f}%  {extra}", flush=True)
    env.close() if hasattr(env, "close") else None
    del env, e, r
    torch.cuda.empty_cache()
