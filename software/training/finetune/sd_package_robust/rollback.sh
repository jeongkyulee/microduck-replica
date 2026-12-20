#!/usr/bin/env bash
# Put the 12-12 fine-tuned walk back (undo the 12-13 robust walk). Usage: sudo bash rollback.sh
set -euo pipefail
ROOT=${1:-/media/ation1/armbi_root}
T=$ROOT/etc/robot/feetech-ft5/robotd.toml
cp -a "$T.before-robust-walk" "$T"; sync; echo "restored $T"
