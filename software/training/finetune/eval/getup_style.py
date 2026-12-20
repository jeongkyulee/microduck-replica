"""Side-roll get-up check on the GetUpSide task (every env starts lying, zero command).
Reports % up within T s, median time, and how the rise looked:
  head_turned = |head_yaw| > 0.5 rad at some point while fallen
  rolled_with_head = spin about trunk z, signed by head direction, summed while fallen > +0.8 rad
Usage: getup_style.py CKPT [T=4] [TASK]   (VIN=6.6 fixes the supply voltage; KP=0.75 scales servo kp; FACE_DOWN=0 starts all on the back)"""
import math, os, sys, dataclasses, torch
from dataclasses import asdict
import mjlab_microduck.tasks  # noqa
from mjlab.envs import ManagerBasedRlEnv
from mjlab.rl import MjlabOnPolicyRunner, RslRlVecEnvWrapper
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, load_runner_cls
ckpt = sys.argv[1]; T = float(sys.argv[2]) if len(sys.argv) > 2 else 4.0
task = sys.argv[3] if len(sys.argv) > 3 else "Mjlab-GetUpSide-Rough-Backlash-MicroDuck-HD1910"
torch.inference_mode().__enter__()
c = load_env_cfg(task, play=False); c.scene.num_envs = int(os.environ.get("NENV", "512"))
for k in list(c.curriculum): c.curriculum.pop(k)
for k in list(c.terminations): c.terminations.pop(k)
c.episode_length_s = T + 5
c.events["random_prone_init"].params.update(prone_prob=1.0, face_down_prob=float(os.environ.get("FACE_DOWN", "0.5")), crouch_prob=0.0)
for k in [k for k in c.events if "push" in k]: c.events.pop(k)
if os.environ.get("VIN"):
    v = float(os.environ["VIN"]); rob = c.scene.entities["robot"]
    rob.articulation.actuators = tuple(dataclasses.replace(a, vin_range=(v, v), vin_min=min(v, a.vin_min)) for a in rob.articulation.actuators)
env = ManagerBasedRlEnv(cfg=c, device="cuda:0"); e = RslRlVecEnvWrapper(env)
r = (load_runner_cls(task) or MjlabOnPolicyRunner)(e, asdict(load_rl_cfg(task)), device="cuda:0")
r.load(ckpt, load_cfg={"actor": True}, strict=True, map_location="cuda:0")
p = r.get_inference_policy(device="cuda:0")
if os.environ.get("KP"):   # KP=0.75: weaker servos (kp scale) for every env
    from mjlab_microduck.tasks.mdp import randomize_motor_strength
    k = float(os.environ["KP"]); randomize_motor_strength(env, None, (k, k))
rob = env.scene["robot"]; n = env.num_envs; dev = "cuda:0"
yi = list(rob.joint_names).index("head_yaw")
up_at = torch.full((n,), float("nan"), device=dev); turned = torch.zeros(n, dtype=torch.bool, device=dev)
spin = torch.zeros(n, device=dev); maxyaw = torch.zeros(n, device=dev); maxside = torch.zeros(n, device=dev)
hp = [list(rob.joint_names).index(j) for j in ('left_hip_pitch', 'right_hip_pitch')]; maxhpv = torch.zeros(n, device=dev)
if os.environ.get("SIDE"):   # SIDE=1: start every env lying on its left or right side, random heading
    ids = torch.arange(n, device=dev); c = math.sqrt(0.5)
    sgn = torch.where(torch.rand(n, device=dev) < 0.5, -1.0, 1.0); psi = torch.rand(n, device=dev) * 2 * math.pi
    cy, sy = torch.cos(psi / 2), torch.sin(psi / 2)
    env.sim.data.qpos[ids, 3:7] = torch.stack([cy * c, cy * c * sgn, sy * c * sgn, sy * c], 1)
    env.sim.data.qpos[ids, 2] = 0.08 + env.scene.terrain.env_origins[:, 2]
    env.sim.data.qvel[ids, :6] = 0.0
    print("SIDE start")
# REAL=calibration.toml: mimic the card runtime on the policy output — targets clamped to the
# card's per-joint limits; FILT=1 adds its target low-pass (legs 0.7, head 0.5; filtered = a*t + (1-a)*prev).
_names = [n for n in rob.joint_names if not n.startswith("passive")]
_home = rob.data.default_joint_pos[:, [list(rob.joint_names).index(n) for n in _names]]
_lo = _hi = None
if os.environ.get("REAL"):
    import tomllib
    _cal = {j["name"]: j for j in tomllib.load(open(os.environ["REAL"], "rb"))["joints"]}
    _lo = torch.tensor([_cal[n]["min_rad"] for n in _names], device=dev); _hi = torch.tensor([_cal[n]["max_rad"] for n in _names], device=dev)
_alpha = torch.tensor([0.5 if n.startswith(("neck", "head")) else 0.7 for n in _names], device=dev) if os.environ.get("FILT") else None
_filt = None; clamp_frac = []
def real_runtime(a):
    global _filt
    t = _home + a
    if _alpha is not None:
        _filt = t if _filt is None else _alpha * t + (1 - _alpha) * _filt
        t = _filt
    if _lo is not None:
        clamp_frac.append(((t < _lo) | (t > _hi)).float().mean().item())
        t = torch.maximum(torch.minimum(t, _hi), _lo)
    return t - _home
obs = e.get_observations(); cu = math.cos(math.radians(25))
# SETTLE=1.5: hold HOME (zero action) for 1.5 s first so the duck lands and lies still, like after a real fall
# REALPOSE=1: instead start in the real stuck lying state (2026-12-18 recording): on the back pitched
# 120-140 deg (head low, legs up) holding the real joint pose; the hold lasts SETTLE s (default 1.5).
_hold = None
if os.environ.get("REALPOSE"):
    _RN = ["left_hip_yaw", "left_hip_roll", "left_hip_pitch", "left_knee", "left_ankle", "neck_pitch", "head_pitch",
           "head_yaw", "head_roll", "right_hip_yaw", "right_hip_roll", "right_hip_pitch", "right_knee", "right_ankle"]
    _RV = [-0.10, 0.33, -0.52, 1.06, 1.19, -0.92, -0.39, 0.38, -0.31, 0.16, -0.23, 0.17, 0.83, 0.78]
    _term = env.action_manager.get_term("joint_pos"); _tn = list(_term._target_names)
    _jid = [list(rob.joint_names).index(nm) for nm in _tn]
    _real = torch.tensor([_RV[_RN.index(nm)] for nm in _tn], device=dev)
    _hold = ((_real - rob.data.default_joint_pos[0, _jid]) / _term._scale).unsqueeze(0).repeat(n, 1)
    th = -torch.deg2rad(torch.rand(n, device=dev) * 20 + 120); psi = torch.rand(n, device=dev) * 2 * math.pi
    qp = torch.stack([torch.cos(th / 2), torch.zeros_like(th), torch.sin(th / 2), torch.zeros_like(th)], 1)
    qy = torch.stack([torch.cos(psi / 2), torch.zeros_like(psi), torch.zeros_like(psi), torch.sin(psi / 2)], 1)
    w1, x1, y1, z1 = qy.unbind(1); w2, x2, y2, z2 = qp.unbind(1)
    env.sim.data.qpos[:, 3:7] = torch.stack([w1*w2 - x1*x2 - y1*y2 - z1*z2, w1*x2 + x1*w2 + y1*z2 - z1*y2,
                                             w1*y2 - x1*z2 + y1*w2 + z1*x2, w1*z2 + x1*y2 - y1*x2 + z1*w2], 1)
    env.sim.data.qpos[:, 2] = 0.12 + env.scene.terrain.env_origins[:, 2]; env.sim.data.qvel[:] = 0
    for k, j in enumerate(_jid): env.sim.data.qpos[:, 7 + j] = _real[k]
    os.environ.setdefault("SETTLE", "1.5")
for _ in range(int(float(os.environ.get("SETTLE", "0")) / env.step_dt)):
    obs, *_ = e.step(_hold if _hold is not None else torch.zeros_like(p(obs)))
if os.environ.get("SETTLE"):
    g0 = rob.data.projected_gravity_b[:, 2]; print(f"  after settle: still fallen {(g0 > -math.cos(math.radians(50))).float().mean()*100:.0f}%  gz median {g0.median():.2f}")
for i in range(int(T / env.step_dt)):
    obs, *_ = e.step(real_runtime(p(obs)))
    g = rob.data.projected_gravity_b[:, 2]; z = rob.data.root_link_pos_w[:, 2] - env.scene.terrain.env_origins[:, 2]
    fallen = (g > -math.cos(math.radians(50))) & torch.isnan(up_at)
    yaw = rob.data.joint_pos[:, yi]; wz = rob.data.root_link_ang_vel_b[:, 2]
    turned |= fallen & (yaw.abs() > 0.5); maxyaw = torch.maximum(maxyaw, yaw.abs())
    spin += fallen.float() * torch.sign(yaw) * wz * env.step_dt
    qq = rob.data.root_link_quat_w; sz = 2 * (qq[:, 2] * qq[:, 3] + qq[:, 0] * qq[:, 1])
    maxside = torch.where(fallen, torch.maximum(maxside, sz.abs()), maxside)
    maxhpv = torch.where(fallen, torch.maximum(maxhpv, rob.data.joint_vel[:, hp].abs().max(1).values), maxhpv)
    up = (-g > cu) & (z > 0.09); new = up & torch.isnan(up_at); up_at[new] = (i + 1) * env.step_dt
ok = ~torch.isnan(up_at); rolled = spin > 0.8
print(f"RES {ckpt.split('/')[-2]}/{ckpt.split('/')[-1]} VIN={os.environ.get('VIN','train')} KP={os.environ.get('KP','1')} REAL={'y' if os.environ.get('REAL') else 'n'} FILT={os.environ.get('FILT','0')} T={T}s")
print(f"  up {ok.float().mean()*100:.0f}%  median {up_at[ok].median().item() if ok.any() else float('nan'):.2f}s")
print(f"  head turned >0.5 rad while down: {turned.float().mean()*100:.0f}%   rolled toward head: {rolled.float().mean()*100:.0f}%   max |head_yaw| median {maxyaw.median():.2f} rad")
if clamp_frac: print(f"  targets outside card limits: {100*sum(clamp_frac)/len(clamp_frac):.1f}% of joint-steps")
print(f"  sat up without rolling (max |side| < 0.7 while down) among up: {((maxside < 0.7) & ok).float().sum() / ok.float().sum().clamp(min=1) * 100:.0f}%   peak hip_pitch speed while down median {maxhpv.median():.1f} rad/s")
print(f"  among those up: rolled toward head {(rolled & ok).float().sum() / ok.float().sum().clamp(min=1) * 100:.0f}%")
