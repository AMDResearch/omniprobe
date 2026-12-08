#!/bin/bash
# one exclusive-lock batch: alternating base/mod long runs (15000 cycles) and init-only runs (cstop 1)
cd /home/rvanoo/rjop/scratch/op/runs/hw/energy
e() { rocm-smi -d 2 --showenergycounter | awk -F': ' '/Accumulated Energy/{print $3}'; }
run() { v=$1; deck=$2; tag=$3
  e0=$(e); t0=$(date +%s.%N)
  /home/rvanoo/rjop/scratch/op/pennant-$v/pennant $deck > b-$tag-$v.log 2>&1
  t1=$(date +%s.%N); e1=$(e)
  echo "$tag $v wall=$(echo "$t1-$t0"|bc) energy_J=$(echo "($e1-$e0)/1000000"|bc -l) hydro=$(grep -o 'hydro cycle run time = *[0-9.e+-]*' b-$tag-$v.log | awk '{print $NF}')"
}
for i in 9 10 11 12 13 14 15 16; do run mod sedovflat.pnt L$i; run base sedovflat.pnt L$i; done

