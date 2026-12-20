#!/usr/bin/env bash
# Low-pose kicks (2026-12-16): softer (0.5 m/s), CoM over support foot, soft landing,
# card joint limits, motor strength DR. Resume from the 12-14 -Robust kicks.
cd "$(dirname "$0")/../.."
run() {  # name task exp load_run ckpt
  echo "$(date '+%F %T') START lowpose_$1" >> finetune/status.txt
  uv run --frozen train $2 --env.scene.num-envs ${ENVS:-4096} --agent.max-iterations ${ITERS:-1500} \
    --agent.logger tensorboard --agent.resume True --agent.load-run $4 --agent.load-checkpoint $5 \
    --agent.run-name lowpose_kick > finetune/lowpose_kick/logs/$1.log 2>&1
  echo "$(date '+%F %T') END lowpose_$1 exit=$?" >> finetune/status.txt
}
run kick_right Mjlab-BallKick-Flat-MicroDuck-HD1910-LowPose ball_kick_right 2026-12-14_14-35-40_kick_robust_hd1910 model_13497.pt
run kick_left Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-LowPose ball_kick_left 2026-12-14_15-32-20_kick_robust_hd1910 model_13497.pt
