"""Sit (3 s) -> stand command; measure rise success and head-plant use."""
import sys, torch, math
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task, ckpt = sys.argv[1], sys.argv[2]
c = load_env_cfg(task, play=False); c.scene.num_envs = 256
for k in list(c.curriculum): c.curriculum.pop(k)
p_ = c.events["set_ground_state"].params; p_["sitting_prob"] = 1.0; p_["standing_prob"] = 0.0
e = RslRlVecEnvWrapper(ManagerBasedRlEnv(cfg=c, device="cuda:0"))
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
pol = r.get_inference_policy(device="cuda:0")
env = e.unwrapped; robot = env.scene["robot"]; cmd = env.command_manager.get_term("twist")
names = robot.body_names; hid = [i for i, n in enumerate(names) if "head" in n.lower()]
print("head bodies:", [names[i] for i in hid])
N = env.num_envs; minhead = torch.full((N,), 9.0, device="cuda:0")
obs = e.get_observations()
with torch.inference_mode():
    for t in range(450):  # 3 s sit + 6 s rise
        cmd.vel_command_b[:, 0] = 1.0 if t < 150 else 0.0
        obs, _, _, _ = e.step(pol(obs))
        if t >= 150:
            hz = robot.data.body_link_pos_w[:, hid, 2].min(dim=1).values - env.scene.terrain.env_origins[:, 2]
            minhead = torch.minimum(minhead, hz)
    z = robot.data.root_link_pos_w[:, 2] - env.scene.terrain.env_origins[:, 2]
    g = robot.data.projected_gravity_b; tilt = torch.acos(torch.clamp(-g[:, 2], -1, 1))
ok = (z > 0.10) & (tilt < math.radians(20))
q = torch.quantile(minhead, torch.tensor([0.1, 0.5, 0.9], device="cuda:0"))
print(f"RES {ckpt.split('/')[-2]} stood={ok.float().mean():.2f} z_mean={z.mean():.3f} "
      f"head_min_z p10/50/90={q[0]:.3f}/{q[1]:.3f}/{q[2]:.3f} head<3cm={(minhead<0.03).float().mean():.2f}")
