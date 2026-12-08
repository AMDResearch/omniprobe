# Using the rocjitsu GPU simulator as a data source: worked recipes

rocjitsu is AMD's functional GPU simulator. It runs an unmodified HIP application, and its plugins
record per-instruction (per-PC) data that neither Omniprobe's instrumentation nor hardware counters
can provide. `omniprobe-sim-import` ([sim-import.md](sim-import.md)) attributes that data to ISA
instructions and source lines. Neither step needs a GPU.

This page gives one recipe per use case. Each recipe has the rocjitsu config snippet, the import
command, and an excerpt of real output. The output excerpts come from prototype runs on an MI210
host (gfx90a) in December 2026; the scope is Pennant (a Lagrangian hydrodynamics mini-app) and
rocBLAS/hipBLASLt GEMMs.

> **Status.** The plugins used here exist only on the local prototype branch `rjop/hybrid-l2` of
> rocjitsu, which has not been published. `l2-miss` also exists on the `L2_augmentation` branch. The
> file format is specified in [simulator-results-envelope.md](simulator-results-envelope.md).

## Common setup

Start from the simulator config of the target, for example `configs/gfx90a_mi210_kmd.json` (the
MI210; it is the only shipped config with `cache_geometry_from_config: true`, which gives the real
8 MiB, 16-way L2). Then add a `plugins` section and, for every plugin except `l2-miss`, a file sink:

```json
{
  "plugins": { "pc-profile": {} },
  "require_all_plugins": true,
  "sinks": { "types": ["file"], "dir": "/path/to/out/sinks" }
}
```

Then run the application under the simulator, and import its output:

```bash
ROCR_VISIBLE_DEVICES=0 rocjitsu --config app.json --daemon -- ./app args   # writes sinks/<plugin>.log
omniprobe-sim-import sinks/pc-profile.log --binary ./app                    # text, one row per PC
omniprobe-sim-import sinks/pc-profile.log --binary ./app --by line          # one row per source line
omniprobe-sim-import sinks/pc-profile.log --binary ./app -t json -o r.json  # for scripts and IntelliKit
```

- **`ROCR_VISIBLE_DEVICES`.** Under rocjitsu it selects *simulated* devices. The simulated MI210 is
  device 0, so a value such as `2,3` hides it and the application fails.
- **File sinks.** With `--daemon` the sink files are written. In local mode (no `--daemon`), the
  prototype runs printed the records on stdout instead; `grep '^{"schema"'` extracts them. Why this
  happens was not investigated.
- **One plugin per run where counts matter.** Plugins that hook every instruction
  (`pc-profile`, `memory-behavior`, `precision`) turn off the simulator's fast paths and change how
  uncached traffic reaches the L2. Do not combine them with `l2-miss` in a run whose L2 numbers you
  will use.
- **Cost.** Simulation is slow: Pennant `sedovflat` (480×540 mesh, 200 cycles, 892 dispatches) takes
  about 11 minutes on 24 host threads, against 62 ms of hydro time on the MI210. Use small inputs.
- **Build with `-g`** for source lines. Without DWARF (assembly libraries), every result is still
  reported per instruction.

## U1: L2 misses per source line, and how much reuse the L2 captures

The question: which source lines cause the L2 misses, and could the L2 do better on them?
`TCC_MISS` gives only a per-dispatch total.

```json
"plugins": { "l2-miss": { "out": "/path/to/app.l2miss.jsonl" } }
```

```bash
omniprobe-sim-import app.l2miss.jsonl --binary ./app --by line
# with Omniprobe's MemoryAnalysis of the same program and input, run on real hardware:
omniprobe -i -a MemoryAnalysis -t json -o op-ma.json -- ./app_instrumented args
omniprobe-sim-import app.l2miss.jsonl --binary ./app --omniprobe-json op-ma.json --by line
```

Real output, Pennant `sedovflat`, 200 cycles, kernel `gpuMain2` (columns trimmed):

```text
--- gpuMain2<4>: 200 dispatch(es), misses 142619309, hits 737953491, ...
  #  source                      misses    hits      lines_used(op)  reuse_captured  pcs                         group
  1  HydroGPU.cc:468             25920200  26023400  25920000        -0.000          0x35e12c,0x35e0cc           -
  2  HydroGPU.cc:478             25920000  25920000  25920000        0.000           0x35e340                    -
  3  HydroGPU.cc:391             12960000  13063600  12960000        0.000           0x35d678,0x35d35c           G3
  5  amd_hip_vector_types.h:521  6506201   87486199  58320000        0.888           0x35d2c8,0x35d7ec,0x35d300  G5
  6  HydroGPU.cc:370             6505811   25894189  39684000        0.836           0x35d2c0                    G4
```

**How to read it.** `reuse_captured = 1 − misses / lines_used`, where `lines_used` is the number of
cache lines Omniprobe measured each wave-level access touching, summed (`cache_lines_used`).

| `reuse_captured` | Meaning | Lever |
|---|---|---|
| about 0 | Streaming: every line touched misses once. This is the compulsory floor. | Touch fewer lines (a smaller footprint). |
| high (`:521`, `:370`) | Neighbouring instructions or waves reuse the lines. | None; the L2 already does its job. |
| negative | Lines are fetched more than once: lost reuse. | Access order, blocking, fusion. |

`Gn` marks sharing groups: instructions whose misses fall on the same cache lines. How the misses
split between members depends on wave scheduling; only their sum is stable. Excess cache lines alone
(coalescing) cannot tell these cases apart; the combination can.

**What the prototype established on Pennant** (the gate results are recorded in Omniprobe's workflow
packet `.agents/workflows/active/ft_sim-import/artifacts.md`):

- Per-kernel totals match the MI210's `TCC_MISS` to within 0–1.1% for three of the four kernels, and
  7% for the fourth.
- The top-5 lines are the same at every CPU thread budget tried (4, 16, 24, 32).
- The output led to a source change that reduced gpuMain2's footprint (three index arrays derived
  instead of loaded). The MI210 measured `TCC_MISS` −13.64% and −9.29% for the two changed kernels,
  exactly as the simulator predicted. Kernel time fell 1.7% and 6.8%, with bit-identical results.

## U2: assembly and library kernels (rocBLAS, hipBLASLt)

Omniprobe instruments LLVM IR, so it cannot see Tensile assembly kernels. The simulator runs them
unmodified, and the importer attributes their PCs to instructions. There is no DWARF, so there are no
source lines.

```json
"plugins": { "memory-behavior": {} }      // second run: { "pc-profile": {} }
```

```bash
omniprobe-sim-import sinks/memory-behavior.log --co \
  /opt/rocm/lib/rocblas/library/TensileLibrary_Type_SS_Contraction_l_Ailk_Bljk_Cijk_Dijk_CU104_gfx90a.co \
  --kernel Cijk --top 6
```

Real output, a 256×256×256 rocBLAS SGEMM (kernel `Cijk_Ailk_Bljk_SB_MT16x64x32_MI16x16x4x1_…`;
columns trimmed):

```text
  #  pc        kind   lines_touched  executions  bytes_requested  lines_ideal  instruction
  1  0x20f54c  load   24576          3072        1572864          12288        buffer_load_dwordx2 v[22:23], v18, s[8:11], 0 offen
  2  0x20f560  load   24576          3072        3145728          24576        buffer_load_dwordx4 v[24:27], v19, s[12:15], 0 offen
  4  0x210084  load   8192           512         524288           4096         buffer_load_dwordx4 v[8:11], v7, s[20:23], 0 offen
  5  0x2100ec  store  8192           512         524288           4096         buffer_store_dwordx4 v[12:15], v6, s[16:19], 0 offen
```

- `lines_touched / lines_ideal` is the coalescing ratio of each access: 2.0 for the first load
  (twice the lines a fully coalesced access would need), 1.0 for the second. The `--co` argument is
  the library's code-object file. With a host binary that embeds its kernels, use `--binary`.
- `pc-profile` on the same kernel gives execution counts per instruction, including the MFMA main
  loop. For example `v_mfma_f32_16x16x4f32 a[0:3], v0, v8, a[0:3]` at `0x20f4b4` ran 3072 times.
- The HIP runtime's own blit kernels (`__amd_rocclr_*`) are built by the runtime at run time. No
  file holds them, so they are labelled as such and counted as `runtime_blit_kernel`.

## U3: lane utilisation, branch directions and instruction counts per PC

```json
"plugins": { "pc-profile": {} }
```

```bash
omniprobe-sim-import sinks/pc-profile.log --binary ./app --by line
```

Real output, Pennant `sedovflat` (kernel totals):

```text
--- gpuMain2<4>: 200 dispatch(es), executions 2711880000, active_lanes 173145600000, wave_lanes 173560320000,
                 branch_taken 0, branch_not_taken 12960000
--- gpuMain4<4>: 200 dispatch(es), executions 729001800, active_lanes 45826568800, wave_lanes 46656115200,
                 branch_taken 3239800, branch_not_taken 9720200
  #  source                    executions  active_lanes  wave_lanes
  1  amd_warp_functions.h:380  77760000    4976640000    4976640000
  2  HydroGPU.cc:704           45360000    2903040000    2903040000
```

- Lane utilisation is `active_lanes / wave_lanes`: 99.8% in gpuMain2 and 98.2% in gpuMain4 over the
  whole kernel, per PC and per line in the rows.
- `branch_taken` / `branch_not_taken` count direct branches only. A branch to the next instruction
  reads as not taken.
- The counts are per ISA instruction. Omniprobe's `BasicBlockAnalysis` counts LLVM IR blocks, which do
  not map one to one onto ISA blocks.

## U4: scratch (spill) traffic per instruction

Omniprobe's instrumentation runs before register allocation, so it cannot see spills. `pc-profile`
counts the bytes each instruction moves to and from scratch (private) memory.

```json
"plugins": { "pc-profile": {} }
```

```bash
omniprobe-sim-import sinks/pc-profile.log --binary ./app --rank-by scratch_store_bytes --top 10
```

In the prototype runs (Pennant, rocBLAS SGEMM, hipBLASLt HGEMM), `scratch_load_bytes` and
`scratch_store_bytes` were 0 in every kernel: none of them spills. A kernel that spills shows its
spill and fill instructions (`scratch_store_*`, `scratch_load_*`, or `buffer_*` against the scratch
descriptor) at the top of this ranking.

## U5: reuse distance, working set, and L2 geometry sweeps

```json
"plugins": { "reuse-distance": {} }
```

```bash
omniprobe-sim-import sinks/reuse-distance.log --binary ./app --by line
# measured misses for several L2 geometries, next to the LRU prediction from reuse distances:
rocjitsu-l2-geometry-sweep.py --rocjitsu build/tools/rocjitsu/rocjitsu \
    --config configs/gfx90a_mi210_kmd.json --sizes 64,256,1024,8192 --ways 4,16 --out sweep -- ./app args
```

- Per PC, `reuse-distance` writes `accesses`, `cold` (first touch of a line in the dispatch) and
  `histogram`, a log2 histogram of reuse distances in 128 B lines. The header lists the bucket edges.
- A fully associative LRU cache of C lines hits exactly the accesses with a distance below C, so one
  run predicts the misses of every capacity.

Real output, Pennant `sedovflat`, `gpuMain3_interior`:

```text
  #  source           cold      accesses   pcs
  1  HydroGPU.cc:658  14904115  118839735  0x103148,0x103168,0x103150,0x103170
  2  HydroGPU.cc:656  7452115   59848300   0x103178,0x103188,0x103180,0x103190
```

Sweep, Pennant `sedovsmall` (9×9 mesh; its working set fits in every size, so all misses are
compulsory):

```text
geometry         misses  accesses  LRU(full) misses
l2_64k_4w         16721     86714             16711
l2_256k_16w       16720     86714             16710
l2_8192k_16w      16720     86714             16710
```

Limits:

- The access order is the simulator's wave schedule, not the hardware's.
- Distances are per dispatch: the simulated L2 is invalidated when each kernel completes, and the
  MI210 measurements above agree that kernels start with no useful L2 contents.
- Uncached traffic is not in the stream.

## Do not use it for

These limits come from the research behind this prototype:

- **Anything timed.** Cycles, stalls, latency, bandwidth, memory-level parallelism: the simulator
  has no clock model. Use PC sampling, SQTT/ATT or rocprof-compute.
- **Occupancy.**
  - Theoretical occupancy follows from register, LDS and scratch usage in the code-object
    metadata; the simulator adds nothing.
  - Achieved occupancy needs a clock.
  - The simulator's own residency ignores VGPR usage (wave slots are not limited by VGPRs). It is
    wrong for high-VGPR kernels, and that also skews L2 behaviour for them.
- **Latency-hiding slack** (`memory-behavior` shadow metrics) as a decision metric. It is a
  numerator without a denominator, and uncalibrated.
- **LDS bank conflicts.** The simulator's LDS has no banks. Omniprobe's measured model reproduces
  the hardware counter. Exception: assembly kernels, which Omniprobe cannot instrument.
- **TLB, instruction cache, MALL / memory-side cache.** There is no model, or it is uncalibrated;
  the MI210 config has no memory-side cache.
- **Hybrid dispatch together with `l2-miss`.** Hybrid simulates a sample of workgroups, which has no
  neighbours and no capacity pressure. L2 counts need full simulation. Per-PC quantities that depend
  only on each instruction's own addresses and masks (coalescing, lane use, instruction counts) are
  safe under hybrid; the importer shows `sampled n of m workgroups` for such runs.
- **Omniprobe-instrumented binaries under the simulator, for cache work.** The instrumentation's
  messaging uses device-wide atomics, and every vector atomic in the simulator flushes the L2. Run
  the uninstrumented program, or the original kernels of an instrumented binary (Omniprobe not
  loaded).
- **Totals.** `TCC_MISS` and the other counters are exact and free. The simulator adds attribution,
  not totals.
