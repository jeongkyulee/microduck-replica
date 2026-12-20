#!/usr/bin/env bash
# Walk v9 (2026-12-18 night, user: "5-10도 경사"): v8 + 40% of envs on a whole-tile constant slope
# (3°→12° by terrain row, random uphill direction), trunk height measured above the local ground,
# spawns lifted onto the slope. Waits for the v8 queue to finish, then resumes from v8's last checkpoint.
cd "$(dirname "$0")/../.."
S=finetune/status.txt; O=finetune/walk_v9
until [ "$(grep -c 'ALL DONE (walk_v8)' $S)" -ge 2 ] || grep -q "FAILED walk_v8" <(tail -n 20 $S); do sleep 60; done
T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd9
D8=$(ls -td logs/rsl_rl/velstand/*_walk_v8 2>/dev/null | head -1); R=$(basename $D8)
CK=$(basename $(ls $D8/model_*.pt | sort -V | tail -1))
[ -n "$CK" ] || { echo "$(date '+%F %T') FAILED walk_v9 (no v8 checkpoint)" >> $S; exit 1; }
slope() { for d in 0 5 8 10; do NENV=128 timeout 1200 .venv/bin/python finetune/eval/slope_probe.py $T $1 "$d" 8 0.2 2>&1 | grep "^RES"; done; }
echo "== v8 $R/$CK on slopes (before v9)" >> $O/eval.txt; slope $D8/$CK >> $O/eval.txt
uv run --frozen train $T --env.scene.num-envs 64 --agent.max-iterations 2 --agent.logger tensorboard --agent.resume True \
  --agent.load-run $R --agent.load-checkpoint $CK --agent.run-name smoke_v9 > $O/logs/smoke.log 2>&1 \
  || { echo "$(date '+%F %T') SMOKE FAILED walk_v9" >> $S; exit 1; }
rm -rf logs/rsl_rl/velstand/*_smoke_v9
for try in 1 2 3 4 5; do
  echo "$(date '+%F %T') START walk_v9 try $try (envs ${ENVS:-1024}, from $R/$CK)" >> $S
  rm -rf logs/rsl_rl/velstand/*_walk_v9
  uv run --frozen train $T --env.scene.num-envs ${ENVS:-1024} --agent.max-iterations ${ITERS:-3000} --agent.logger tensorboard \
    --agent.resume True --agent.load-run $R --agent.load-checkpoint $CK --agent.run-name walk_v9 > $O/logs/train.log 2>&1
  rc=$?; echo "$(date '+%F %T') END walk_v9 exit=$rc" >> $S
  grep -q "out of memory" $O/logs/train.log || break
  echo "$(date '+%F %T') OOM walk_v9, retry in 3 min" >> $S; sleep 180
done
D=$(ls -td logs/rsl_rl/velstand/*_walk_v9 2>/dev/null | head -1)
C=$(ls $D/model_*.pt 2>/dev/null | sort -V | tail -1)
[ -n "$C" ] || { echo "$(date '+%F %T') FAILED walk_v9 (no checkpoint)" >> $S; exit 1; }
echo "== v9 $C" >> $O/eval.txt
slope $C >> $O/eval.txt
for m in "REALPOSE=1" "FACE_DOWN=0"; do
  echo "-- getup $m" >> $O/eval.txt
  env NENV=256 $m .venv/bin/python finetune/eval/getup_style.py $C 10 $T 2>&1 | grep -A5 "^RES" >> $O/eval.txt
done
echo "-- flat walk" >> $O/eval.txt
.venv/bin/python finetune/eval/dir_walk_probe.py $T $C "0.2,0,0;-0.15,0,0;0,0.15,0;0,-0.15,0;0,0,0" 8 2>&1 | grep "^RES" >> $O/eval.txt
echo "$(date '+%F %T') ALL DONE (walk_v9)" >> $S
