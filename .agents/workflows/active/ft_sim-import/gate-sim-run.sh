#!/bin/bash
# usage: mk.sh CSTOP BUDGET TAG  -> runs rocjitsu l2-miss on pennant-op sedovflat in ./TAG
C=$1; B=$2; T=$3
. /home/rvanoo/rocjitsu-radha/env-radha.sh
export TMPDIR=/home/rvanoo/rjop/scratch/op/tmp ROCR_VISIBLE_DEVICES=0  # simulated agent
D=/home/rvanoo/rjop/scratch/op/runs/sedovflat/$T; mkdir -p $D; cd $D
{ grep -v '^cstop' /home/rvanoo/rocjitsu-radha/pennant/test/sedovflat/sedovflat.pnt; echo "cstop   $C"; } > sedovflat.pnt
python3 - <<PY
import json
c=json.load(open('/home/rvanoo/rjop/scratch/op/rj-l2/emulation/rocjitsu/configs/gfx90a_mi210_kmd.json'))
c['plugins']={'l2-miss':{'out':'$D/l2miss.jsonl'}}; c['require_all_plugins']=True
json.dump(c,open('rj-config.json','w'),indent=1)
PY
export ROCJITSU_RUNTIME_DIR=$(mktemp -d $TMPDIR/rjrt-XXXXXX)
BA=""; [ "$B" != "default" ] && BA="--cpu-thread-budget $B"
S=$(date +%s.%N)
/home/rvanoo/rjop/scratch/op/build-rj-l2/tools/rocjitsu/rocjitsu --config rj-config.json $BA -- ${PENNANT_BIN:-/home/rvanoo/rjop/scratch/op/pennant-op/pennant} sedovflat.pnt > run.log 2>&1
rc=$?; echo "rc=$rc wall=$(echo "$(date +%s.%N) - $S" | bc)s cstop=$C budget=$B" | tee -a run.log; rm -rf "$ROCJITSU_RUNTIME_DIR"
