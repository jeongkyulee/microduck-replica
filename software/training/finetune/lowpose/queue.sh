#!/usr/bin/env bash
# Low posture + lowered head walk + steady standing / motor-strength DR (2026-12-16), from the head120 walk.
cd "$(dirname "$0")/../.."
echo "$(date '+%F %T') START lowpose_walk" >> finetune/status.txt
uv run --frozen train Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose --env.scene.num-envs ${ENVS:-2560} \
  --agent.max-iterations 2000 --agent.logger tensorboard \
  --agent.resume True --agent.load-run 2026-12-14_16-19-10_head120 --agent.load-checkpoint model_13999.pt \
  --agent.run-name lowpose_steady > finetune/lowpose/logs/walk.log 2>&1
echo "$(date '+%F %T') END lowpose_walk exit=$?" >> finetune/status.txt
