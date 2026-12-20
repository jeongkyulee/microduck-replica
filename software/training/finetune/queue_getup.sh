#!/usr/bin/env bash
# Wait for the low-CoM walk run, then train the side-roll get-up skill.
cd "$(dirname "$0")/.."
while pgrep -f "train Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-Low " >/dev/null; do sleep 30; done
echo "$(date '+%F %T') END walk_low" >> finetune/status.txt
echo "$(date '+%F %T') START getup_side" >> finetune/status.txt
uv run --frozen train Mjlab-GetUpSide-Rough-Backlash-MicroDuck-HD1910 --env.scene.num-envs 2560 \
  --agent.max-iterations 1500 --agent.logger tensorboard --agent.resume True \
  --agent.load-run 2026-12-13_15-31-56_robust_hd1910 --agent.load-checkpoint model_12097.pt \
  --agent.run-name getup_side_hd1910 > finetune/getup_side.log 2>&1
echo "$(date '+%F %T') END getup_side exit=$?" >> finetune/status.txt
