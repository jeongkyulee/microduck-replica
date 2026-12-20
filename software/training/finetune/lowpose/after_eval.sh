#!/usr/bin/env bash
cd "$(dirname "$0")/../.."
until grep -q DONE finetune/lowpose/eval/eval.txt 2>/dev/null; do sleep 30; done
ENVS=2560 finetune/lowpose/queue_cardlimits.sh
