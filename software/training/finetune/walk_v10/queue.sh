#!/usr/bin/env bash
# Walk v10 (2026-12-19): v9 collapsed (stopped walking). Two gentler slope stages from v8, each checked:
# every 500-iter checkpoint is scored (flat forward walk vx for cmd 0.2, back get-up from the real stuck
# pose); the LAST one that still walks (vx >= 0.12) and gets up (>= 80%) is kept, else stop.
cd "$(dirname "$0")/../.."
S=finetune/status.txt; O=finetune/walk_v10; B=Mjlab-VelStand-Rough-Backlash-MicroDuck-HD1910-GetUp-LowPose-HeadFwd10
R=2026-12-18_20-44-06_walk_v8; CK=model_30490.pt
slope() { for d in 0 5 8 10; do NENV=128 timeout 1200 .venv/bin/python finetune/eval/slope_probe.py $1 $2 "$d" 8 0.2 2>&1 | grep "^RES"; done; }
pick() {  # $1 task $2 run dir -> prints best ckpt path (or nothing)
  best=""
  for c in $(ls $2/model_*.pt | sort -V); do
    n=$(basename $c .pt | cut -d_ -f2); [ $((n % 500)) -eq 0 ] || [ "$c" = "$(ls $2/model_*.pt | sort -V | tail -1)" ] || continue
    vx=$(timeout 900 .venv/bin/python finetune/eval/dir_walk_probe.py $1 $c "0.2,0,0" 6 2>&1 | grep "^RES" | sed -E 's/.*got vx ([-+0-9.]+).*/\1/')
    up=$(NENV=128 REALPOSE=1 timeout 900 .venv/bin/python finetune/eval/getup_style.py $c 10 $1 2>&1 | grep -A1 "^RES" | sed -nE 's/.*up ([0-9]+)%.*/\1/p')
    echo "  $(basename $c) flat vx $vx  getup(real pose) $up%" >> $O/eval.txt
    awk -v v="${vx:-0}" -v u="${up:-0}" 'BEGIN{exit !(v>=0.12 && u>=80)}' && best=$c
  done
  echo $best
}
for st in A B; do
  T=$B$st
  uv run --frozen train $T --env.scene.num-envs 64 --agent.max-iterations 2 --agent.logger tensorboard --agent.resume True \
    --agent.load-run $R --agent.load-checkpoint $CK --agent.run-name smoke_v10$st > $O/logs/smoke_$st.log 2>&1 \
    || { echo "$(date '+%F %T') SMOKE FAILED walk_v10$st" >> $S; exit 1; }
  rm -rf logs/rsl_rl/velstand/*_smoke_v10$st
  for try in 1 2 3 4 5; do
    echo "$(date '+%F %T') START walk_v10$st try $try (from $R/$CK)" >> $S
    rm -rf logs/rsl_rl/velstand/*_walk_v10$st
    uv run --frozen train $T --env.scene.num-envs ${ENVS:-1024} --agent.max-iterations ${ITERS:-1500} --agent.logger tensorboard \
      --agent.resume True --agent.load-run $R --agent.load-checkpoint $CK --agent.run-name walk_v10$st > $O/logs/train_$st.log 2>&1
    rc=$?; echo "$(date '+%F %T') END walk_v10$st exit=$rc" >> $S
    grep -q "out of memory" $O/logs/train_$st.log || break
    echo "$(date '+%F %T') OOM walk_v10$st, retry in 3 min" >> $S; sleep 180
  done
  D=$(ls -td logs/rsl_rl/velstand/*_walk_v10$st 2>/dev/null | head -1)
  echo "== stage $st ($D) checkpoint check" >> $O/eval.txt
  C=$(pick $T $D)
  [ -n "$C" ] || { echo "$(date '+%F %T') FAILED walk_v10$st (no checkpoint kept walking + getting up)" >> $S; exit 1; }
  echo "  kept $C" >> $O/eval.txt
  echo "-- slopes $(basename $C)" >> $O/eval.txt; slope $T $C >> $O/eval.txt
  R=$(basename $D); CK=$(basename $C)
done
echo "-- flat walk all directions" >> $O/eval.txt
.venv/bin/python finetune/eval/dir_walk_probe.py $T $C "0.2,0,0;-0.15,0,0;0,0.15,0;0,-0.15,0;0,0,0" 8 2>&1 | grep "^RES" >> $O/eval.txt
echo "-- getup flat back" >> $O/eval.txt
NENV=256 FACE_DOWN=0 .venv/bin/python finetune/eval/getup_style.py $C 10 $T 2>&1 | grep -A1 "^RES" >> $O/eval.txt
echo "$(date '+%F %T') ALL DONE (walk_v10) kept $C" >> $S
