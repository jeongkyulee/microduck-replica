import mujoco, numpy as np, math
m = mujoco.MjModel.from_xml_path("src/mjlab_microduck/robot/microduck/robot_allcollisions.xml"); d = mujoco.MjData(m)
HOME = dict(left_hip_roll=-0.0873, right_hip_roll=0.0873, left_hip_pitch=-0.4579, right_hip_pitch=0.4579,
            left_knee=-0.0049, right_knee=0.0049, left_ankle=0.4530, right_ankle=-0.4530, neck_pitch=0.3491, head_pitch=0.3491)
hb = [n for n in ("jaw_soft", "bottom_head_shell") if mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, n) >= 0][0]
hid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, hb); cam = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "head_camera")
lf = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "left_foot"); rf = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, "right_foot")
def setq(n, p, h):
    d.qpos[:] = 0; d.qpos[3] = 1
    for k, v in HOME.items(): d.qpos[m.jnt_qposadr[m.joint(k).id]] = v
    d.qpos[m.jnt_qposadr[m.joint("neck_pitch").id]] += n; d.qpos[m.jnt_qposadr[m.joint("head_pitch").id]] += h
    mujoco.mj_kinematics(m, d); mujoco.mj_comPos(m, d)
setq(0, 0, 0); R0 = d.xmat[hid].reshape(3, 3).copy(); p0 = d.xpos[hid].copy()
pay_local = R0.T @ (np.array([0.040, 0, 0.236]) - p0); PM = 0.100
def meas(n, h):
    setq(n, 0, h)
    tot = m.body_subtreemass[1]; com = d.subtree_com[1].copy()
    pay = d.xpos[hid] + d.xmat[hid].reshape(3, 3) @ pay_local
    com = (com * tot + pay * PM) / (tot + PM)
    feet = (d.site_xpos[lf] + d.site_xpos[rf]) / 2
    fwd = d.site_xmat[cam].reshape(3, 3)
    R = d.xmat[hid].reshape(3, 3) @ R0.T   # head rotation vs HOME
    pitch = math.degrees(math.atan2(-R[2, 0], R[0, 0]))
    return com[0] - feet[0], d.site_xpos[cam][0], d.site_xpos[cam][2], pitch
b = meas(0, 0)
print("neck  head | CoM-x vs feet (cm) | cam x,z (cm) | head pitch vs HOME (deg, + = face down?)")
for n, h in [(-0.5,0.0),(-0.6,0.0),(-0.5,0.1),(-0.6,0.1),(-0.5,0.2)]:
    c = meas(n, h); print(f"{n:+.2f} {h:+.2f} | {100*c[0]:+.2f} ({100*(c[0]-b[0]):+.2f}) | {100*c[1]:.1f}, {100*c[2]:.1f} | {c[3]:+.1f}")
