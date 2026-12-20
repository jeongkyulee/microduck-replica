#!/usr/bin/env bash
# Walk v8 (2026-12-18 evening): v6 + half of back-lying resets in the real stuck pose (~130 deg,
# recorded joints), keep moving while down (fallen_still -2), head slightly bowed when standing.
# Waits until the GPU has >= 22 GB free (another user's job is on it), smoke test, resume v6, 2500 iters.
cd "$(dirname "$0")/../.."
free() { nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1; }
# 12-18 20:15 user "고고 학습": run now next to the other job, small (ENVS 1024), retry on OOM.
T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd8
R=2026-12-18_12-12-13_walk_v6; CK=model_25491.pt
uv run --frozen train $T --env.scene.num-envs 64 --agent.max-iterations 2 --agent.logger tensorboard --agent.resume True \
  --agent.load-run $R --agent.load-checkpoint $CK --agent.run-name smoke_v8 > finetune/walk_v8/logs/smoke.log 2>&1 \
  || { echo "$(date '+%F %T') SMOKE FAILED walk_v8" >> finetune/status.txt; exit 1; }
rm -rf logs/rsl_rl/velstand/*_smoke_v8
for try in 1 2 3 4 5; do
  echo "$(date '+%F %T') START walk_v8 try $try (envs ${ENVS:-1024})" >> finetune/status.txt
  rm -rf logs/rsl_rl/velstand/*_walk_v8
  uv run --frozen train $T --env.scene.num-envs ${ENVS:-1024} --agent.max-iterations ${ITERS:-5000} --agent.logger tensorboard \
    --agent.resume True --agent.load-run $R --agent.load-checkpoint $CK --agent.run-name walk_v8 > finetune/walk_v8/logs/train.log 2>&1
  rc=$?; echo "$(date '+%F %T') END walk_v8 exit=$rc" >> finetune/status.txt
  grep -q "out of memory" finetune/walk_v8/logs/train.log || break
  echo "$(date '+%F %T') OOM walk_v8, retry in 3 min" >> finetune/status.txt; sleep 180
done
D=$(ls -td logs/rsl_rl/velstand/*_walk_v8 2>/dev/null | head -1)
C=$(ls $D/model_*.pt 2>/dev/null | sort -V | tail -1)
[ -n "$C" ] || { echo "$(date '+%F %T') FAILED walk_v8 (no checkpoint)" >> finetune/status.txt; exit 1; }
echo "== $C" >> finetune/walk_v8/eval.txt
for m in "REALPOSE=1" "FACE_DOWN=0"; do
  echo "-- $m" >> finetune/walk_v8/eval.txt
  env NENV=256 $m .venv/bin/python finetune/eval/getup_style.py $C 10 $T 2>&1 | grep -A5 "^RES" >> finetune/walk_v8/eval.txt
done
.venv/bin/python finetune/eval/dir_walk_probe.py $T $C "0.2,0,0;-0.15,0,0;0,0.15,0;0,-0.15,0;0,0,0" 8 2>&1 | grep "^RES" >> finetune/walk_v8/eval.txt
echo "$(date '+%F %T') ALL DONE (walk_v8)" >> finetune/status.txt
