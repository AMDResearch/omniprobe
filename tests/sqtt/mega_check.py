#!/usr/bin/env python3
"""Ground truth for mega_tasks.hip and comparison with counter_fit.py results.

  # 1. Truth: run each task alone (and none) under rocprofv3 --pmc; per-body
  #    counts = (total - baseline) / executions printed by the program.
  python3 mega_check.py truth ./mega_tasks --out truth [--blocks 16384 --steps 32]
  # 2. Fit the mixed run (all tasks) with --results-json, then compare:
  python3 mega_check.py compare results.json --truth truth

The task bodies are on mega_tasks.hip lines 88-98 (tasks 0-10) and 102 (task 11).
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys

COUNTERS = ["SQ_LDS_BANK_CONFLICT", "SQ_INSTS_LDS", "TCC_MISS", "TCC_REQ"]
TASKS = 12


def task_of_line(line):
    if 88 <= line <= 98:
        return line - 88
    return 11 if line == 102 else None


def truth_runs(args):
    os.makedirs(args.out, exist_ok=True)
    for mask in [0] + [1 << k for k in range(TASKS)]:
        tag = format(mask, "x")
        log = os.path.join(args.out, f"m{tag}.log")
        cmd = [args.rocprofv3, "--pmc", *args.counters, "--kernel-include-regex", "mega_tasks",
               "--output-format", "csv", "-d", os.path.join(args.out, f"m{tag}"), "-o", "run",
               "--", args.app, str(args.blocks), str(args.steps), tag, "1"]
        with open(log, "w") as f:
            rc = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT).returncode
        print(f"mask {tag}: rc={rc}")
        if rc:
            return rc
    table = load_truth(args.out, args.counters)
    print("task " + " ".join(f"{c:>22s}" for c in args.counters))
    for k in range(TASKS):
        print(f"{k:4d} " + " ".join(f"{table[k][c]:22.3f}" for c in args.counters))
    return 0


def load_truth(directory, counters=COUNTERS):
    def load(tag):
        totals = {c: 0.0 for c in counters}
        path = os.path.join(directory, f"m{tag}", "run_counter_collection.csv")
        for row in csv.DictReader(open(path)):
            if row["Counter_Name"] in totals:
                totals[row["Counter_Name"]] += float(row["Counter_Value"])
        text = open(os.path.join(directory, f"m{tag}.log")).read()
        listed = re.search(r"executions per task.*?:(.*)", text).group(1)
        return totals, {int(k): float(v) for k, v in (p.split(":") for p in listed.split())}

    base, _ = load("0")
    table = {}
    for k in range(TASKS):
        totals, executions = load(format(1 << k, "x"))
        table[k] = {c: (totals[c] - base[c]) / executions[k] for c in counters}
    return table


def compare(args):
    truth = load_truth(args.truth)
    results = json.load(open(args.results))
    for counter in COUNTERS:
        if counter not in results:
            continue
        r = results[counter]
        held = r["held_out_unexplained"]
        print(f"{counter}: unexplained {100 * r['unexplained']:.1f}%"
              + (f", held-out {100 * held:.1f}%" if held is not None else "")
              + f", lag {r['lag_windows']} windows")
        errors, inside, n = [], 0, 0
        for site, v in r["sites"].items():
            m = re.search(r"mega_tasks\.hip:(\d+)$", site)
            task = task_of_line(int(m.group(1))) if m else None
            if task is None:
                continue
            t = truth[task][counter]
            ci = v["interval"]
            ok = ci is not None and ci[0] <= t <= ci[1]
            inside += ok
            n += 1
            errors.append(abs(v["fit"] - t))
            shown = f"[{ci[0]:8.1f}, {ci[1]:8.1f}]" if ci else ""
            print(f"  task {task:2d}: truth {t:8.2f}  fit {v['fit']:8.2f} {shown} "
                  f"{'in' if ok else 'OUT'}")
        if errors:
            scale = max(abs(truth[k][counter]) for k in truth) or 1.0
            mean = sum(errors) / len(errors)
            print(f"  mean |error| {mean:.2f} ({100 * mean / scale:.1f}% of the largest truth); "
                  f"truth inside the 95% interval for {inside}/{n} tasks")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("truth")
    t.add_argument("app")
    t.add_argument("--out", default="truth")
    t.add_argument("--blocks", type=int, default=16384)
    t.add_argument("--steps", type=int, default=32)
    t.add_argument("--rocprofv3", default="/opt/rocm/bin/rocprofv3")
    t.add_argument("--counters", nargs="+", default=COUNTERS)
    c = sub.add_parser("compare")
    c.add_argument("results")
    c.add_argument("--truth", default="truth")
    args = parser.parse_args()
    return truth_runs(args) if args.cmd == "truth" else compare(args)


if __name__ == "__main__":
    sys.exit(main())
