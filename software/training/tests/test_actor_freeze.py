"""MicroduckOnPolicyRunner actor freeze (fine-tuning from an ONNX actor).

Regression: the first version zeroed actor grads while frozen but kept Adam's
per-parameter state. The step count advanced during the freeze, so at unfreeze
bias correction was ~1 and every actor weight moved ~3-6x lr per step; the
walk fine-tune's actions exploded (action_rate_l2 ~ -5e4) right after unfreeze.
"""

import types

import torch

from mjlab_microduck.tasks import MicroduckOnPolicyRunner

LR = 1e-3


def _fake_runner():
    torch.manual_seed(0)
    actor, critic = torch.nn.Linear(4, 2), torch.nn.Linear(4, 1)
    opt = torch.optim.Adam(list(actor.parameters()) + list(critic.parameters()), lr=LR)
    alg = types.SimpleNamespace(actor=actor, critic=critic, optimizer=opt, learning_rate=LR)

    def update():  # one PPO-like step on both networks, constant gradient direction
        opt.zero_grad()
        x = torch.ones(8, 4)
        (actor(x).sum() + critic(x).sum()).backward()
        opt.step()
        alg.learning_rate *= 1.5  # what the adaptive schedule could do; must be undone on unfreeze
        return {}

    alg.update = update
    runner = object.__new__(MicroduckOnPolicyRunner)
    runner.alg = alg
    return runner, alg


def test_actor_fixed_while_frozen_and_critic_learns():
    runner, alg = _fake_runner()
    runner._install_actor_freeze(3)
    a0 = [p.detach().clone() for p in alg.actor.parameters()]
    c0 = [p.detach().clone() for p in alg.critic.parameters()]
    for _ in range(3):
        alg.update()
    assert all(torch.equal(p, q) for p, q in zip(alg.actor.parameters(), a0))
    assert not all(torch.equal(p, q) for p, q in zip(alg.critic.parameters(), c0))


def test_unfreeze_resets_actor_optimizer_state_and_lr():
    runner, alg = _fake_runner()
    runner._install_actor_freeze(50)
    for _ in range(50):
        alg.update()
    for p in alg.actor.parameters():
        assert p not in alg.optimizer.state  # bias correction restarts
    assert alg.learning_rate == LR
    assert all(g["lr"] == LR for g in alg.optimizer.param_groups)

    before = [p.detach().clone() for p in alg.actor.parameters()]
    alg.update()  # first real actor step: a fresh Adam step moves each weight by ~lr
    step = max(float((p - q).abs().max()) for p, q in zip(alg.actor.parameters(), before))
    assert step <= LR * 1.01
