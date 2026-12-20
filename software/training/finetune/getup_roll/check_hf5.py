import torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab_microduck.tasks import mdp as M
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
T = "Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd5"
torch.inference_mode().__enter__()
c = load_env_cfg(T); c.scene.num_envs = 128
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
c.episode_length_s = 10
c.events["random_prone_init"].params.update(prone_prob=1.0, face_down_prob=0.0, crouch_prob=0.0)
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(T) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(T)), device="cuda:0")
r.load("logs/rsl_rl/velstand/2026-12-16_22-30-37_lowpose_headfwd4/model_21493.pt", load_cfg={"actor": True}, strict=True, map_location="cuda:0")
p = r.get_inference_policy(device="cuda:0"); obs = e.get_observations()
roll = torch.zeros(128, device="cuda:0"); cap = torch.zeros(128, device="cuda:0")
for i in range(150):
    obs, *_ = e.step(p(obs))
    a=env.scene['robot'];
    if i<40 and i%5==0: print(i, 'fallen', M._getup_fallen(a,50.0).float().mean().item(), 'gz', a.data.projected_gravity_b[:,2].mean().item(), 'yaw', a.data.joint_pos[:, M._getup_jcol(env,a,'head_yaw')].abs().mean().item(), 'wz', a.data.root_link_ang_vel_b[:,2].abs().mean().item())
    roll += M.getup_side_roll_any(env) * env.step_dt; cap += M.fallen_head_yaw_cap(env) * env.step_dt
print("back-start share", M._getup_back_start(env, env.scene["robot"]).float().mean().item())
print("3 s sums: side_roll_any mean", roll.mean().item(), "max", roll.max().item(), "| head_yaw_cap mean", cap.mean().item())
