#!/usr/bin/env bash
# 2026-12-16: run the rest in parallel instead of one after another (user asked).
# kick_right is already training (PID given as $1); start kick_left + HeadFwd walk now.
cd "$(dirname "$0")/.."
RIGHT_PID=$1
# kick_left (same args as lowpose_kick/queue.sh)
( echo "$(date '+%F %T') START lowpose_kick_left (parallel)" >> finetune/status.txt
  uv run --frozen train Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-LowPose --env.scene.num-envs 4096 \
    --agent.max-iterations 1500 --agent.logger tensorboard --agent.resume True \
    --agent.load-run 2026-12-14_15-32-20_kick_robust_hd1910 --agent.load-checkpoint model_13497.pt \
    --agent.run-name lowpose_kick > finetune/lowpose_kick/logs/kick_left.log 2>&1
  echo "$(date '+%F %T') END lowpose_kick_left exit=$?" >> finetune/status.txt ) &
LEFT=$!
sleep 90
# HeadFwd walk train + eval (queue_headfwd.sh without its wait)
( grep -v "until grep -q DONE" finetune/lowpose/queue_headfwd.sh > finetune/lowpose/queue_headfwd_nowait.sh
  bash finetune/lowpose/queue_headfwd_nowait.sh ) &
HEAD=$!
while kill -0 $RIGHT_PID 2>/dev/null; do sleep 30; done
echo "$(date '+%F %T') END lowpose_kick_right (parallel watcher)" >> finetune/status.txt
wait $LEFT
# kick survive eval (chain.sh without its wait/train)
grep -v -e "until grep -q DONE" -e "^finetune/lowpose_kick/queue.sh" finetune/lowpose_kick/chain.sh > finetune/lowpose_kick/eval_only.sh
bash finetune/lowpose_kick/eval_only.sh
wait $HEAD
echo "$(date '+%F %T') ALL DONE (parallel_1216)" >> finetune/status.txt
