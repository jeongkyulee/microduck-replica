#!/usr/bin/env bash
# Fine-tune kissqy's card policies (V167) for the heavier head (duck-1372), one at a time,
# on the HD-1910 actuator twins (<task>-HD1910) — the actuator the card policies were trained on.
# Starting points were made by scripts/onnx_to_checkpoint.py into logs/rsl_rl/<experiment>/kissqy_init/.
# Actor-only starts (from ONNX) freeze the actor for the first FREEZE updates so the fresh critic
# learns the value function first; kick_right resumes a full checkpoint and needs no freeze.
cd "$(dirname "$0")/.."
ITERS=${ITERS:-1500}
FREEZE=${FREEZE:-100}
run() {  # name task envs start_ckpt freeze [extra...]
  local name=$1 task=$2 envs=$3 ckpt=$4 freeze=$5; shift 5
  echo "$(date '+%F %T') START $name" >> finetune/status.txt
  MICRODUCK_ACTOR_FREEZE_ITERS=$freeze uv run --frozen train "$task-HD1910" --env.scene.num-envs "$envs" \
     --agent.max-iterations "$ITERS" --agent.logger tensorboard \
     --agent.resume True --agent.load-run kissqy_init --agent.load-checkpoint "$ckpt" \
     --agent.run-name finetune_hd1910 "$@" > "finetune/$name.log" 2>&1
  local rc=$?
  echo "$(date '+%F %T') END $name exit=$rc" >> finetune/status.txt
}
run walk        Mjlab-VelStand-Rough-Backlash-MicroDuck    2560 model_9599.pt "$FREEZE"
run sitstand    Mjlab-SitStand-Flat-MicroDuck              4096 model_9999.pt "$FREEZE"
run ground_pick Mjlab-GroundPick-Flat-Backlash-MicroDuck   4096 model_9999.pt "$FREEZE"
run roulade     Mjlab-Roulade-Flat-MicroDuck               4096 model_9999.pt "$FREEZE"
run kick_right  Mjlab-BallKick-Flat-MicroDuck              4096 model_9999.pt 0
run kick_left   Mjlab-BallKickLeft-Flat-Backlash-MicroDuck 4096 model_9999.pt "$FREEZE"
echo "$(date '+%F %T') ALL DONE" >> finetune/status.txt
