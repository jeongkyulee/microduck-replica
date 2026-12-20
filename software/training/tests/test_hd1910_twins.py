"""HD-1910 actuator twins of the six fine-tuned behaviours (duck-1372).

The duck runs Feetech HD-1910 servos. The card (kissqy) policies were trained
on the LuwuDynamics 1910 M6 BAM model at kp_fw=5. Evaluated deterministically
on the XL330 actuator, they failed 77% (walk) and 81% (ground pick) of
episodes, against 8% and 5% on HD-1910. Locks in:
- every twin task is registered and uses the HD-1910 JSON with the upstream
  settings, and no bundled-motor (XL330) fields;
- backlash models keep encoder-through-backlash feedback;
- the base tasks and their shared robot cfgs are left on XL330;
- the twin keeps the base task's experiment dir, so kissqy_init resolves.
"""

import pytest

import mjlab_microduck.tasks  # noqa: F401  (registers tasks)
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg
from mjlab_microduck.actuator.feetech_bam import (
    FeetechBacklashBamActuatorCfg,
    FeetechBamActuatorCfg,
)
from mjlab_microduck.actuator.friction_dr_bam import BacklashEncoderBamActuatorCfg
from mjlab_microduck.tasks import HD1910_TWIN_TASKS
from mjlab_microduck.tasks.microduck_hd1910_env_cfg import HD1910_M6_JSON


def _actuators(cfg):
    return cfg.scene.entities["robot"].articulation.actuators


@pytest.mark.parametrize("base", HD1910_TWIN_TASKS)
@pytest.mark.parametrize("play", [False, True])
def test_twin_uses_hd1910(base, play):
    acts = _actuators(load_env_cfg(f"{base}-HD1910", play=play))
    assert len(acts) == 1
    act = acts[0]
    assert isinstance(act, FeetechBamActuatorCfg | FeetechBacklashBamActuatorCfg)
    assert act.json_path == str(HD1910_M6_JSON)
    assert act.motor_name is None and act.model is None
    assert act.kp_fw == 5.0
    assert act.vin_range == (7.4, 8.0) and act.vin_min == 7.0
    assert (act.delay_min_lag, act.delay_max_lag) == (3, 6)
    assert act.target_names_expr == (r"^(?!passive_).*",)


@pytest.mark.parametrize("base", HD1910_TWIN_TASKS)
def test_backlash_feedback_kept(base):
    base_act = _actuators(load_env_cfg(base))[0]
    twin_act = _actuators(load_env_cfg(f"{base}-HD1910"))[0]
    backlash = isinstance(base_act, BacklashEncoderBamActuatorCfg)
    assert backlash == ("Backlash" in base)
    assert isinstance(twin_act, FeetechBacklashBamActuatorCfg) == backlash


@pytest.mark.parametrize("base", HD1910_TWIN_TASKS)
def test_base_task_untouched(base):
    act = _actuators(load_env_cfg(base))[0]
    assert act.motor_name == "xl330"
    assert act.json_path is None
    assert load_rl_cfg(f"{base}-HD1910").experiment_name == load_rl_cfg(base).experiment_name
