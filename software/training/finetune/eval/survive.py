"""Deterministic rollout: fraction of episodes ending in a non-timeout termination."""
import sys, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
task, ckpt, steps = sys.argv[1], sys.argv[2], int(sys.argv[3])
c = load_env_cfg(task, play=False); c.scene.num_envs = 512
for k in list(c.curriculum): c.curriculum.pop(k)  # same fixed setup for both actuators
e = RslRlVecEnvWrapper(ManagerBasedRlEnv(cfg=c, device="cuda:0"))
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
p = r.get_inference_policy(device="cuda:0")
tm = e.unwrapped.termination_manager
obs = e.get_observations(); done_fail = done_to = 0
with torch.inference_mode():
    for _ in range(steps):
        obs, _, dones, _ = e.step(p(obs))
        d = dones.bool()
        to = tm.time_outs & d
        done_to += int(to.sum()); done_fail += int((d & ~to).sum())
print(f"RES {task} fail={done_fail} timeout={done_to} fail_frac={done_fail/max(1,done_fail+done_to):.2f}")
