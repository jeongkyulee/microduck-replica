#!/usr/bin/env bash
# Walk v11 (2026-12-20): resume v10B (real duck: stands well, falls walking forward). Harder sideways
# pushes while training. Every 500-iter checkpoint is scored; among those that still walk (vx >= 0.12),
# get up (>= 80%) and survive a 0.5 m/s side push while walking (fall <= 10%), keep the one with the
# fewest falls at a 0.7 m/s side push. Else stop.
cd "$(dirname "$0")/../.."
S=finetune/status.txt; O=finetune/walk_v11; T=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd11
R=2026-12-19_08-34-38_walk_v10B; CK=model_33488.pt
wp() { NENV=256 timeout 900 .venv/bin/python finetune/eval/walk_push_probe.py $T $1 0.2 "0.5,0.7" 2>&1 | grep "push 0" | sed -nE "s/.*push $2 m\/s +fall +([0-9]+)%.*/\1/p"; }
uv run --frozen train $T --env.scene.num-envs 64 --agent.max-iterations 2 --agent.logger tensorboard --agent.resume True \
  --agent.load-run $R --agent.load-checkpoint $CK --agent.run-name smoke_v11 > $O/logs/smoke.log 2>&1 \
  || { echo "$(date '+%F %T') SMOKE FAILED walk_v11" >> $S; exit 1; }
rm -rf logs/rsl_rl/velstand/*_smoke_v11
for try in 1 2 3 4 5; do
  echo "$(date '+%F %T') START walk_v11 try $try (from $R/$CK)" >> $S
  rm -rf logs/rsl_rl/velstand/*_walk_v11
  uv run --frozen train $T --env.scene.num-envs ${ENVS:-1024} --agent.max-iterations ${ITERS:-2000} --agent.logger tensorboard \
    --agent.resume True --agent.load-run $R --agent.load-checkpoint $CK --agent.run-name walk_v11 > $O/logs/train.log 2>&1
  rc=$?; echo "$(date '+%F %T') END walk_v11 exit=$rc" >> $S
  grep -q "out of memory" $O/logs/train.log || break
  echo "$(date '+%F %T') OOM walk_v11, retry in 3 min" >> $S; sleep 180
done
D=$(ls -td logs/rsl_rl/velstand/*_walk_v11 2>/dev/null | head -1)
echo "== walk_v11 ($D) checkpoint check  [baseline v10B-33488: side push 0.5/0.7 -> 41/75% fall]" >> $O/eval.txt
best=""; bestf=999; last=$(ls $D/model_*.pt | sort -V | tail -1)
for c in $(ls $D/model_*.pt | sort -V); do
  n=$(basename $c .pt | cut -d_ -f2); [ $((n % 500)) -eq 0 ] || [ "$c" = "$last" ] || continue
  vx=$(timeout 900 .venv/bin/python finetune/eval/dir_walk_probe.py $T $c "0.2,0,0" 6 2>&1 | grep "^RES" | sed -E 's/.*got vx ([-+0-9.]+).*/\1/')
  up=$(NENV=128 REALPOSE=1 timeout 900 .venv/bin/python finetune/eval/getup_style.py $c 10 $T 2>&1 | grep -A1 "^RES" | sed -nE 's/.*up ([0-9]+)%.*/\1/p')
  f5=$(wp $c 0.5); f7=$(wp $c 0.7)
  echo "  $(basename $c) flat vx $vx  getup(real pose) $up%  side-push fall 0.5/0.7: $f5/$f7%" >> $O/eval.txt
  awk -v v="${vx:-0}" -v u="${up:-0}" -v a="${f5:-999}" -v b="${f7:-999}" -v m="$bestf" \
    'BEGIN{exit !(v>=0.12 && u>=80 && a<=10 && b<m)}' && { best=$c; bestf=$f7; }
done
[ -n "$best" ] || { echo "$(date '+%F %T') FAILED walk_v11 (no checkpoint passed)" >> $S; exit 1; }
echo "  kept $best" >> $O/eval.txt
echo "-- standing push (v10B baseline below)" >> $O/eval.txt
for c in $best logs/rsl_rl/velstand/$R/$CK; do timeout 900 .venv/bin/python finetune/eval/push_probe.py $T $c 2>&1 | grep -A4 "^RES" >> $O/eval.txt; done
echo "-- slopes" >> $O/eval.txt
for d in 0 5 8; do NENV=128 timeout 1200 .venv/bin/python finetune/eval/slope_probe.py $T $best "$d" 8 0.2 2>&1 | grep "^RES" >> $O/eval.txt; done
echo "-- flat walk all directions" >> $O/eval.txt
.venv/bin/python finetune/eval/dir_walk_probe.py $T $best "0.2,0,0;-0.15,0,0;0,0.15,0;0,-0.15,0;0,0,0" 8 2>&1 | grep "^RES" >> $O/eval.txt
echo "$(date '+%F %T') ALL DONE (walk_v11) kept $best" >> $S
