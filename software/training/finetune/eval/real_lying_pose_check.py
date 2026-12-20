"""Does the sim duck rest where the real one does? Spawn on the back at several pitches with the real
lying joint pose (recorded 2026-12-18 over SSH, robot.state), hold those targets 3 s, report gravity_b.
Real: gravity_b ~ (-0.75, +0.05, +0.66) = tilt ~131 deg, head low, legs up."""
import math, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.tasks.registry import load_env_cfg
T = "Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd6"
NAMES = ["left_hip_yaw", "left_hip_roll", "left_hip_pitch", "left_knee", "left_ankle", "neck_pitch", "head_pitch",
         "head_yaw", "head_roll", "right_hip_yaw", "right_hip_roll", "right_hip_pitch", "right_knee", "right_ankle"]
REAL = [-0.10, 0.33, -0.52, 1.06, 1.19, -0.92, -0.39, 0.38, -0.31, 0.16, -0.23, 0.17, 0.83, 0.78]
torch.inference_mode().__enter__()
c = load_env_cfg(T); c.scene.num_envs = 8
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
for k in [k for k in c.events if "push" in k or "prone" in k]: c.events.pop(k)
c.scene.terrain.terrain_type = "plane"; c.scene.terrain.terrain_generator = None
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); rob = env.scene["robot"]
term = env.action_manager.get_term("joint_pos")
tn = list(term._target_names) if hasattr(term, "_target_names") else NAMES
jid = [list(rob.joint_names).index(n) for n in tn]
real = torch.tensor([REAL[NAMES.index(n)] for n in tn], device="cuda:0")
home = rob.data.default_joint_pos[0, jid]
act = ((real - home) / term._scale).unsqueeze(0).repeat(env.num_envs, 1) if torch.is_tensor(term._scale) or isinstance(term._scale, float) else None
pitches = torch.tensor([90, 100, 110, 120, 130, 140, 150, 160], device="cuda:0", dtype=torch.float)
env.reset()
for it in range(2):
    th = -torch.deg2rad(pitches)            # pitch about body y, negative = onto the back
    q = torch.stack([torch.cos(th / 2), torch.zeros_like(th), torch.sin(th / 2), torch.zeros_like(th)], 1)
    env.sim.data.qpos[:, 3:7] = q; env.sim.data.qpos[:, 2] = 0.12 + env.scene.terrain.env_origins[:, 2]
    env.sim.data.qvel[:] = 0
    jq = [7 + i for i in range(len(rob.joint_names))]
    for k, j in enumerate(jid): env.sim.data.qpos[:, 7 + j] = real[k]
    for _ in range(150): env.step(act)
    g = rob.data.projected_gravity_b
    for p, gg in zip(pitches.tolist(), g.tolist()):
        tilt = math.degrees(math.acos(max(-1, min(1, -gg[2]))))
        print(f"{'RES' if it else 'dbg'} spawn pitch {p:5.0f}  ->  gravity_b ({gg[0]:+.2f},{gg[1]:+.2f},{gg[2]:+.2f})  tilt {tilt:5.1f} deg")
