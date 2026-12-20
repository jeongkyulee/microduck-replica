#!/usr/bin/env bash
# Wait for the card-limits walk eval, train both low-pose kicks, then evaluate falls.
cd "$(dirname "$0")/../.."
until grep -q DONE finetune/lowpose/eval/eval_cardlimits.txt 2>/dev/null; do sleep 60; done
finetune/lowpose_kick/queue.sh
OUT=finetune/lowpose_kick/eval/survive.txt
for spec in "kick_right ball_kick_right Mjlab-BallKick-Flat-MicroDuck-HD1910-LowPose 2026-12-14_14-35-40_kick_robust_hd1910/model_13497.pt" \
            "kick_left ball_kick_left Mjlab-BallKickLeft-Flat-Backlash-MicroDuck-HD1910-LowPose 2026-12-14_15-32-20_kick_robust_hd1910/model_13497.pt"; do
  set -- $spec
  R=$(ls -d logs/rsl_rl/$2/*_lowpose_kick | tail -1); NEW=$R/$(ls $R | grep model_ | sort -t_ -k2 -n | tail -1)
  echo "$1 new $NEW" >> $OUT; uv run --frozen python finetune/eval/survive.py $3 $NEW 1500 2>&1 | grep "^RES" >> $OUT
  echo "$1 old logs/rsl_rl/$2/$4" >> $OUT; uv run --frozen python finetune/eval/survive.py $3 logs/rsl_rl/$2/$4 1500 2>&1 | grep "^RES" >> $OUT
done
echo DONE >> $OUT
