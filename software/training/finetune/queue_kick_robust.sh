#!/usr/bin/env bash
# Robust kick retrain (2026-12-14), right then left, from the 12-12 HD1910 fine-tunes.
cd "$(dirname "$0")/.."
run() {  # name task exp run
  echo "$(date '+%F %T') START $1" >> finetune/status.txt
  uv run --frozen train "$2-HD1910-Robust" --env.scene.num-envs 4096 \
     --agent.max-iterations 2000 --agent.logger tensorboard \
     --agent.resume True --agent.load-run "$3" --agent.load-checkpoint model_11498.pt \
     --agent.run-name kick_robust_hd1910 > "finetune/$1.log" 2>&1
  echo "$(date '+%F %T') END $1 exit=$?" >> finetune/status.txt
}
run kick_right_robust Mjlab-BallKick-Flat-MicroDuck              2026-12-12_22-48-39_finetune_hd1910
run kick_left_robust  Mjlab-BallKickLeft-Flat-Backlash-MicroDuck 2026-12-12_23-14-42_finetune_hd1910
