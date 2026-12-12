#!/usr/bin/env bash
# Retrain the 6 non-roller card behaviours with the 100 g head payload (duck-1372).
# One run at a time: a 4096-env run takes ~17 GB of the 32 GB GPU. Logs: retrain/<name>.log, checkpoints: logs/rsl_rl/<experiment>/...
cd "$(dirname "$0")/.."
run() {  # name task iters envs [extra args...]
  local name=$1 task=$2 iters=$3 envs=$4; shift 4
  echo "$(date '+%F %T') START $name" >> retrain/status.txt
  uv run --frozen train "$task" --env.scene.num-envs "$envs" --agent.max-iterations "$iters" \
     --agent.logger tensorboard "$@" > "retrain/$name.log" 2>&1
  local rc=$?
  echo "$(date '+%F %T') END $name exit=$rc" >> retrain/status.txt
}
export -f run
printf '%s\n' \
 "walk Mjlab-VelStand-Rough-Backlash-MicroDuck 9600 2560" \
 "sitstand Mjlab-SitStand-Flat-MicroDuck 10000 4096" \
 "ground_pick Mjlab-GroundPick-Flat-Backlash-MicroDuck 10000 4096" \
 "roulade Mjlab-Roulade-Flat-MicroDuck 10000 4096" \
 "kick_right Mjlab-BallKick-Flat-MicroDuck 10000 4096" \
 "kick_left Mjlab-BallKickLeft-Flat-Backlash-MicroDuck 10000 4096 --agent.experiment-name ball_kick_left" \
 | xargs -P 1 -L 1 bash -c 'run "$@"' _
echo "$(date '+%F %T') ALL DONE" >> retrain/status.txt
