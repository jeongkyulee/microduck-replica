"""Microduck geometry with LuwuDynamics' public 1910 M6 actuator baseline.

Parameters and provenance: robot/hd1910/. This does not replace the robot's
measured mass/inertia, calibration, or runtime gain/IMU integration.

`use_hd1910_actuators` swaps the XL330 BAM actuator of ANY microduck env cfg for
the HD-1910 one (backlash models keep encoder-through-backlash feedback). The
`-HD1910` task twins registered in tasks/__init__.py are built with it; the
kissqy card policies were trained on this actuator (kp_fw=5).
"""

import dataclasses
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from mjlab.envs import ManagerBasedRlEnvCfg

from mjlab_microduck.actuator.feetech_bam import (
    FeetechBacklashBamActuatorCfg,
    FeetechBamActuatorCfg,
)
from mjlab_microduck.actuator.friction_dr_bam import (
    BacklashEncoderBamActuatorCfg,
    FrictionDRBamActuatorCfg,
)
from .microduck_velocity_env_cfg import MicroduckRlCfg, make_microduck_velocity_env_cfg


HD1910_M6_JSON = Path(__file__).resolve().parents[1] / "robot" / "hd1910" / "1910_m6.json"

# Upstream (LuwuDynamics) training settings for the 1910 M6 parameters.
HD1910_BAM_OVERRIDES = dict(
    motor_name=None,
    model=None,
    json_path=str(HD1910_M6_JSON),
    kp_fw=5.0,
    vin_range=(7.4, 8.0),
    vin_drop_gain_range=(0.0, 0.2),
    vin_min=7.0,
    delay_min_lag=3,
    delay_max_lag=6,
)


def _to_hd1910(act):
    if not isinstance(act, FrictionDRBamActuatorCfg):
        raise TypeError(f"unexpected actuator cfg {type(act).__name__}")
    cls = (
        FeetechBacklashBamActuatorCfg
        if isinstance(act, BacklashEncoderBamActuatorCfg)
        else FeetechBamActuatorCfg
    )
    kwargs = {f.name: getattr(act, f.name) for f in dataclasses.fields(act) if f.init}
    kwargs.update(HD1910_BAM_OVERRIDES)
    return cls(**kwargs)


def use_hd1910_actuators(cfg: ManagerBasedRlEnvCfg) -> ManagerBasedRlEnvCfg:
    """Swap the robot's BAM actuators for the HD-1910 M6 model, in place."""
    # Robot EntityCfgs are module-level and shared by other tasks: copy first.
    robot = deepcopy(cfg.scene.entities["robot"])
    assert robot.articulation is not None
    robot.articulation.actuators = tuple(_to_hd1910(a) for a in robot.articulation.actuators)
    cfg.scene.entities = {**cfg.scene.entities, "robot": robot}
    return cfg


def make_microduck_hd1910_velocity_env_cfg(
    play: bool = False,
    rough: bool = False,
) -> ManagerBasedRlEnvCfg:
    return use_hd1910_actuators(make_microduck_velocity_env_cfg(play=play, rough=rough))


MicroduckHD1910RlCfg = replace(
    deepcopy(MicroduckRlCfg),
    experiment_name="microduck_hd1910_velocity",
    run_name="hd1910_m6_luwu",
    logger="tensorboard",
)
