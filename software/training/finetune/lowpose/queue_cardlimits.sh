#!/usr/bin/env bash
# Card joint limits (target clamp like robotd) + leg limit-pinning cost while fallen (2026-12-16),
# continued from lowpose_steady model_15998.
cd "$(dirname "$0")/../.."
echo "$(date '+%F %T') START lowpose_cardlimits" >> finetune/status.txt
uv run --frozen train Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-CardLimits --env.scene.num-envs ${ENVS:-2560} \
  --agent.max-iterations ${ITERS:-1000} --agent.logger tensorboard \
  --agent.resume True --agent.load-run 2026-12-16_13-00-11_lowpose_steady --agent.load-checkpoint model_15998.pt \
  --agent.run-name lowpose_cardlimits > finetune/lowpose/logs/walk_cardlimits.log 2>&1
echo "$(date '+%F %T') END lowpose_cardlimits exit=$?" >> finetune/status.txt
