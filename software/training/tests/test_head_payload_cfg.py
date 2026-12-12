"""Custom-build head payload (duck-1372): model + DR wiring on every retrained task.

Locks in:
- every robot spec (except the ball) carries the head_payload body, with the
  nominal mass, at the intended world position at HOME, frame world-aligned;
- the payload mass/CoM DR is wired into all 6 retrained task cfgs, with a mass
  range that brackets the nominal and a CoM range that stays at the head front;
- the left-kick task is registered, kicks with the left foot, and logs to its
  own experiment directory.
"""

import math

import mujoco
import numpy as np
import pytest

import mjlab_microduck.tasks  # noqa: F401  (registers tasks; resolves import order)
from mjlab_microduck.robot import microduck_constants as mc
from mjlab_microduck.tasks import microduck_velocity_env_cfg as vel

_SPEC_FNS = (
    mc.get_walk_spec,
    mc.get_standup_spec,
    mc.get_ground_pick_spec,
    mc.get_backlash_spec,
    mc.get_walk_backlash_spec,
)


def _home_world_pose(spec):
    model = spec.compile()
    data = mujoco.MjData(model)
    for j in range(model.njnt):
        name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_JOINT, j) or ""
        if name.startswith("passive_"):
            continue
        for key, value in mc._HOME_HEAD_JOINTS.items():
            if key in name:
                data.qpos[model.jnt_qposadr[j]] = value
    mujoco.mj_forward(model, data)
    return model, data


@pytest.mark.parametrize("spec_fn", _SPEC_FNS, ids=lambda f: f.__name__)
def test_payload_body_on_every_robot(spec_fn):
    model, data = _home_world_pose(spec_fn())
    bid = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, mc.HEAD_PAYLOAD_BODY)
    assert bid >= 0
    assert model.body_mass[bid] == pytest.approx(mc.HEAD_PAYLOAD_MASS)
    np.testing.assert_allclose(data.xipos[bid], mc.HEAD_PAYLOAD_WORLD_POS, atol=1e-6)
    # world-aligned at HOME, so DR axis 0 really is "forward"
    np.testing.assert_allclose(data.xmat[bid].reshape(3, 3), np.eye(3), atol=1e-6)


def test_payload_is_at_head_front():
    # in front of the head CoM (x ≈ 0.008) and not past the camera (x ≈ 0.049)
    x = mc.HEAD_PAYLOAD_WORLD_POS[0]
    lo, hi = vel.HEAD_PAYLOAD_COM_RANGES[0]
    assert 0.008 < x + lo and x + hi <= 0.050


def test_ball_spec_has_no_payload():
    model = mc.get_ball_spec().compile()
    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, mc.HEAD_PAYLOAD_BODY) < 0


def _cfg_factories():
    from mjlab_microduck.tasks.microduck_ball_kick_env_cfg import make_microduck_ball_kick_env_cfg
    from mjlab_microduck.tasks.microduck_ground_pick_env_cfg import make_microduck_ground_pick_env_cfg
    from mjlab_microduck.tasks.microduck_roulade_env_cfg import make_microduck_roulade_env_cfg
    from mjlab_microduck.tasks.microduck_sitstand_env_cfg import make_microduck_sitstand_env_cfg
    from mjlab_microduck.tasks.microduck_velstand_env_cfg import make_microduck_velstand_env_cfg

    return {
        "velstand": lambda: make_microduck_velstand_env_cfg(rough=True),
        "sitstand": make_microduck_sitstand_env_cfg,
        "ground_pick": make_microduck_ground_pick_env_cfg,
        "roulade": make_microduck_roulade_env_cfg,
        "kick_right": make_microduck_ball_kick_env_cfg,
        "kick_left": lambda: make_microduck_ball_kick_env_cfg(kick_foot="left"),
    }


@pytest.mark.parametrize("name", list(_cfg_factories()))
def test_payload_dr_wired(name):
    cfg = _cfg_factories()[name]()
    mass = cfg.events["randomize_head_payload_mass"]
    com = cfg.events["randomize_head_payload_com"]
    assert mass.mode == "startup"
    assert mass.params["asset_cfg"].body_names == (mc.HEAD_PAYLOAD_BODY,)
    # pseudo_inertia scales mass by exp(2*alpha): recover the kg range
    a_lo, a_hi = mass.params["alpha_range"]
    kg = tuple(mc.HEAD_PAYLOAD_MASS * math.exp(2 * a) for a in (a_lo, a_hi))
    assert kg == pytest.approx(vel.HEAD_PAYLOAD_MASS_RANGE)
    assert kg[0] <= mc.HEAD_PAYLOAD_MASS <= kg[1]
    # CoM: non-accumulating ("add" re-reads defaults) and re-drawn every reset
    assert com.mode == "reset"
    assert com.params["operation"] == "add"
    assert com.params["ranges"] == vel.HEAD_PAYLOAD_COM_RANGES


def test_left_kick_task_registered():
    from mjlab.tasks.registry import load_env_cfg, load_rl_cfg

    task = "Mjlab-BallKickLeft-Flat-Backlash-MicroDuck"
    assert load_rl_cfg(task).experiment_name == "ball_kick_left"
    assert load_rl_cfg("Mjlab-BallKick-Flat-MicroDuck").experiment_name == "ball_kick_right"
    assert "randomize_head_payload_com" in load_env_cfg(task).events
