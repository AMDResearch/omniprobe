# Importing simulator results (`omniprobe-sim-import`)

`omniprobe-sim-import` reads per-PC results that the rocjitsu GPU simulator's plugins write, and
reports them in Omniprobe's terms: per instruction (ISA and disassembly) and, where the code
object has DWARF, per source line. It runs offline and needs no GPU. The application runs
uninstrumented under the simulator; Omniprobe's runtime is not involved.

This gives Omniprobe-style reports for things instrumentation cannot measure, such as L2 misses
per instruction (`l2-miss` plugin). It also covers kernels Omniprobe cannot instrument (assembly
and library kernels): those are reported by PC and instruction even without debug information.

Most users do not call the importer directly: `omniprobe --simulator rocjitsu --sim-plugins ... -- app`
runs the application under the simulator and imports in one step (see
[rocjitsu-workflows.md](rocjitsu-workflows.md)). For worked recipes per use case (L2 misses per line, library kernels, lane use, spills, reuse
distance) and what not to use the simulator for, see [rocjitsu-workflows.md](rocjitsu-workflows.md).

## Usage

```bash
# 1. Run the application under rocjitsu with a plugin (rocjitsu's docs/plugins.md), e.g.
#      "plugins": { "l2-miss": { "out": "app.l2miss.jsonl" } }
# 2. Attribute the results to the application's code objects:
omniprobe-sim-import app.l2miss.jsonl --binary ./app            # text report, per instruction
omniprobe-sim-import app.l2miss.jsonl --binary ./app --by line  # per source line
omniprobe-sim-import app.l2miss.jsonl --binary ./app -t json -o report.json
omniprobe-sim-import lib.jsonl --co kernels.hsaco --kernel 'Cijk_.*' --top 50
omniprobe-sim-import --list-schemas
```

| Option | Meaning |
|---|---|
| `--binary FILE` | An application or library whose `.hip_fatbin` holds the code. Repeatable. |
| `--co FILE` | A code-object file: raw ELF, or an offload bundle such as a `.co`. Repeatable. |
| `--target GFX` | Processor used for disassembly. By default it comes from each record's `code_target`, else from the image's ELF header. |
| `-t text\|json`, `-o FILE` | Output format and destination (default: text on stdout). |
| `--by pc\|line` | Text view: one row per instruction (default), or per source line. |
| `--top N` | Rows per kernel in the text view (default 20). JSON always holds every row. |
| `--kernel REGEX` | Only dispatches whose kernel name matches. |
| `--rank-by METRIC` | Order rows by this metric, not the plugin's default. |
| `--omniprobe-json FILE` | Compare with Omniprobe: the `MemoryAnalysis -t json` output of the same program (below). |

The exit status is 0 on success, 1 for unreadable or invalid input (the message names the file
and line), and 2 for usage errors.

From Python (for example from IntelliKit):

```python
from omniprobe.api import Omniprobe
r = Omniprobe().import_simulation("app.l2miss.jsonl", binaries=["./app"])
for k in r.kernels:
    top = k.sites[0]
    print(k.kernel, hex(top.pc), top.disassembly, top.source_file, top.line, top.metrics)
```

## How attribution works

1. **Which code ran.** Each dispatch names a code-object image (`co_hash`). The image is matched
   to a file from `--binary`/`--co` by comparing executable segments byte for byte. Data segments
   may differ (`__constant__` variables are written after load). An image that matches no file,
   or several different files, is reported as `no_match` or `ambiguous`, never guessed.
2. **Which instruction.** `pc - code_load_bias` is the ELF virtual address in the matched file.
   kernelDB disassembles that file and maps the address to an instruction, with its source
   `file:line:column` when DWARF has it.
3. **Aggregation.** Sites are summed over a kernel's dispatches per `(pc, kind)`, then rolled up
   per source line. Each metric uses the aggregation (`sum`, `max`, `min`) declared by the
   plugin. `l2-miss` sharing groups list instructions whose misses fall on the same cache lines:
   how misses split between members depends on scheduling, while their sum does not.
4. **Nothing is dropped.** A site that cannot be attributed stays in its kernel, by address, and
   is counted under `unattributed` with a reason: `no_code_identity`, `image_missing`,
   `no_matching_code_object`, `ambiguous_code_object`, `no_target` (no `code_target`, no `--target`, and an
   ELF header the importer does not recognise), `runtime_blit_kernel` (below) or `pc_not_an_instruction`.

kernelDB runs here without an HSA agent (its `kernelDB(target, file)` constructor). Temporary
files go to `$TMPDIR`.

## Output (JSON, schema `omniprobe.sim_import.v1`)

- `input`: path, input schema, reader (`envelope` or an adapter), summary, context records
  (such as the L2 geometry) and warnings.
- `metrics`, `rank_by`: the plugin's metric declarations.
- `code_objects`: each image, its match status and matched files.
- `kernels[]`: kernel name, code object, dispatch ids, totals, and three lists:
  - `sites[]`: `pc`, `pc_is`, `kind`, `attribution`, `isa`, `disassembly`, `source_file`,
    `line`, `column`, `metrics`, `attrs`, `group`;
  - `lines[]`: per source line, with its PCs and metrics;
  - `groups[]`: the sharing groups.
- `unattributed`: per reason, the number of sites and records and the rank metric's total.

## Comparison with Omniprobe (`--omniprobe-json`)

The importer can join l2-miss results with Omniprobe's `MemoryAnalysis -t json` output for the same
program and input, which ran instrumented on real hardware. The two are joined per kernel and per
source line (file name and line number). Each line then gains:

- `lines_used`: Omniprobe's `cache_lines_used`, the distinct cache lines each wave-level access
  touched, summed;
- `lines_needed`, `excess_cache_lines`, and the line's `isa`;
- `reuse_captured = 1 − (misses per dispatch) / (lines_used per dispatch)`.

How to read `reuse_captured`:

- **Close to 0:** every line an access touches misses. This is the compulsory floor of a
  streaming access: the L2 cannot help, and the only lever is touching fewer lines (a smaller
  footprint).
- **High:** neighbouring instructions or waves reuse each other's lines.
- **Negative:** lines are fetched more than once, which means reuse is being lost.

Lines that only Omniprobe saw are listed per kernel as `lines_without_simulator_data`. Kernels
that only Omniprobe saw are listed in `omniprobe.kernels_without_simulator_data`. Neither
excess (coalescing) nor misses alone tell these cases apart; the combination does.

In the text view, `--by line` adds the `lines_used(op)` and `reuse_captured` columns.

## Inputs

The format is specified in [simulator-results-envelope.md](simulator-results-envelope.md).
`--list-schemas` prints the schemas this build reads. Any plugin that follows the envelope is
read without importer changes. Older schemas (`rocjitsu.l2_miss.v1`, `memory_behavior.v1`,
`precision.v1`) are read through adapters.

## Caveats

- The HIP runtime's own blit kernels (`__amd_rocclr_fillBufferAligned`, `__amd_rocclr_copyBuffer`)
  cannot be attributed. ROCclr compiles them at run time from OpenCL C source carried in
  `libamdhip64.so`, which holds no AMDGPU code object (checked with ROCm 7.2.3), so no file can
  match them. Their code object is labelled "HIP runtime blit kernels", and their sites are counted
  as `runtime_blit_kernel`, separately from genuine `no_matching_code_object` cases.
- Assembly code objects (Tensile, hipBLASLt) have no DWARF. Their sites are attributed per
  instruction; `--by line` sums them into a single "no source line" row.

- The simulator is functional, not timed. Its numbers are counts (misses, executions, bytes),
  not time.
- For `l2-miss`, read the plugin's own caveats (rocjitsu `docs/plugins.md`). In particular, the
  modelled L2 must have the target's geometry: the MI210 config sets
  `cache_geometry_from_config`.
- Under hybrid dispatch (`workgroups_observed < workgroups`), `sum` metrics cover only the
  simulated sample. The kernel header in the report says so.
