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
