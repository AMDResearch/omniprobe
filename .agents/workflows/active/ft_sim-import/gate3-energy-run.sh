#!/bin/bash
# erun.sh VARIANT I : one native run on GPU 2 with the energy counter read before/after (holds the lock exclusively)
v=$1; i=$2
e() { rocm-smi -d 2 --showenergycounter | awk -F': ' '/Accumulated Energy/{print $3}'; }
e0=$(e); t0=$(date +%s.%N)
/home/rvanoo/rjop/scratch/op/pennant-$v/pennant sedovflat.pnt > run-$v-$i.log 2>&1
t1=$(date +%s.%N); e1=$(e)
echo "$v $i wall=$(echo "$t1-$t0"|bc) energy_J=$(echo "($e1-$e0)/1000000"|bc -l) $(grep -o 'hydro cycle run time = *[0-9.e+-]*' run-$v-$i.log) $(grep -o 'cycle = *[0-9]*' run-$v-$i.log | tail -1)"
