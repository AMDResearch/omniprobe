# Using the rocjitsu GPU simulator as a data source: worked recipes

rocjitsu is AMD's functional GPU simulator. It runs an unmodified HIP application, and its plugins
record per-instruction (per-PC) data that neither Omniprobe's instrumentation nor hardware counters
can provide. `omniprobe-sim-import` ([sim-import.md](sim-import.md)) attributes that data to ISA
instructions and source lines. Neither step needs a GPU.

One Omniprobe command runs both steps (next section). The rest of this page gives one recipe per use
case. Each recipe has the command, the rocjitsu config snippet for running by hand, and an excerpt
of real output. The output excerpts come from prototype runs on an MI210 host (gfx90a) in December
2026; the scope is Pennant (a Lagrangian hydrodynamics mini-app), rocBLAS/hipBLASLt GEMMs and a
rocSOLVER LU kernel.

> **Status.** The plugins used here exist only on the local prototype branch `rjop/hybrid-l2` of
> rocjitsu, which has not been published. `l2-miss` also exists on the `L2_augmentation` branch. The
> file format is specified in [simulator-results-envelope.md](simulator-results-envelope.md).

## The one-command path: `omniprobe --simulator rocjitsu`

```bash
export ROCJITSU_ROOT=/path/to/rocjitsu/build          # or --rocjitsu /path/to/tools/rocjitsu/rocjitsu
omniprobe --simulator rocjitsu --sim-plugins l2-miss --sim-by line -- ./app args
omniprobe --simulator rocjitsu --sim-plugins l2-miss,pc-profile -t json -o sim.json -- ./app args
```

This one command does what the manual steps below do:

1. It finds the simulator (`--rocjitsu`, `$ROCJITSU`, `$ROCJITSU_ROOT/tools/rocjitsu/rocjitsu`, PATH).
2. It finds the MI210 config (`configs/gfx90a_mi210_kmd.json` of the rocjitsu source tree the build
   came from; override with `--sim-config` or `$ROCJITSU_CONFIG`).
3. It writes one config per plugin and runs the application once per plugin, in local mode, with
   `ROCR_VISIBLE_DEVICES=0`.
4. It imports each plugin's output with `omniprobe-sim-import` and prints the report, or with
   `-t json -o FILE` writes one JSON document (`omniprobe.simulate.v1`).

Nothing touches a GPU, and the application is not instrumented.

| Option | Meaning |
|---|---|
| `--sim-plugins LIST` | `l2-miss` (default), `pc-profile`, `memory-behavior`, `precision`, `reuse-distance`. Several plugins mean one run each, because instruction-hooking plugins change the L2 traffic the others see. |
| `--sim-kernel REGEX` | `pc-profile` and `reuse-distance` observe only matching kernels; for the other plugins it filters the report. |
| `--sim-every N` | Observe every N-th dispatch of each kernel (`pc-profile`, `reuse-distance`). Refused for plugins that cannot. |
| `--sim-threads N` | Host threads for the simulator (`--cpu-thread-budget`). |
| `--sim-hybrid K --sim-hybrid-kernel SYMBOL` | Hybrid dispatch: the simulator runs workgroups [0, K) of each dispatch of that kernel, and a real GPU runs the whole grid (see U2 at scale). `pc-profile`, `memory-behavior` and `precision` only. |
| `--sim-binary FILE`, `--sim-co FILE` | More code-object sources: libraries such as `librocsolver.so`, `.co`/`.hsaco` files. The application itself is always included. |
| `--compare-with FILE` | Omniprobe MemoryAnalysis JSON of the same program, for `reuse_captured` (U1). |
| `--sim-by pc\|line`, `--sim-top N`, `--sim-rank-by METRIC` | The text report's rows, length and order. |
| `--sim-output-dir DIR` | Where the generated configs, plugin output, simulator logs and JSON reports go (default `./omniprobe-sim-<time>`). The application's own output is in `DIR/<plugin>/simulator.log`. |

From Python, `Omniprobe().simulate("./app args", plugins=["l2-miss"])` does the same and returns
a `SimulationResult`; `result.report("l2-miss")` gives the imported report.

The front end refuses requests the simulator cannot answer, before anything runs, and says why:

- timing and its synonyms (`timing`, `cycles`, `latency`, `stalls`, `bandwidth`, `throughput`);
- `occupancy`, LDS bank conflicts, TLB/MALL/instruction cache;
- `l2-miss` or `reuse-distance` with `--sim-hybrid` (a sample of workgroups has no neighbours and
  no capacity pressure).

The list of what not to use the simulator for is at the end of this page.

General points:

- **`ROCR_VISIBLE_DEVICES`.** Under rocjitsu it selects *simulated* devices, and the simulated MI210 is
  device 0. A value such as `2,3` (meant for real GPUs) hides it and the application fails. The front
  end sets it for you; set it yourself when running rocjitsu by hand.
- **One plugin per run where counts matter.** Plugins that hook every instruction
  (`pc-profile`, `memory-behavior`, `precision`) turn off the simulator's fast paths and change how
  uncached traffic reaches the L2.
- **Cost.** Simulation is slow: Pennant `sedovflat` (480×540 mesh, 200 cycles, 892 dispatches) takes
  about 11 minutes on 24 host threads, against 62 ms of hydro time on the MI210. Use small inputs.
- **Build with `-g`** for source lines. Without DWARF (assembly libraries), every result is still
  reported per instruction.

### By hand: rocjitsu, then `omniprobe-sim-import`

Start from the simulator config of the target, for example `configs/gfx90a_mi210_kmd.json`. It is the
only shipped config with `cache_geometry_from_config: true`, which gives the MI210's real 8 MiB,
16-way L2. Add a `plugins` section and, for every plugin except `l2-miss`, a file sink:

```json
{
  "plugins": { "pc-profile": {} },
  "require_all_plugins": true,
  "sinks": { "types": ["file"], "dir": "/path/to/out/sinks" }
}
```

The sink directory must exist: rocjitsu does not create it, and if it cannot open the sink it writes
the records to stderr instead. Then run the application and import its output:

```bash
mkdir -p /path/to/out/sinks
ROCR_VISIBLE_DEVICES=0 rocjitsu --config app.json -- ./app args              # writes sinks/<plugin>.log
omniprobe-sim-import sinks/pc-profile.log --binary ./app                    # text, one row per PC
omniprobe-sim-import sinks/pc-profile.log --binary ./app --by line          # one row per source line
omniprobe-sim-import sinks/pc-profile.log --binary ./app -t json -o r.json  # for scripts and IntelliKit
```

The recipes below give both forms.

## U1: L2 misses per source line, and how much reuse the L2 captures

The question: which source lines cause the L2 misses, and could the L2 do better on them?
`TCC_MISS` gives only a per-dispatch total.

```json
"plugins": { "l2-miss": { "out": "/path/to/app.l2miss.jsonl" } }
```

```bash
omniprobe --simulator rocjitsu --sim-plugins l2-miss --sim-by line [--compare-with op-ma.json] -- ./app args
# by hand:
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
omniprobe --simulator rocjitsu --sim-plugins memory-behavior,pc-profile --sim-kernel Cijk \
    --sim-co /opt/rocm/lib/rocblas/library/TensileLibrary_Type_SS_Contraction_l_Ailk_Bljk_Cijk_Dijk_CU104_gfx90a.co -- ./sgemm_driver   # any program calling rocblas_sgemm
# by hand:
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

### U2 at scale: hybrid dispatch

Simulating every workgroup of a large GEMM is slow. Hybrid dispatch simulates only the first K
workgroups of each dispatch of one kernel, while a real GPU runs the grid. The per-instruction
quantities of `pc-profile`, `memory-behavior` and `precision` describe each workgroup's own
instructions and addresses, so a sample of workgroups is representative for them. L2 misses and
reuse distances are not, and are refused.

```bash
ROCR_VISIBLE_DEVICES=2 omniprobe --simulator rocjitsu --sim-plugins pc-profile \
    --sim-hybrid 4 --sim-hybrid-kernel Cijk_Ailk_Bljk_SB_MT64x32x32_MI16x16x4x1_SN_..._WGM5 \
    --sim-co /opt/rocm/lib/rocblas/library/TensileLibrary_Type_SS_Contraction_l_Ailk_Bljk_Cijk_Dijk_CU104_gfx90a.co \
    -t json -o hyb.json -- ./sgemm_driver s 1024 1024 1024 1 0      # type M N K reps beta
```

Real result: rocBLAS SGEMM 1024³ with beta 0, rocjitsu `rjop/hybrid-l2`, MI210. It took 11 s in total,
including the import. The driver's output hash is `c5268ef18ff11ea3`, the same as the native run. The
report says `workgroups 512, observed 4` for the Tensile kernel, and all 500 of its sites are
attributed to instructions.

What you must know:

- **A GPU is needed.** The hardware half runs on the GPU that your `ROCR_VISIBLE_DEVICES` selects
  (its first entry). The application itself still sees only the simulated device: the front end gives
  the hardware agent your value through a small wrapper. Without `ROCR_VISIBLE_DEVICES`, the agent
  takes the first GPU HSA lists.
- **The kernel symbol must be exact.** It is the mangled symbol as in the code object, not a regex;
  rocjitsu splits one kernel per run. Other kernels are fully simulated (for example rocBLAS's
  helper kernel, reported with `kernel ?`).
- **Idempotent kernels only.** The GPU runs the whole grid, including the simulated workgroups (a
  redundant grid: gfx90a cannot take the filter prologue that would avoid it). So the kernel must
  give the same output when a workgroup runs twice: GEMMs with beta = 0, not beta ≠ 0. Kernels with
  global atomics are refused by rocjitsu.
- **Mode B (inverted hybrid) is not available on ROCm 7.2.3**, and is not driven by this front end.
- **Local mode only.** The front end never uses `--daemon`.
- If the hardware half fails (for example a `ROCR_VISIBLE_DEVICES` value naming no GPU), rocjitsu
  faults the grid, the application gets wrong results, and the command exits 1.
- `sum` metrics cover the sample; the report shows `sampled 4 of 512 workgroups`.

## U3: lane utilisation, branch directions and instruction counts per PC

```json
"plugins": { "pc-profile": {} }
```

```bash
omniprobe --simulator rocjitsu --sim-plugins pc-profile --sim-by line -- ./app args
# by hand:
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

```bash
omniprobe --simulator rocjitsu --sim-plugins pc-profile --sim-kernel getf2_npvt_small \
    --sim-binary /opt/rocm/lib/librocsolver.so --sim-by line --sim-rank-by scratch_store_bytes --sim-top 4 \
    -- ./getrf 20
# by hand: "plugins": { "pc-profile": { "kernel": "getf2_npvt_small" } }, then
omniprobe-sim-import sinks/pc-profile.log --binary /opt/rocm/lib/librocsolver.so --by line --rank-by scratch_store_bytes
```

Real output: rocSOLVER's `getf2_npvt_small_kernel<20,float>`, reached through the public API
`rocsolver_sgetrf_npvt` on a 20×20 matrix. The driver `getrf` checks L·U = A on the host (`n=20 status=0
max_rel_err=2.07e-07 OK` under the simulator). The code object declares 363 VGPR spills and 2,112 B of
private segment. Run with the command above in 0.7 s of simulation plus 1m50s of import (librocsolver
holds many code objects to match):

```text
--- rocsolver::v33200::getf2_npvt_small_kernel<20,float,int,int,float*>: 1 dispatch(es),
    scratch_store_bytes 209704, executions 8072, active_lanes 102796, wave_lanes 516608, ...
  code object: /opt/rocm/lib/librocsolver.so[gfx90a #28]
  #  source                                       scratch_store_bytes  executions  active_lanes  wave_lanes
  1  amd_device_functions.h:691                   166864               5153        65336         329792
  2  roclapack_getf2_specialized_kernels.hpp:0    42440                1187        19926         75968
  3  roclapack_getf2_specialized_kernels.hpp:178  160                  120         2400          7680
  4  rocblas_utility.hpp:0                        80                   1           20            64
```

- The kernel stores 209,704 B to scratch and loads 35,040 B back (`scratch_load_bytes`; rank by it
  to see the fills).
- 80% of the stores come from one inlined device function (`amd_device_functions.h:691`).
  Line 0 is compiler-generated code with no source line.
- Each spill instruction moves 80 B: 20 active lanes × 4 B. The kernel runs one wave64 with
  20 active lanes, so lane use is 20% (`active_lanes / wave_lanes`).
- The prototype's other runs (Pennant, rocBLAS SGEMM, hipBLASLt HGEMM) had no scratch traffic at all.

## U5: reuse distance, working set, and L2 geometry sweeps

```json
"plugins": { "reuse-distance": {} }
```

```bash
omniprobe --simulator rocjitsu --sim-plugins reuse-distance --sim-kernel gpuMain3 --sim-by line -- ./app args
# by hand:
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
- **Hybrid dispatch together with `l2-miss` or `reuse-distance`.** Hybrid simulates a sample of
  workgroups, which has no neighbours and no capacity pressure, so L2 counts need full simulation.
  Per-PC quantities that depend only on each instruction's own addresses and masks (coalescing, lane
  use, instruction counts) are safe under hybrid (`--sim-hybrid`, U2 at scale).
- **Omniprobe-instrumented binaries under the simulator, for cache work.** The instrumentation's
  messaging uses device-wide atomics, and every vector atomic in the simulator flushes the L2. Run
  the uninstrumented program, or the original kernels of an instrumented binary (Omniprobe not
  loaded).
- **Totals.** `TCC_MISS` and the other counters are exact and free. The simulator adds attribution,
  not totals.
