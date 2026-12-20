#!/usr/bin/env bash
# Undo install.py: put the previous walk (robust walk) back. Usage: sudo bash rollback.sh
set -euo pipefail
T=${1:-/media/ation1/armbi_root}/etc/robot/feetech-ft5/robotd.toml
cp -a "$T.before-low-walk" "$T"; sync; echo "restored $T"
