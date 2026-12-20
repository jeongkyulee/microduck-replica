import os

import torch
from mjlab.tasks.registry import load_env_cfg, load_rl_cfg, register_mjlab_task
from mjlab.tasks.velocity.rl import VelocityOnPolicyRunner

# Fine-tuning from a deployed ONNX policy (see scripts/onnx_to_checkpoint.py):
# number of PPO updates during which the recovered actor stays frozen so the
# fresh critic can learn the value function first. 0 (default) = off.
ACTOR_FREEZE_ENV_VAR = "MICRODUCK_ACTOR_FREEZE_ITERS"


class MicroduckOnPolicyRunner(VelocityOnPolicyRunner):
    def __init__(self, env, train_cfg: dict, log_dir=None, device="cpu", **kwargs):
        super().__init__(env, train_cfg, log_dir, device, **kwargs)
        # resolve_symmetry_config injects _env into train_cfg["algorithm"]["symmetry_cfg"]
        # in-place, sharing the same dict object with self.alg.symmetry.  Replace the
        # train_cfg reference with a copy that omits _env so dump_yaml can serialize the
        # config (MjSpec is not picklable), without touching the PPO's internal reference.
        alg = train_cfg.get("algorithm", {})
        sym = alg.get("symmetry_cfg") if isinstance(alg, dict) else None
        if isinstance(sym, dict) and "_env" in sym:
            alg["symmetry_cfg"] = {k: v for k, v in sym.items() if k != "_env"}

        freeze = int(os.environ.get(ACTOR_FREEZE_ENV_VAR, "0"))
        if freeze > 0:
            self._install_actor_freeze(freeze)

    def load(self, path: str, load_cfg: dict | None = None, strict: bool = True, map_location: str | None = None):
        """Actor-only checkpoints (from a deployed ONNX) keep the fresh critic and optimizer."""
        if load_cfg is None:
            peek = torch.load(path, map_location="cpu", weights_only=True)
            if peek.get("microduck_actor_only"):
                load_cfg = {"actor": True, "critic": False, "optimizer": False, "iteration": True}
                print(f"[finetune] actor-only checkpoint {path}: critic and optimizer start fresh")
        return super().load(path, load_cfg, strict, map_location)

    def _install_actor_freeze(self, num_updates: int) -> None:
        """Keep the actor (incl. its action std) fixed for the first num_updates PPO updates.

        Gradients are zeroed and the parameters are restored after each update as a
        hard guarantee. With the actor fixed, KL is exactly 0, so the adaptive
        learning rate does not drift either.

        On unfreeze the optimizer state of the actor parameters is DROPPED. Adam
        keeps a per-parameter step count that kept advancing on the zeroed grads;
        with bias correction already ~1, the first real gradients would have moved
        every actor weight by ~3-6x the learning rate per step (observed: actions
        exploding to action_rate_l2 ~ -5e4 right after the unfreeze). Fresh state
        restarts bias correction so the first actor step is the usual lr-sized one.
        """
        actor = self.alg.actor
        state = {"done": 0}
        base_lr = float(self.alg.learning_rate)

        def unfreeze() -> None:
            opt = self.alg.optimizer
            for p in actor.parameters():
                opt.state.pop(p, None)
            self.alg.learning_rate = base_lr
            for group in opt.param_groups:
                group["lr"] = base_lr
            print(f"[finetune] actor unfrozen after {num_updates} critic-only updates "
                  f"(actor optimizer state reset, lr={base_lr:g})")

        def frozen() -> bool:
            return state["done"] < num_updates

        for p in actor.parameters():
            p.register_hook(lambda g: torch.zeros_like(g) if frozen() else g)

        orig_update = self.alg.update

        def update(*args, **kwargs):
            if not frozen():
                return orig_update(*args, **kwargs)
            snapshot = [p.detach().clone() for p in actor.parameters()]
            out = orig_update(*args, **kwargs)
            with torch.no_grad():
                for p, s in zip(actor.parameters(), snapshot):
                    p.copy_(s)
            state["done"] += 1
            if not frozen():
                unfreeze()
            return out

        self.alg.update = update
        print(f"[finetune] actor frozen for the first {num_updates} updates")


from .microduck_velocity_env_cfg import (
    make_microduck_velocity_env_cfg,
    MicroduckRlCfg,
)
from .microduck_standup_env_cfg import (
    make_microduck_standup_env_cfg,
    MicroduckStandUpRlCfg,
)
from .microduck_velstand_env_cfg import (
    make_microduck_velstand_env_cfg,
    MicroduckVelStandRlCfg,
)
from .microduck_ground_pick_env_cfg import (
    make_microduck_ground_pick_env_cfg,
    MicroduckGroundPickRlCfg,
)
from .microduck_ball_kick_env_cfg import (
    make_microduck_ball_kick_env_cfg,
    MicroduckBallKickRlCfg,
    MicroduckBallKickLeftRlCfg,
)
from .microduck_sitstand_env_cfg import (
    make_microduck_sitstand_env_cfg,
    MicroduckSitStandRlCfg,
)
from .microduck_velocity_rollers_env_cfg import (
    make_microduck_velocity_rollers_env_cfg,
    MicroduckRollersRlCfg,
)
from .microduck_velocity_swizzle_env_cfg import (
    make_microduck_velocity_swizzle_env_cfg,
    MicroduckSwizzleRlCfg,
)
from .microduck_roller_crouch_env_cfg import (
    make_microduck_roller_crouch_env_cfg,
    MicroduckRollerCrouchRlCfg,
)
from .microduck_roller_slope_env_cfg import (
    make_microduck_roller_slope_env_cfg,
    MicroduckRollerSlopeRlCfg,
)
from .microduck_roller_standup_env_cfg import (
    make_microduck_roller_standup_env_cfg,
    MicroduckRollerStandUpRlCfg,
)
from .microduck_spin_env_cfg import (
    make_microduck_spin_env_cfg,
    MicroduckSpinRlCfg,
)
from .microduck_roulade_env_cfg import (
    make_microduck_roulade_env_cfg,
    MicroduckRouladeRlCfg,
)
from .backlash import make_backlash_variant
from .microduck_hd1910_env_cfg import (
    MicroduckHD1910RlCfg,
    make_microduck_hd1910_velocity_env_cfg,
    use_hd1910_actuators,
)
from .microduck_balance_env_cfg import (
    MicroduckBalanceRlCfg,
    make_microduck_balance_env_cfg,
)

register_mjlab_task(
    task_id="Mjlab-Balance-Flat-MicroDuck-HD1910",
    env_cfg=make_microduck_balance_env_cfg(),
    play_env_cfg=make_microduck_balance_env_cfg(play=True),
    rl_cfg=MicroduckBalanceRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Feetech replica baseline; separate IDs preserve the upstream XL330 tasks.
for _terrain, _rough in (("Flat", False), ("Rough", True)):
    register_mjlab_task(
        task_id=f"Mjlab-Velocity-{_terrain}-MicroDuck-HD1910",
        env_cfg=make_microduck_hd1910_velocity_env_cfg(rough=_rough),
        play_env_cfg=make_microduck_hd1910_velocity_env_cfg(play=True, rough=_rough),
        rl_cfg=MicroduckHD1910RlCfg,
        runner_cls=MicroduckOnPolicyRunner,
    )

# Standard velocity task
register_mjlab_task(
    task_id="Mjlab-Velocity-Flat-MicroDuck",
    env_cfg=make_microduck_velocity_env_cfg(),
    play_env_cfg=make_microduck_velocity_env_cfg(play=True),
    rl_cfg=MicroduckRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

register_mjlab_task(
    task_id="Mjlab-Velocity-Rough-MicroDuck",
    env_cfg=make_microduck_velocity_env_cfg(rough=True),
    play_env_cfg=make_microduck_velocity_env_cfg(play=True, rough=True),
    rl_cfg=MicroduckRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# VelStand — walking + fall recovery + body pose control in one policy.
register_mjlab_task(
    task_id="Mjlab-VelStand-Flat-MicroDuck",
    env_cfg=make_microduck_velstand_env_cfg(),
    play_env_cfg=make_microduck_velstand_env_cfg(play=True),
    rl_cfg=MicroduckVelStandRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-MicroDuck",
    env_cfg=make_microduck_velstand_env_cfg(rough=True),
    play_env_cfg=make_microduck_velstand_env_cfg(play=True, rough=True),
    rl_cfg=MicroduckVelStandRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Stand-up task — robot starts inverted (lying on back) and must stand up
register_mjlab_task(
    task_id="Mjlab-StandUp-Flat-MicroDuck",
    env_cfg=make_microduck_standup_env_cfg(),
    play_env_cfg=make_microduck_standup_env_cfg(play=True),
    rl_cfg=MicroduckStandUpRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

register_mjlab_task(
    task_id="Mjlab-StandUp-Rough-MicroDuck",
    env_cfg=make_microduck_standup_env_cfg(rough=True),
    play_env_cfg=make_microduck_standup_env_cfg(play=True, rough=True),
    rl_cfg=MicroduckStandUpRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# SitStand task — commanded sit ↔ stand in one policy, gently, head commandable
register_mjlab_task(
    task_id="Mjlab-SitStand-Flat-MicroDuck",
    env_cfg=make_microduck_sitstand_env_cfg(),
    play_env_cfg=make_microduck_sitstand_env_cfg(play=True),
    rl_cfg=MicroduckSitStandRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

register_mjlab_task(
    task_id="Mjlab-SitStand-Rough-MicroDuck",
    env_cfg=make_microduck_sitstand_env_cfg(rough=True),
    play_env_cfg=make_microduck_sitstand_env_cfg(play=True, rough=True),
    rl_cfg=MicroduckSitStandRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Ground-pick task — crouch, touch the ground with the mouth tip, return to stand
register_mjlab_task(
    task_id="Mjlab-GroundPick-Flat-MicroDuck",
    env_cfg=make_microduck_ground_pick_env_cfg(),
    play_env_cfg=make_microduck_ground_pick_env_cfg(play=True),
    rl_cfg=MicroduckGroundPickRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# BallKick task — kick a 70mm/15g ball forward hard with the right foot from a
# standing start (flat terrain only — a ball on rough terrain is another task).
register_mjlab_task(
    task_id="Mjlab-BallKick-Flat-MicroDuck",
    env_cfg=make_microduck_ball_kick_env_cfg(),
    play_env_cfg=make_microduck_ball_kick_env_cfg(play=True),
    rl_cfg=MicroduckBallKickRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

register_mjlab_task(
    task_id="Mjlab-GroundPick-Rough-MicroDuck",
    env_cfg=make_microduck_ground_pick_env_cfg(rough=True),
    play_env_cfg=make_microduck_ground_pick_env_cfg(play=True, rough=True),
    rl_cfg=MicroduckGroundPickRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Roller skate velocity task (passive-wheel model; historical task id kept)
register_mjlab_task(
    task_id="Mjlab-Velocity-Flat-MicroDuck-Rollers",
    env_cfg=make_microduck_velocity_rollers_env_cfg(),
    play_env_cfg=make_microduck_velocity_rollers_env_cfg(play=True),
    rl_cfg=MicroduckRollersRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Roller SWIZZLE task — clean classic swizzle (symmetric, feet grounded).
register_mjlab_task(
    task_id="Mjlab-Velocity-Swizzle-MicroDuck",
    env_cfg=make_microduck_velocity_swizzle_env_cfg(),
    play_env_cfg=make_microduck_velocity_swizzle_env_cfg(play=True),
    rl_cfg=MicroduckSwizzleRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

register_mjlab_task(
    task_id="Mjlab-RollerCrouch-Flat-MicroDuck",
    env_cfg=make_microduck_roller_crouch_env_cfg(),
    play_env_cfg=make_microduck_roller_crouch_env_cfg(play=True),
    rl_cfg=MicroduckRollerCrouchRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

register_mjlab_task(
    task_id="Mjlab-RollerSlope-Flat-MicroDuck",
    env_cfg=make_microduck_roller_slope_env_cfg(),
    play_env_cfg=make_microduck_roller_slope_env_cfg(play=True),
    rl_cfg=MicroduckRollerSlopeRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Roller STANDUP — se relever sur rollers (policy dédiée, départ au sol).
register_mjlab_task(
    task_id="Mjlab-RollerStandUp-Flat-MicroDuck",
    env_cfg=make_microduck_roller_standup_env_cfg(),
    play_env_cfg=make_microduck_roller_standup_env_cfg(play=True),
    rl_cfg=MicroduckRollerStandUpRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Spin task — rotation rapide sur place, sur rollers (slot ground-pick).
register_mjlab_task(
    task_id="Mjlab-Spin-Flat-MicroDuck",
    env_cfg=make_microduck_spin_env_cfg(),
    play_env_cfg=make_microduck_spin_env_cfg(play=True),
    rl_cfg=MicroduckSpinRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Roulade — forward roll over the flat head top, land back on the feet.
register_mjlab_task(
    task_id="Mjlab-Roulade-Flat-MicroDuck",
    env_cfg=make_microduck_roulade_env_cfg(),
    play_env_cfg=make_microduck_roulade_env_cfg(play=True),
    rl_cfg=MicroduckRouladeRlCfg,
    runner_cls=MicroduckOnPolicyRunner,
)

# Backlash variants — ±1° serial gear play per servo + encoder-through-backlash
# actuator feedback and joint obs (see tasks/backlash.py). Each family keeps its
# base task's collision model: Velocity → robot_walk_backlash.xml,
# VelStand/StandUp → robot_allcollisions_backlash.xml. Obs/action dims are
# unchanged vs the base tasks.
from mjlab_microduck.robot.microduck_constants import (
    MICRODUCK_BACKLASH_ROBOT_CFG,
    MICRODUCK_ROLLERS_BACKLASH_ROBOT_CFG,
    MICRODUCK_WALK_BACKLASH_ROBOT_CFG,
)

# (task_id, make_fn, make_kwargs, rl_cfg, backlash robot cfg). Task ids mirror
# the base ids with "-Backlash" inserted. Walk-model tasks get the walk
# backlash robot, roller tasks the wheels+backlash robot, the rest the
# allcollisions backlash robot — same model as their base task in each case.
_BL_ALLCOL = MICRODUCK_BACKLASH_ROBOT_CFG
_BL_WALK = MICRODUCK_WALK_BACKLASH_ROBOT_CFG
_BL_ROLLERS = MICRODUCK_ROLLERS_BACKLASH_ROBOT_CFG
_BACKLASH_TASKS = (
    ("Mjlab-Velocity-Flat-Backlash-MicroDuck", make_microduck_velocity_env_cfg, {}, MicroduckRlCfg, _BL_WALK),
    ("Mjlab-Velocity-Rough-Backlash-MicroDuck", make_microduck_velocity_env_cfg, {"rough": True}, MicroduckRlCfg, _BL_WALK),
    ("Mjlab-VelStand-Flat-Backlash-MicroDuck", make_microduck_velstand_env_cfg, {}, MicroduckVelStandRlCfg, _BL_ALLCOL),
    ("Mjlab-VelStand-Rough-Backlash-MicroDuck", make_microduck_velstand_env_cfg, {"rough": True}, MicroduckVelStandRlCfg, _BL_ALLCOL),
    ("Mjlab-StandUp-Flat-Backlash-MicroDuck", make_microduck_standup_env_cfg, {}, MicroduckStandUpRlCfg, _BL_ALLCOL),
    ("Mjlab-StandUp-Rough-Backlash-MicroDuck", make_microduck_standup_env_cfg, {"rough": True}, MicroduckStandUpRlCfg, _BL_ALLCOL),
    ("Mjlab-SitStand-Flat-Backlash-MicroDuck", make_microduck_sitstand_env_cfg, {}, MicroduckSitStandRlCfg, _BL_ALLCOL),
    ("Mjlab-SitStand-Rough-Backlash-MicroDuck", make_microduck_sitstand_env_cfg, {"rough": True}, MicroduckSitStandRlCfg, _BL_ALLCOL),
    ("Mjlab-GroundPick-Flat-Backlash-MicroDuck", make_microduck_ground_pick_env_cfg, {}, MicroduckGroundPickRlCfg, _BL_ALLCOL),
    ("Mjlab-GroundPick-Rough-Backlash-MicroDuck", make_microduck_ground_pick_env_cfg, {"rough": True}, MicroduckGroundPickRlCfg, _BL_ALLCOL),
    ("Mjlab-BallKick-Flat-Backlash-MicroDuck", make_microduck_ball_kick_env_cfg, {}, MicroduckBallKickRlCfg, _BL_ALLCOL),
    ("Mjlab-BallKickLeft-Flat-Backlash-MicroDuck", make_microduck_ball_kick_env_cfg, {"kick_foot": "left"}, MicroduckBallKickLeftRlCfg, _BL_ALLCOL),
    ("Mjlab-Velocity-Flat-Backlash-MicroDuck-Rollers", make_microduck_velocity_rollers_env_cfg, {}, MicroduckRollersRlCfg, _BL_ROLLERS),
    ("Mjlab-Velocity-Swizzle-Backlash-MicroDuck", make_microduck_velocity_swizzle_env_cfg, {}, MicroduckSwizzleRlCfg, _BL_ROLLERS),
    ("Mjlab-RollerCrouch-Flat-Backlash-MicroDuck", make_microduck_roller_crouch_env_cfg, {}, MicroduckRollerCrouchRlCfg, _BL_ROLLERS),
    ("Mjlab-RollerSlope-Flat-Backlash-MicroDuck", make_microduck_roller_slope_env_cfg, {}, MicroduckRollerSlopeRlCfg, _BL_ROLLERS),
)
for _task_id, _make_cfg, _kw, _rl_cfg, _robot_cfg in _BACKLASH_TASKS:
    register_mjlab_task(
        task_id=_task_id,
        env_cfg=make_backlash_variant(_make_cfg(**_kw), _robot_cfg),
        play_env_cfg=make_backlash_variant(_make_cfg(play=True, **_kw), _robot_cfg),
        rl_cfg=_rl_cfg,
        runner_cls=MicroduckOnPolicyRunner,
    )

# duck-1372 (HD-1910 build): HD-1910 actuator twins of the six fine-tuned card
# behaviours. Same env, obs, rewards and experiment dir as the base task; only
# the BAM actuator differs (the card policies were trained on it).
HD1910_TWIN_TASKS = (
    "Mjlab-VelStand-Rough-Backlash-MicroDuck",
    "Mjlab-SitStand-Flat-MicroDuck",
    "Mjlab-GroundPick-Flat-Backlash-MicroDuck",
    "Mjlab-Roulade-Flat-MicroDuck",
    "Mjlab-BallKick-Flat-MicroDuck",
    "Mjlab-BallKickLeft-Flat-Backlash-MicroDuck",
)
for _base in HD1910_TWIN_TASKS:
    register_mjlab_task(
        task_id=f"{_base}-HD1910",
        env_cfg=use_hd1910_actuators(load_env_cfg(_base)),
        play_env_cfg=use_hd1910_actuators(load_env_cfg(_base, play=True)),
        rl_cfg=load_rl_cfg(_base),
        runner_cls=MicroduckOnPolicyRunner,
    )


# 2026-12-13: on the real duck the HD-1910 walk fine-tune walks a little, then falls.
# "-Robust" widens what the sim throws at it: longer and more variable command delay,
# more battery sag, harder pushes. Same obs / rewards / experiment dir as the twin.
def _robust_walk(cfg):
    import dataclasses
    from copy import deepcopy

    cfg = deepcopy(cfg)
    robot = cfg.scene.entities["robot"]
    robot.articulation.actuators = tuple(
        dataclasses.replace(a, delay_min_lag=2, delay_max_lag=8, vin_range=(6.8, 8.2),
                            vin_drop_gain_range=(0.0, 0.3), vin_min=6.5)
        for a in robot.articulation.actuators
    )
    push = cfg.events.get("push_robot")
    if push is not None:
        push.params["velocity_range"] = {"x": (-0.5, 0.5), "y": (-0.5, 0.5)}
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-Robust",
    env_cfg=_robust_walk(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910")),
    play_env_cfg=_robust_walk(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910", play=True)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


LOW_WALK_TARGET_Z = 0.103  # trunk z; the robust walk stood at ~0.118 (knees ~2 deg)


def _low_walk(cfg):
    """Robust walk + lower trunk: knees bent, CoM ~1.5 cm lower (user, 12-13)."""
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    cfg = _robust_walk(cfg)
    cfg.rewards["trunk_height_low"] = RewardTermCfg(
        func=_m.trunk_height_upright_gaussian, weight=1.5,
        params={"target": LOW_WALK_TARGET_Z, "std": 0.01},
    )
    hp = cfg.rewards.get("height_progress")
    if hp is not None and "ceiling" in hp.params:
        hp.params["ceiling"] = LOW_WALK_TARGET_Z
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-Low",
    env_cfg=_low_walk(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910")),
    play_env_cfg=_low_walk(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910", play=True)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


def _getup_side(cfg):
    """Get-up skill: every episode starts lying; roll to the side the head looks, then stand.

    Weaker supply (6.4-7.6 V) than the walk so the sim can't just pop up on
    torque the real servos don't have (the walk got up in 0.6 s in sim and not
    at all on the robot).
    """
    import dataclasses
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    cfg = _robust_walk(cfg)
    robot = cfg.scene.entities["robot"]
    robot.articulation.actuators = tuple(
        dataclasses.replace(a, vin_range=(6.4, 7.6), vin_min=6.0) for a in robot.articulation.actuators
    )
    for k in ("prone_init_prob", "standing_envs", "head_pose_range", "body_pose_range"):
        cfg.curriculum.pop(k, None)  # these would re-widen the zero commands / prone mix
    cfg.events["random_prone_init"].params.update(prone_prob=1.0, face_down_prob=0.5, crouch_prob=0.0)
    cfg.events.pop("push_robot", None)
    tw = cfg.commands["twist"]
    tw.ranges.lin_vel_x = tw.ranges.lin_vel_y = tw.ranges.ang_vel_z = (0.0, 0.0)
    tw.rel_standing_envs = 1.0
    tw.ranges.heading = None
    tw.heading_command = False  # heading control would turn a zero command into yaw turns
    hp = cfg.commands["head_pose"]
    hp.ranges = tuple((0.0, 0.0) for _ in hp.ranges)
    bp = cfg.commands["body_pose"]
    bp.ranges = tuple((0.0, 0.0) for _ in bp.ranges)
    cfg.episode_length_s = 6.0
    cfg.rewards["getup_roll_toward_head"] = RewardTermCfg(func=_m.getup_roll_toward_head, weight=6.0)  # 2.0 until 12-13 19:10: sim popped up without rolling
    cfg.rewards["getup_head_turn"] = RewardTermCfg(func=_m.getup_head_turn, weight=1.5)  # was 0.5
    cfg.rewards["head_yaw_soft_limit"] = RewardTermCfg(func=_m.head_yaw_soft_limit, weight=-5.0)
    return cfg


register_mjlab_task(
    task_id="Mjlab-GetUpSide-Rough-Backlash-MicroDuck-HD1910",
    env_cfg=_getup_side(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910")),
    play_env_cfg=_getup_side(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910", play=True)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


def _getup_back(cfg):
    """Get-up from lying on the back: roll to the side/belly first, no sitting straight up."""
    import math as _math
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    cfg = _getup_side(cfg)
    cfg.events["random_prone_init"].params.update(face_down_prob=0.0)
    cfg.episode_length_s = 8.0
    cfg.rewards["getup_roll_toward_head"].params = {"max_turn_rad": _math.pi}
    cfg.rewards["getup_back_rise_block"] = RewardTermCfg(func=_m.getup_back_rise_block, weight=-4.0)
    return cfg


register_mjlab_task(
    task_id="Mjlab-GetUpBack-Rough-Backlash-MicroDuck-HD1910",
    env_cfg=_getup_back(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910")),
    play_env_cfg=_getup_back(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910", play=True)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


def _walk_getup(cfg):
    """Robust walk that also knows the back get-up (user 12-13: after the roulade, and after
    falling backwards, the duck lies on its back and the walk can't get up).

    Normal walking commands and pushes stay. 45% of resets lie down, mostly on the back;
    the side-roll terms from GetUpBack apply only while fallen / in back-start episodes.
    """
    import math as _math
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    cfg = _robust_walk(cfg)
    cfg.curriculum.pop("prone_init_prob", None)
    cfg.events["random_prone_init"].params.update(prone_prob=0.45, face_down_prob=0.3, crouch_prob=0.1)
    cfg.rewards["getup_roll_toward_head"] = RewardTermCfg(
        func=_m.getup_roll_toward_head, weight=3.0,  # 6.0 farmed (12-14)
        params={"max_turn_rad": _math.pi, "back_start_only": True})  # fall-roll-rise cycles out-earned walking
    # 0.3, not 1.5: lying with the head turned must not out-earn fallen_tax (-0.5) in 20 s episodes
    cfg.rewards["getup_head_turn"] = RewardTermCfg(func=_m.getup_head_turn, weight=0.3, params={"back_start_only": True})
    cfg.rewards["head_yaw_soft_limit"] = RewardTermCfg(func=_m.head_yaw_soft_limit, weight=-5.0)
    cfg.rewards["getup_back_rise_block"] = RewardTermCfg(func=_m.getup_back_rise_block, weight=-4.0)
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp",
    env_cfg=_walk_getup(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910")),
    play_env_cfg=_walk_getup(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910", play=True)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-14: on the real duck both kicks fall right away (heavy head); in sim they
# never fall. "-Robust" kick: weaker/laggier servos (low battery, sag, 2-8 step delay),
# head payload 50-120 g instead of 50-80 g, pushes ramped up to +-0.4 m/s.
KICK_ROBUST_PAYLOAD_KG = (0.050, 0.120)


def _head120(cfg, push_xy=None, push_full_iter=300):
    """Heavy-head robust variant shared by every skill (2026-12-14).

    Weak/laggy servos (low battery, sag, 2-8 step delay), head payload
    KICK_ROBUST_PAYLOAD_KG. If push_xy is given, push_robot uses +-push_xy and any
    push curriculum is replaced by a short ramp (half strength at 0, full at
    push_full_iter): runs resume a trained policy with the step counter at 0.
    """
    import dataclasses
    import math
    from copy import deepcopy
    from mjlab_microduck.robot.microduck_constants import HEAD_PAYLOAD_MASS

    cfg = deepcopy(cfg)
    robot = cfg.scene.entities["robot"]
    robot.articulation.actuators = tuple(
        dataclasses.replace(a, delay_min_lag=2, delay_max_lag=8, vin_range=(6.4, 7.8),
                            vin_drop_gain_range=(0.0, 0.3), vin_min=6.0)
        for a in robot.articulation.actuators
    )
    ev = cfg.events.get("randomize_head_payload_mass")
    assert ev is not None, "task has no head payload randomization"
    lo, hi = (m / HEAD_PAYLOAD_MASS for m in KICK_ROBUST_PAYLOAD_KG)
    ev.params["alpha_range"] = (math.log(lo) / 2.0, math.log(hi) / 2.0)
    push = cfg.events.get("push_robot")
    if push is not None and push_xy is not None:
        full = {"x": (-push_xy, push_xy), "y": (-push_xy, push_xy)}
        half = {"x": (-push_xy / 2, push_xy / 2), "y": (-push_xy / 2, push_xy / 2)}
        push.params["velocity_range"] = full
        cur = cfg.curriculum.get("push_magnitude")
        if cur is not None:
            cur.params["push_stages"] = [
                {"step": 0, "velocity_range": half},
                {"step": push_full_iter * 24, "velocity_range": full},
            ]
    return cfg


def _robust_kick(cfg):
    # Kept as first run (keeps the kick push curriculum, final stage +-0.4).
    cfg = _head120(cfg)
    push = cfg.events.get("push_robot")
    if push is not None:
        push.params["velocity_range"] = {"x": (-0.4, 0.4), "y": (-0.4, 0.4)}
    cur = cfg.curriculum.get("push_magnitude")
    if cur is not None:
        cur.params["push_stages"][-1]["velocity_range"] = {"x": (-0.4, 0.4), "y": (-0.4, 0.4)}
    return cfg


for _base in ("Mjlab-BallKick-Flat-MicroDuck", "Mjlab-BallKickLeft-Flat-Backlash-MicroDuck"):
    register_mjlab_task(
        task_id=f"{_base}-HD1910-Robust",
        env_cfg=_robust_kick(load_env_cfg(f"{_base}-HD1910")),
        play_env_cfg=_robust_kick(load_env_cfg(f"{_base}-HD1910", play=True)),
        rl_cfg=load_rl_cfg(_base),
        runner_cls=MicroduckOnPolicyRunner,
    )


# 2026-12-14: every card skill retrained for the 50-120 g head (finetune/head120/).
_HEAD120_TASKS = (
    # (new task id, base task id, push_xy)
    ("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-Head120", "Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", 0.5),
    ("Mjlab-SitStand-Flat-MicroDuck-HD1910-Head120", "Mjlab-SitStand-Flat-MicroDuck-HD1910", 0.4),
    ("Mjlab-GroundPick-Flat-Backlash-MicroDuck-HD1910-Head120", "Mjlab-GroundPick-Flat-Backlash-MicroDuck-HD1910", 0.2),
    ("Mjlab-Roulade-Flat-MicroDuck-HD1910-Head120", "Mjlab-Roulade-Flat-MicroDuck-HD1910", None),
)
for _tid, _base, _push in _HEAD120_TASKS:
    register_mjlab_task(
        task_id=_tid,
        env_cfg=_head120(load_env_cfg(_base), push_xy=_push),
        play_env_cfg=_head120(load_env_cfg(_base, play=True), push_xy=_push),
        rl_cfg=load_rl_cfg(_base),
        runner_cls=MicroduckOnPolicyRunner,
    )


# 2026-12-15 (user): lower posture fitted to the heavy head, neck not so upright.
# Trunk ~0.8 cm lower than the head120 walk (moderate; the 12-13 "Low" walk went to
# 0.103 and balanced worse on the real duck) and a zero head command now means
# HOME + LOW_HEAD_OFFSET: neck +0.50, head +0.85 rad lowers the head CoM ~2 cm
# (23.6 -> 21.5 cm in the HOME frame), robot CoM ~0.9 cm, face ~20 deg down,
# robot CoM x unchanged within 4 mm (measured with MuJoCo on the allcollisions model).
LOWPOSE_TARGET_Z = 0.110
LOW_HEAD_OFFSET = (0.50, 0.85, 0.0, 0.0)


def _low_pose(cfg):
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    cfg = _head120(cfg, push_xy=0.5)
    cfg.rewards["trunk_height_low"] = RewardTermCfg(
        func=_m.trunk_height_upright_gaussian, weight=1.5,
        params={"target": LOWPOSE_TARGET_Z, "std": 0.01},
    )
    hp = cfg.rewards.get("height_progress")
    if hp is not None and "ceiling" in hp.params:
        hp.params["ceiling"] = LOWPOSE_TARGET_Z
    for k in ("head_pose_tracking", "head_pose_bias"):
        cfg.rewards[k].params["cmd_offset"] = LOW_HEAD_OFFSET
    return _steady_stand(cfg)


# 2026-12-16 (user): the real duck trembles standing still; must stand well under
# many variations. Stand-still rewards (zero command + upright only), more
# standing practice, and per-robot motor strength (kp 0.75-1.1, battery down to 6.0 V).
STEADY_STANDING_FRACTION = 0.40
STEADY_KP_RANGE = (0.75, 1.10)
STEADY_VIN_RANGE = (6.0, 7.8)


def _steady_stand(cfg):
    import dataclasses
    from mjlab.managers import EventTermCfg
    from mjlab.managers.reward_manager import RewardTermCfg
    from mjlab.managers.scene_entity_config import SceneEntityCfg
    from . import mdp as _m

    cfg.rewards["stand_still"] = RewardTermCfg(func=_m.stand_still_composite, weight=2.0)
    cfg.rewards["stand_feet_lifted"] = RewardTermCfg(func=_m.stand_feet_lifted_cost, weight=-0.5)
    cur = cfg.curriculum.get("standing_envs")
    assert cur is not None
    cur.params["standing_stages"] = [{"step": 0, "rel_standing_envs": STEADY_STANDING_FRACTION}]
    cfg.events["randomize_motor_gains"] = EventTermCfg(
        func=_m.randomize_motor_strength, mode="reset",
        params={"asset_cfg": SceneEntityCfg("robot"), "kp_range": STEADY_KP_RANGE},
    )
    robot = cfg.scene.entities["robot"]
    robot.articulation.actuators = tuple(
        dataclasses.replace(a, vin_range=STEADY_VIN_RANGE, vin_min=5.6)
        for a in robot.articulation.actuators
    )
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose",
    env_cfg=_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp")),
    play_env_cfg=_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-16 real-duck logs (finetune/lowpose/README.md): the card runtime clamps every
# joint target to its calibration limits (sim ctrlrange is ±10 rad, never clamped). On its
# back the duck pinned its legs at the limits and never rolled. Train with the SAME clamp
# (action clip on the absolute target) + a cost for pinning legs at limits while fallen.
# Limits copied from the card's /etc/robot/feetech-ft5/hd1910-calibration.toml (12-16).
CARD_JOINT_LIMITS = {
    "left_hip_yaw": (-0.4363, 0.5236),
    "left_hip_roll": (-0.3840, 0.3840),
    "left_hip_pitch": (-1.5708, 1.5708),
    "left_knee": (-1.5708, 1.5708),
    "left_ankle": (-1.2217, 1.2217),
    "neck_pitch": (-1.5708, 1.2217),
    "head_pitch": (-1.5708, 1.5708),
    "head_yaw": (-1.5708, 1.5708),
    "head_roll": (-0.3491, 0.3491),
    "right_hip_yaw": (-0.5236, 0.4363),
    "right_hip_roll": (-0.3840, 0.3840),
    "right_hip_pitch": (-1.5708, 1.5708),
    "right_knee": (-1.5708, 1.5708),
    "right_ankle": (-1.2217, 1.2217),
}
CARD_LEG_JOINTS = [n for n in CARD_JOINT_LIMITS if "hip" in n or "knee" in n or "ankle" in n]


def _card_limits(cfg, pin_weight=None):
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    act = cfg.actions["joint_pos"]
    act.clip = {f"^{n}$": lim for n, lim in CARD_JOINT_LIMITS.items()}
    if pin_weight is not None:
        cfg.rewards["fallen_limit_pinning"] = RewardTermCfg(
            func=_m.fallen_limit_pinning_cost, weight=pin_weight,
            params={"limits": {n: CARD_JOINT_LIMITS[n] for n in CARD_LEG_JOINTS}},
        )
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-CardLimits",
    env_cfg=_card_limits(_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp")), pin_weight=-2.0),
    play_env_cfg=_card_limits(_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True)), pin_weight=-2.0),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-16 (user): kicks in the low pose, softer, weight over the support foot, soft
# landing, card joint limits, per-robot motor strength. Resumes the 12-14 -Robust kicks.
KICK_LOW_TARGET_SPEED = 0.5   # m/s (was 1.0): smaller swing
KICK_LOW_STAND_Z = LOWPOSE_TARGET_Z
KICK_HEAD_OFFSET = (-0.40, -0.20)   # = HEADFWD_WALK_OFFSET neck/head_pitch


def _low_kick(cfg, kick_foot):
    import dataclasses
    from mjlab.managers import EventTermCfg
    from mjlab.managers.reward_manager import RewardTermCfg
    from mjlab.managers.scene_entity_config import SceneEntityCfg
    from . import mdp as _m

    cfg = _robust_kick(cfg)
    # low stance; head pushed forward like the HeadFwd walk (user 12-16: "head forward when
    # kicking too"): neck -0.40 / head_pitch -0.20 from HOME (head ~2.7 cm forward, CoM +1.3 cm).
    cfg.rewards["height_stand"].params["target_height"] = KICK_LOW_STAND_Z
    cfg.rewards["pose_stand_neck"].params["target_overrides"] = {
        5: 0.3491 + KICK_HEAD_OFFSET[0], 6: 0.3491 + KICK_HEAD_OFFSET[1]}
    # softer kick
    cfg.rewards["ball_forward_velocity"].params["max_speed"] = KICK_LOW_TARGET_SPEED
    cfg.rewards["ball_speed_overshoot"].params["target_speed"] = KICK_LOW_TARGET_SPEED
    # balance + landing (costs, never pay for lifting a foot)
    cfg.rewards["kick_com_off_support"] = RewardTermCfg(
        func=_m.kick_com_off_support_cost, weight=-2.0, params={"kick_foot": kick_foot})
    cfg.rewards["feet_impact"] = RewardTermCfg(func=_m.feet_impact_force_cost, weight=-0.5)
    # motor strength + battery like the steady walk
    cfg.events["randomize_motor_gains"] = EventTermCfg(
        func=_m.randomize_motor_strength, mode="reset",
        params={"asset_cfg": SceneEntityCfg("robot"), "kp_range": STEADY_KP_RANGE})
    robot = cfg.scene.entities["robot"]
    robot.articulation.actuators = tuple(
        dataclasses.replace(a, vin_range=STEADY_VIN_RANGE, vin_min=5.6) for a in robot.articulation.actuators)
    return _card_limits(cfg)


for _base, _foot in (("Mjlab-BallKick-Flat-MicroDuck", "right"), ("Mjlab-BallKickLeft-Flat-Backlash-MicroDuck", "left")):
    register_mjlab_task(
        task_id=f"{_base}-HD1910-LowPose",
        env_cfg=_low_kick(load_env_cfg(f"{_base}-HD1910"), _foot),
        play_env_cfg=_low_kick(load_env_cfg(f"{_base}-HD1910", play=True), _foot),
        rl_cfg=load_rl_cfg(_base),
        runner_cls=MicroduckOnPolicyRunner,
    )


# 2026-12-16 (user): head pushed forward while walking forward, upright (HOME) when standing.
# Measured (allcollisions, +100 g head): walk offset moves the head ~2.7 cm forward, robot CoM
# +1.3 cm forward, face ~11 deg down. Trunk stays low (0.110). Card limits + steady stand kept.
HEADFWD_STAND_OFFSET = (0.0, 0.0, 0.0, 0.0)
HEADFWD_WALK_OFFSET = (-0.40, -0.20, 0.0, 0.0)


def _head_fwd(cfg):
    for k in ("head_pose_tracking", "head_pose_bias"):
        cfg.rewards[k].params.update(cmd_offset=HEADFWD_STAND_OFFSET, cmd_offset_walk=HEADFWD_WALK_OFFSET, walk_vx_full=0.15)
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd",
    env_cfg=_head_fwd(_card_limits(_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp")), pin_weight=-2.0)),
    play_env_cfg=_head_fwd(_card_limits(_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True)), pin_weight=-2.0)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


def _head_fwd_tight(cfg):
    """HeadFwd v2 (2026-12-16 eval): standing neck sat at -0.63 rad (target 0) because the
    wide std=0.5 Gaussian made that error cheap. Add a narrow 0.12 rad component and weight 3."""
    cfg = _head_fwd(cfg)
    hp = cfg.rewards["head_pose_tracking"]
    hp.params.update(fine_std=0.12, fine_weight=0.5)
    hp.weight = 3.0
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd2",
    env_cfg=_head_fwd_tight(_card_limits(_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp")), pin_weight=-2.0)),
    play_env_cfg=_head_fwd_tight(_card_limits(_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True)), pin_weight=-2.0)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# HeadFwd3 (2026-12-16 night, user OK): at z 0.110 both ankles sat on the card limit and the head
# was used as a counterweight (standing neck -1.33). Stand 5 mm higher so the ankles have room.
HEADFWD3_STAND_Z = 0.115


def _stand_z(cfg, z):
    cfg.rewards["trunk_height_low"].params["target"] = z
    hp = cfg.rewards.get("height_progress")
    if hp is not None and "ceiling" in hp.params:
        hp.params["ceiling"] = z
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd3",
    env_cfg=_stand_z(_head_fwd_tight(_card_limits(_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp")), pin_weight=-2.0)), HEADFWD3_STAND_Z),
    play_env_cfg=_stand_z(_head_fwd_tight(_card_limits(_low_pose(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True)), pin_weight=-2.0)), HEADFWD3_STAND_Z),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# HeadFwd4 (2026-12-16 night, real duck: legs splayed standing, walk not straight, trembles,
# can't get up from the back). Stop pinning leg targets on the card limits while upright,
# and add narrow yaw-rate / linear-velocity tracking so the walk goes straight.
def _straight_unsplayed(cfg):
    from mjlab.managers.reward_manager import RewardTermCfg
    from mjlab.tasks.velocity import mdp as _vm
    from . import mdp as _m
    # anti-splay: user 22:10 said spread legs were fine, then 22:20 "spread legs -> it tips
    # over backwards when crouched", so it is back.
    cfg.rewards["upright_limit_target"] = RewardTermCfg(
        func=_m.upright_limit_target_cost, weight=-3.0,
        params={"limits": {n: CARD_JOINT_LIMITS[n] for n in CARD_LEG_JOINTS}, "margin": 0.08},
    )
    cfg.rewards["fallen_still"] = RewardTermCfg(
        func=_m.fallen_still_cost, weight=-1.0,
        params={"limits": {n: CARD_JOINT_LIMITS[n] for n in CARD_LEG_JOINTS}},
    )
    cfg.rewards["track_yaw_rate_fine"] = RewardTermCfg(
        func=_m.track_yaw_rate_fine, weight=1.5, params={"std": 0.15, "command_name": "twist"},
    )
    cfg.rewards["track_lin_vel_fine"] = RewardTermCfg(
        func=_vm.track_linear_velocity, weight=1.0, params={"std": 0.12, "command_name": "twist"},
    )
    return cfg


def _hf4(cfg):
    return _straight_unsplayed(_stand_z(_head_fwd_tight(_card_limits(_low_pose(cfg), pin_weight=-2.0)), HEADFWD3_STAND_Z))


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd4",
    env_cfg=_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp")),
    play_env_cfg=_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True)),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-17 (user, real duck): both kicks still fall right after the kick -> "kick with the
# head bowed". Measured (allcollisions, +100 g head, HOME legs): neck -0.50 / head_pitch 0.0
# from HOME puts the head ~3 cm lower and ~1 cm further forward than the 12-16 kick offset,
# face ~29 deg down, robot CoM +1.0 cm further forward (+2.4 cm vs HOME).
KICK_HEADDOWN_OFFSET = (-0.50, 0.0)


def _low_kick_head_down(cfg, kick_foot):
    cfg = _low_kick(cfg, kick_foot)
    cfg.rewards["pose_stand_neck"].params["target_overrides"] = {
        5: 0.3491 + KICK_HEADDOWN_OFFSET[0], 6: 0.3491 + KICK_HEADDOWN_OFFSET[1]}
    return cfg


for _base, _foot in (("Mjlab-BallKick-Flat-MicroDuck", "right"), ("Mjlab-BallKickLeft-Flat-Backlash-MicroDuck", "left")):
    register_mjlab_task(
        task_id=f"{_base}-HD1910-LowPose-HeadDown",
        env_cfg=_low_kick_head_down(load_env_cfg(f"{_base}-HD1910"), _foot),
        play_env_cfg=_low_kick_head_down(load_env_cfg(f"{_base}-HD1910", play=True), _foot),
        rl_cfg=load_rl_cfg(_base),
        runner_cls=MicroduckOnPolicyRunner,
    )


# 2026-12-17 (user, real duck): on the back it flails but cannot get up; "teach a side roll
# while lying on the back". Real diag: head_yaw only ~0.6 rad while lying (sim 1.1), never rolls.
# Walk v5 = v4 + roll that doesn't need the head: any-direction spin budget, head_yaw capped at
# 0.6 rad while fallen, head-turn rewards removed. Everything else as v4.
def _leg_roll(cfg):
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    cfg.rewards.pop("getup_roll_toward_head", None)
    cfg.rewards.pop("getup_head_turn", None)
    cfg.rewards["getup_side_roll_any"] = RewardTermCfg(func=_m.getup_side_roll_any, weight=3.0)
    cfg.rewards["fallen_head_yaw_cap"] = RewardTermCfg(func=_m.fallen_head_yaw_cap, weight=-5.0)
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd5",
    env_cfg=_leg_roll(_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp"))),
    play_env_cfg=_leg_roll(_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True))),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-18 (user): kicks still risky on the real duck -> "kick just a little".
# Head-down kick + ball target 0.5 -> 0.2 m/s, kicking foot lift > 1.5 cm or speed > 0.45 m/s costs
# (12-17 head-down kick measured: lift 3.6 cm, peak foot speed 0.92 m/s).
KICK_SOFT_TARGET_SPEED = 0.2


def _soft_kick(cfg, kick_foot):
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    cfg = _low_kick_head_down(cfg, kick_foot)
    cfg.rewards["ball_forward_velocity"].params["max_speed"] = KICK_SOFT_TARGET_SPEED
    cfg.rewards["ball_forward_velocity"].weight = 15.0   # ~3/step at target
    cfg.rewards["ball_speed_overshoot"].params["target_speed"] = KICK_SOFT_TARGET_SPEED
    cfg.rewards["ball_speed_overshoot"].weight = -8.0
    cfg.rewards["kick_foot_swing"] = RewardTermCfg(
        func=_m.kick_foot_swing_cost, weight=-1.0, params={"kick_foot": kick_foot})
    return cfg


for _base, _foot in (("Mjlab-BallKick-Flat-MicroDuck", "right"), ("Mjlab-BallKickLeft-Flat-Backlash-MicroDuck", "left")):
    register_mjlab_task(
        task_id=f"{_base}-HD1910-LowPose-Soft",
        env_cfg=_soft_kick(load_env_cfg(f"{_base}-HD1910"), _foot),
        play_env_cfg=_soft_kick(load_env_cfg(f"{_base}-HD1910", play=True), _foot),
        rl_cfg=load_rl_cfg(_base),
        runner_cls=MicroduckOnPolicyRunner,
    )


# 2026-12-18 (user, real duck v5): walks forward but not sideways/backward, heading drifts,
# wobbles after getting up, wants better balance. Sim (dir_walk_probe, v5): vx 0.2 -> 0.05 m/s,
# vx -0.15 / vy +-0.15 -> 0.00 (steps in place). track_linear_velocity std sqrt(0.1)=0.32 m/s made
# stepping in place nearly free (exp(-0.15^2/0.1)=0.8) while action_rate (-1.7) dominates.
def _walk_v6(cfg):
    import math as _math
    from mjlab.managers.reward_manager import RewardTermCfg
    from . import mdp as _m

    cfg.rewards["track_linear_velocity"].weight = 4.0
    cfg.rewards["track_linear_velocity"].params["std"] = 0.15
    cfg.rewards["track_lin_vel_fine"].weight = 2.0
    cfg.rewards["track_angular_velocity"].weight = 3.0
    cfg.rewards["track_angular_velocity"].params["std"] = _math.sqrt(0.15)
    cfg.rewards["track_yaw_rate_fine"].weight = 2.5
    cfg.rewards["body_ang_vel"].weight = -0.1          # less sway (was -0.05)
    cfg.rewards["post_getup_wobble"] = RewardTermCfg(func=_m.post_getup_wobble_cost, weight=-0.2)
    st = cfg.curriculum["standing_envs"].params["standing_stages"]
    st[:] = [{"step": 0, "rel_standing_envs": 0.25}]   # was 0.4: more walking practice
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd6",
    env_cfg=_walk_v6(_leg_roll(_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp")))),
    play_env_cfg=_walk_v6(_leg_roll(_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True)))),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-18 (user): the side roll does not work on the real duck; on the back, "kick the legs
# and fold forward to sit up, then stand". 12-13 the real duck could not sit straight up by
# strength alone -> back-start episodes get weaker servos (kp x0.55-0.85) so the sim rise
# must use leg-swing momentum. Side roll reward + rise block removed, side roll costs.
SITUP_BACK_KP_RANGE = (0.55, 0.85)


def _situp(cfg):
    from mjlab.managers import EventTermCfg
    from mjlab.managers.reward_manager import RewardTermCfg
    from mjlab.managers.scene_entity_config import SceneEntityCfg
    from . import mdp as _m

    for k in ("getup_back_rise_block", "getup_side_roll_any"):
        cfg.rewards.pop(k, None)
    cfg.rewards["back_side_roll"] = RewardTermCfg(func=_m.back_side_roll_cost, weight=-1.0)
    cfg.events["back_start_weak_motors"] = EventTermCfg(
        func=_m.back_start_weak_motors, mode="reset",
        params={"asset_cfg": SceneEntityCfg("robot"), "kp_range": SITUP_BACK_KP_RANGE})
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd7",
    env_cfg=_situp(_walk_v6(_leg_roll(_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp"))))),
    play_env_cfg=_situp(_walk_v6(_leg_roll(_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True))))),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-18 evening (user, real duck with walk v6 over Wi-Fi): gets up better, but "if it keeps
# lying it should keep trying"; wobbles backwards after standing up -> bow the head slightly when
# standing. Real recording: stuck on the back at ~130 deg (head low, legs up) -> start half of the
# back-lying resets there. fallen_still -1 -> -2 (keep moving while down).
WALK8_STAND_OFFSET = (-0.15, -0.05, 0.0, 0.0)   # neck / head_pitch from HOME while standing


def _walk_v8(cfg):
    from mjlab.managers import EventTermCfg
    from . import mdp as _m

    for k in ("head_pose_tracking", "head_pose_bias"):
        cfg.rewards[k].params.update(cmd_offset=WALK8_STAND_OFFSET)
    cfg.rewards["fallen_still"].weight = -2.0
    cfg.events["real_lying_pose_init"] = EventTermCfg(
        func=_m.real_lying_pose_init, mode="reset", params={"prob": 0.5})
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd8",
    env_cfg=_walk_v8(_walk_v6(_leg_roll(_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp"))))),
    play_env_cfg=_walk_v8(_walk_v6(_leg_roll(_hf4(load_env_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=True))))),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-18 night (user): stand / walk (and get up) on 5–10° slopes. 40% of envs spawn on a
# whole-tile constant slope (3°→12° by terrain row, random uphill direction); the old gentle
# pyramid slope stays. Trunk height is now measured above the ground UNDER the trunk
# (trunk_ground ray) so walking downhill no longer reads as sinking (height_progress etc.).
WALK9_TILT_DEG = (3.0, 12.0)


def _slope_v9(cfg, tilt_frac=0.40, tilt_deg=WALK9_TILT_DEG):
    import copy
    from mjlab.managers import EventTermCfg
    from mjlab.sensor import ObjRef, RingPatternCfg, TerrainHeightSensorCfg
    from . import mdp as _m
    from .slope_terrain import TiltedPlaneTerrainCfg

    tg = copy.deepcopy(cfg.scene.terrain.terrain_generator)
    for k in ("flat", "pyramid_stairs", "random_grid", "pyramid_slope"):
        tg.sub_terrains[k].proportion = (1.0 - tilt_frac) / 4
    tg.sub_terrains["tilted"] = TiltedPlaneTerrainCfg(
        proportion=tilt_frac, deg_min=tilt_deg[0], deg_max=tilt_deg[1])
    cfg.scene.terrain.terrain_generator = tg
    cfg.scene.sensors = tuple(cfg.scene.sensors) + (TerrainHeightSensorCfg(
        name=_m.TRUNK_GROUND_SENSOR,
        frame=(ObjRef(type="body", name="trunk_base", entity="robot"),),
        pattern=RingPatternCfg.single_ring(radius=0.01, num_samples=1),
        ray_alignment="world", max_distance=1.0, exclude_parent_body=True,
        include_geom_groups=(0,), reduction="max", debug_vis=False),)
    cfg.events["tilted_ground_spawn_lift"] = EventTermCfg(func=_m.tilted_ground_spawn_lift, mode="reset")
    return cfg


def _v9(play=False):
    return _slope_v9(_walk_v8(_walk_v6(_leg_roll(_hf4(load_env_cfg(
        "Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=play))))))


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd9",
    env_cfg=_v9(),
    play_env_cfg=_v9(play=True),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)


# 2026-12-19 morning: v9 (40% of envs on 3–12° from the start) collapsed ~500 iters in — it stopped
# walking even on flat ground (vx 0.00 for cmd 0.2) and back get-up fell 100% -> 2%. Too hard at once:
# falling on slopes made standing still the best deal. v10 = two gentler stages, each checked:
#   A: 20% of envs on 2–6°   B: 25% on 3–10° (resumed from A)
def _v10(stage, play=False):
    frac, deg = {"A": (0.20, (2.0, 6.0)), "B": (0.25, (3.0, 10.0))}[stage]
    return _slope_v9(_walk_v8(_walk_v6(_leg_roll(_hf4(load_env_cfg(
        "Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=play))))), frac, deg)


for _st in ("A", "B"):
    register_mjlab_task(
        task_id=f"Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd10{_st}",
        env_cfg=_v10(_st),
        play_env_cfg=_v10(_st, play=True),
        rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
        runner_cls=MicroduckOnPolicyRunner,
    )


# 2026-12-20 (user, real duck on v10B): stands and takes hits well, but walking forward it falls over
# and ends up on its side. Sim, walking 0.2 m/s with one sideways push (finetune/eval/walk_push_probe.py):
#   fall % at 0.5 / 0.7 m/s push   v6 2 / 11   v8 5 / 40   v10A 3 / 34   v10B-33488 41 / 75
# v11 = resume v10B, harder and more frequent sideways pushes while training (y 0.5 -> 0.8 m/s,
# every 2–5 s instead of 3–6 s), slopes kept but lighter (15% of envs on 2–8 deg).
WALK11_PUSH = {"x": (-0.5, 0.5), "y": (-0.8, 0.8)}
WALK11_PUSH_INTERVAL_S = (2.0, 5.0)


def _v11(play=False):
    cfg = _slope_v9(_walk_v8(_walk_v6(_leg_roll(_hf4(load_env_cfg(
        "Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp", play=play))))), 0.15, (2.0, 8.0))
    pr = cfg.events.get("push_robot")
    if pr is not None:
        pr.interval_range_s = WALK11_PUSH_INTERVAL_S
        pr.params["velocity_range"] = dict(WALK11_PUSH)
    return cfg


register_mjlab_task(
    task_id="Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd11",
    env_cfg=_v11(),
    play_env_cfg=_v11(play=True),
    rl_cfg=load_rl_cfg("Mjlab-VelStand-Rough-Backlash-MicroDuck"),
    runner_cls=MicroduckOnPolicyRunner,
)
