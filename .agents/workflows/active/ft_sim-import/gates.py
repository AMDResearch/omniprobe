#!/usr/bin/env python3
"""Gate 1 (novelty) and gate 2 (rank stability) for the Pennant sedovflat runs.

gate1 SIM_IMPORT.json OMNIPROBE_MA.json   per kernel: top-10 lines by L2 misses (rocjitsu
                                          l2-miss via omniprobe-sim-import) vs top-10 by
                                          excess_cache_lines (Omniprobe MemoryAnalysis, MI210)
gate2 LABEL=SIM_IMPORT.json ...           per kernel: top-5 lines by misses across runs
Lines are keyed by (source basename, line); kernels by name without return type/args.
"""
import json, os, re, sys
from collections import defaultdict

KERNELS = ("gpuMain2", "gpuMain3_interior", "gpuMain4", "gpuMain5")

def kname(n):
    n = re.sub(r"^void ", "", n).split("(")[0].split(" [clone")[0]
    return re.sub(r"<.*>$", "", n)

def sim_lines(path):
    r = json.load(open(path))
    out = defaultdict(lambda: defaultdict(float)); isa = defaultdict(lambda: defaultdict(set))
    totals = defaultdict(float)
    for k in r["kernels"]:
        kn = kname(k["kernel"])
        totals[kn] += k["totals"].get("misses", 0)
        for s in k["sites"]:
            if "line" in s:
                key = (os.path.basename(s["source_file"]), s["line"])
                out[kn][key] += s["metrics"].get("misses", 0)
                if s["metrics"].get("misses", 0) > 0:
                    isa[kn][key].add(s["isa"])
    return out, isa, totals

def op_lines(path):
    d = json.load(open(path))
    out = defaultdict(lambda: defaultdict(float)); isa = defaultdict(lambda: defaultdict(set))
    used = defaultdict(lambda: defaultdict(float))
    for rec in d:
        kn = kname(rec["kernel"])
        for a in rec["accesses"]:
            if a.get("memory_space") != "global":
                continue
            key = (os.path.basename(a["source_file"]), a["line"])
            out[kn][key] += a.get("excess_cache_lines", 0)
            used[kn][key] += a.get("cache_lines_used", 0)
            if a.get("isa_instruction"):
                isa[kn][key].add(a["isa_instruction"])
    return out, isa, used

def top(m, n):
    return [k for k, v in sorted(m.items(), key=lambda kv: (-kv[1], kv[0])) if v > 0][:n]

def ranks(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    r = [0.0] * len(vals); i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        for t in range(i, j + 1):
            r[order[t]] = (i + j) / 2 + 1
        i = j + 1
    return r

def spearman(a, b):
    ra, rb = ranks(a), ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5; vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else float("nan")

def fmt(key):
    return f"{key[0]}:{key[1]}"

def gate1(sim_path, op_path):
    sim, sim_isa, _ = sim_lines(sim_path)
    op, op_isa, op_used = op_lines(op_path)
    for kn in KERNELS:
        s, o = sim.get(kn, {}), op.get(kn, {})
        ts, to = top(s, 10), top(o, 10)
        print(f"\n### {kn}")
        print(f"lines with misses>0: {sum(1 for v in s.values() if v > 0)}; lines with excess>0: {sum(1 for v in o.values() if v > 0)}")
        print("| rank | top by L2 misses (rocjitsu) | misses | excess there | top by excess_cache_lines (Omniprobe) | excess | misses there |")
        print("|---|---|---|---|---|---|---|")
        for i in range(10):
            a = ts[i] if i < len(ts) else None; b = to[i] if i < len(to) else None
            print(f"| {i+1} | {fmt(a) if a else '-'} | {int(s[a]) if a else ''} | {int(o.get(a, 0)) if a else ''} "
                  f"| {fmt(b) if b else '-'} | {int(o[b]) if b else ''} | {int(s.get(b, 0)) if b else ''} |")
        for n in (5, 10):
            print(f"overlap@{n}: {len(set(ts[:n]) & set(to[:n]))}/{min(n, len(ts), len(to)) if ts and to else 0}"
                  f" (sim has {len(ts[:n])}, omniprobe has {len(to[:n])})")
        union = sorted(set(ts) | set(to))
        if len(union) > 1:
            print(f"Spearman on the union of both top-10s ({len(union)} lines; absent = 0): "
                  f"{spearman([s.get(k, 0) for k in union], [o.get(k, 0) for k in union]):.3f}")
        allk = sorted(set(k for k, v in s.items() if v > 0) | set(k for k, v in o.items() if v > 0))
        if len(allk) > 1:
            print(f"Spearman on all lines with misses>0 or excess>0 ({len(allk)} lines): "
                  f"{spearman([s.get(k, 0) for k in allk], [o.get(k, 0) for k in allk]):.3f}")
        u = op_used.get(kn, {})
        both = sorted(k for k in set(s) | set(u) if s.get(k, 0) > 0 or u.get(k, 0) > 0)
        if len(both) > 1:
            print(f"cross-check (U6): Spearman of L2 misses vs Omniprobe cache_lines_used over {len(both)} lines: "
                  f"{spearman([s.get(k, 0) for k in both], [u.get(k, 0) for k in both]):.3f}; "
                  f"sum misses / sum cache_lines_used = {sum(s.values()) / max(1, sum(u.values())):.3f}")
            print("  top-10 by misses with cache_lines_used: " + ", ".join(f"{fmt(k)} {int(s[k])}/{int(u.get(k, 0))}" for k in ts))
        hi_s = [k for k in ts if o.get(k, 0) == 0]
        hi_o = [k for k in to if s.get(k, 0) == 0]
        print("high in L2 misses, zero excess: " + (", ".join(f"{fmt(k)} [{'/'.join(sorted(sim_isa[kn][k]))}; Omniprobe ISA: {'/'.join(sorted(op_isa[kn].get(k, []))) or 'none recorded'}]" for k in hi_s) or "none"))
        print("high in excess, zero L2 misses: " + (", ".join(f"{fmt(k)} [{'/'.join(sorted(op_isa[kn][k]))}]" for k in hi_o) or "none"))

def gate2(specs):
    runs = []
    for spec in specs:
        label, path = spec.split("=", 1)
        lines, _, totals = sim_lines(path)
        runs.append((label, lines, totals))
    for kn in KERNELS:
        print(f"\n### {kn}")
        print("| run | total misses | top-5 lines by misses (misses) |")
        print("|---|---|---|")
        base = top(runs[0][1].get(kn, {}), 5)
        for label, lines, totals in runs:
            t = top(lines.get(kn, {}), 5)
            print(f"| {label} | {int(totals.get(kn, 0))} | " + ", ".join(f"{fmt(k)} ({int(lines[kn][k])})" for k in t) +
                  (" | same set" + (", same order" if t == base else ", order differs") if set(t) == set(base) else f" | set differs: +{[fmt(k) for k in set(t)-set(base)]} -{[fmt(k) for k in set(base)-set(t)]}") + " |")
        # largest relative change of any base top-5 line vs the first run
        worst = 0.0
        for label, lines, _ in runs[1:]:
            for k in base:
                a, b = runs[0][1][kn][k], lines.get(kn, {}).get(k, 0)
                worst = max(worst, abs(b - a) / a if a else 0)
        print(f"largest relative change of a baseline top-5 line across runs: {worst:.4%}")

if __name__ == "__main__":
    if sys.argv[1] == "gate1":
        gate1(sys.argv[2], sys.argv[3])
    else:
        gate2(sys.argv[2:])
