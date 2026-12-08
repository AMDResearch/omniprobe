# Artifacts

Run data is in the worker's scratch (`/home/rvanoo/rjop/scratch/op/` on radha), not in the repo.

## Gate runs (Pennant sedovflat, cstop 200, `pennant-op` binary = Pennant built with Omniprobe's
## address plugin; rocjitsu f3de42881b runs its original kernels uninstrumented)

| Run | Where | Wall |
|---|---|---|
| rocjitsu l2-miss, default budget (= 24 threads) | runs/sedovflat/g1-b24 | 653 s |
| rocjitsu l2-miss, --cpu-thread-budget 32 (table maps to 24 threads: a repeat of b24) | runs/sedovflat/g2-b32 | 720 s |
| rocjitsu l2-miss, budget 16 | runs/sedovflat/g2-b16 | 806 s |
| rocjitsu l2-miss, budget 4 | runs/sedovflat/g2-b4 | 2530 s |
| Omniprobe MemoryAnalysis -t json, MI210 (ROCR_VISIBLE_DEVICES=2,3) | runs/op-sedovflat/c200 | 1990 s |

Each run was imported with `omniprobe-sim-import l2miss.jsonl --binary pennant-op -t json` (3.7 s).
`gates.py` (this directory) computes the tables: `gates.py gate1 SIM.json OP.json`,
`gates.py gate2 b24=... b32=... b16=... b4=...`. Outputs: scratch/op/gates/gate1.md, gate1-used.md, gate2.md.

## Gate 1 (novelty), per kernel, top-10 lines by L2 misses vs by excess_cache_lines

- gpuMain2: Omniprobe flags 1 line (403, excess 12.96M; 16 misses); rocjitsu's top-10 all have
  excess 0. overlap@5 0, @10 0; Spearman (union) -0.51.
- gpuMain3_interior: the 3 lines with excess are rocjitsu's top 3 (658, 656, 649). overlap@5 3/3,
  Spearman 0.75.
- gpuMain4, gpuMain5: no line has excess > 0; rocjitsu ranks 12 and 17 lines.
- Cross-check against Omniprobe's cache_lines_used (not excess): misses == lines used on streaming
  lines (e.g. 468: 25,920,200 vs 25,920,000), and far lower where neighbouring instructions reuse
  lines (amd_hip_vector_types.h:521 6.5M vs 58.3M, 658 26.3M vs 105.7M, 706/717/719 6.5M vs 19.4M).
  Overlap@5 misses vs used: 2, 4, 3, 1 (gpuMain5 is 17 near-tied lines).
- Omniprobe left 16,200 accesses per dispatch unattributed in gpuMain2 and gpuMain4
  ("no ISA instruction found for their source line").

## Gate 2 (rank stability), top-5 lines by misses at budgets 24 (default), 32, 16, 4

Same top-5 set in every kernel at every budget. Order changes only in gpuMain5, whose top lines
are within 0.4% of each other. Largest change of a baseline top-5 line: 0.31% (gpuMain2),
1.57% (gpuMain3_interior), 0% (gpuMain4), 0.35% (gpuMain5). Kernel totals vary up to 5.8%
(gpuMain3_interior 65.3M at b4 vs 69.3M at b32), including 0.5% between b24 and b32, which run
with the same thread allocation.

## Gate 0 (totals vs TCC_MISS), MI210 GPU 2, sedovflat cstop 200, rocprofv3 --pmc TCC_MISS_sum

Per dispatch, hardware / simulator: gpuMain2 713,168 / 713,097 (1.000), gpuMain3_interior
348,306 / 344,533 (1.011), gpuMain4 348,733 / 348,690 (1.000), gpuMain5 165,498 / 178,742 (0.926).
The MI210 also starts each of these kernels with no useful L2 contents, as the simulator assumes.

## Gate 3 preparation (act on a line), 2026-12-08

**Target choice.** With --omniprobe-json, every hot line in the four kernels has either
reuse_captured ~0 (misses == Omniprobe's lines used: streaming, compulsory) or high reuse already
captured (521, 370, 658, 656). misses ~= missed_lines for every row (no line is fetched twice), and
per-dispatch misses equal the footprint of the arrays touched (e.g. 658: 131.7k misses vs 129.6k lines
in cftot; 656: 65.6k vs 64.8k in cmaswt). There is no lost reuse to recover at line level on this
deck: the suggested candidates :658 and :521 are compulsory gathers whose reuse is already captured.
The only lever is footprint. The tool's top-10 of gpuMain2 contains four lines whose misses are the
full footprint of side-sized int index arrays (367 mapsp1, 368 mapsp2, 392 mapss3, 400 mapss4; 32.4k
lines per dispatch each, reuse_captured 0.000). Three of them are derivable: Mesh::initSides stores a
zone's sides contiguously and in order, so mapss3/mapss4 are the previous/next side and
mapsp2[s] == mapsp1[mapss4[s]].

**Change** (gate3-pennant-derive-side-maps.patch, scratch copy of Pennant only): gpuMain2 derives
i3/i4 from threadIdx.x and the zone's side count and gets p2 and p0 by __shfl of p1; gpuMain4 the
same for p2. Results: .xy/.ze/.zp/.zr and energy lines bit-identical on sedovsmall, leblanc, nohpoly
(polygonal mesh) and sedovflat (cstop 200).

**Prediction** (from the simulator's per-line misses): gpuMain2 -97,200 misses/dispatch (-13.6%),
gpuMain4 -32,400 (-9.3%), others unchanged.

| Kernel | TCC_MISS base -> mod (per dispatch) | change | rocjitsu l2-miss change | kernel time median base -> mod (5 runs x 200 dispatches) |
|---|---|---|---|---|
| gpuMain2 | 713,187 -> 615,912 | -13.64% | -13.64% | 105.68 -> 103.84 us (-1.74%; run medians 105.60-106.24 vs 103.36-104.00) |
| gpuMain4 | 348,735 -> 316,331 | -9.29% | -9.29% | 53.76 -> 50.08 us (-6.84%; 53.60-53.76 vs 50.08-50.24) |
| gpuMain3_interior | 349,559 -> 350,140 | +0.17% | +0.38% | 48.96 -> 48.96 us |
| gpuMain5 | 165,854 -> 165,778 | -0.05% | +0.05% | 23.36 -> 24.24 us (+3.8%, ranges overlap; code unchanged) |

gpuMain2 TCC_EA_RDREQ -27%. Hydro phase (3,136 cycles, tstop-limited): median 0.806 s -> 0.774 s
(-4.0%, ranges disjoint). Whole-run GPU energy (rocm-smi energy counter, GPU 2, 5.5 s runs dominated
by host init): 235.7 J -> 234.3 J median, ranges overlap: not resolved. Longer runs (15,000
cycles, tstop raised), only 2 pairs completed before the exclusive lock was starved by another
worker's back-to-back shared holders: energy 359.8/358.3 J -> 358.0/354.0 J (about -0.5 to -1.2%),
hydro 3.81/3.86 s -> 3.73/3.71 s (-2.6%). Indicative only (n=2).
