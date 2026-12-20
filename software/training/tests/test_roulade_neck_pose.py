"""Roulade post-landing neck term (duck-1372).

The heavier-head fine-tune parked the head turned ~139° backwards after the
roll because the landing rewards scored the legs only. Locks in:
- the term is registered on the roulade task with a positive weight, on the
  four neck joints, behind the same completion gate as the landing annuity;
- it pays 1 at HOME, has gradient even at the observed 2.42 rad head_yaw,
  and pays nothing before the roll is complete.
"""

from types import SimpleNamespace

import pytest
import torch

import mjlab_microduck.tasks  # noqa: F401  (registers tasks; resolves import order)
from mjlab_microduck.tasks import mdp
from mjlab_microduck.tasks import microduck_roulade_env_cfg as rcfg


def test_neck_term_registered():
    cfg = rcfg.make_microduck_roulade_env_cfg()
    term = cfg.rewards["roulade_neck_pose_after_roll"]
    assert term.func is mdp.roulade_neck_pose_after_roll
    assert term.weight > 0  # returns [0, 1] -> positive weight
    assert term.params["joint_indices"] == [5, 6, 7, 8]
    landing = cfg.rewards["roulade_landing_composite"].params
    assert term.params["gate_lo"] == landing["gate_lo"]
    assert term.params["gate_hi"] == landing["gate_hi"]


def _score(monkeypatch, neck, gate=1.0):
    default = torch.zeros(1, 14)
    default[0, 5:7] = 0.35
    pos = default.clone()
    pos[0, 5:9] = torch.tensor(neck)
    monkeypatch.setattr(mdp, "_update_roulade_accum", lambda env, asset: None)
    monkeypatch.setattr(mdp, "_servo_joint_pos", lambda env, asset: pos)
    monkeypatch.setattr(mdp, "_servo_default_joint_pos", lambda env, asset: default)
    monkeypatch.setattr(
        mdp, "_roulade_completion_gate", lambda env, lo, hi, require_head=False: torch.tensor([gate])
    )
    env = SimpleNamespace(scene={"robot": object()})
    return mdp.roulade_neck_pose_after_roll(env, joint_indices=[5, 6, 7, 8]).item()


def test_neck_score_shape(monkeypatch):
    home = _score(monkeypatch, [0.35, 0.35, 0.0, 0.0])
    observed = _score(monkeypatch, [-0.75, -1.22, 2.42, 0.0])  # the parked pose
    yaw_half = _score(monkeypatch, [-0.75, -1.22, 1.2, 0.0])
    assert home == pytest.approx(1.0)
    assert observed < yaw_half < home  # gradient even from a head turned round
    assert _score(monkeypatch, [0.35, 0.35, 0.0, 0.0], gate=0.0) == 0.0
