# Simulator results envelope (`rocjitsu.<plugin>.vN`)

This is the JSONL format that `omniprobe-sim-import` reads. The rocjitsu GPU simulator's plugins
write it, and every plugin uses the same envelope: identity records, one `dispatch` record per
kernel dispatch, and per-PC `sites` inside each dispatch. Only the metrics in the sites differ
between plugins. The importer then attributes every site to its ISA instruction and, where
DWARF exists, to its source line. Kernels without debug information are still reported, by PC
and instruction.

Envelope version: **1**. The rules below are normative. "MUST" lines are checked by the
importer, which reports a violation as an error naming the line number.

## Lines and records

- UTF-8, one JSON object per line. Producers SHOULD flush after each record, so a run that dies
  still leaves every finished dispatch readable.
- Every record MUST carry `"schema": "rocjitsu.<plugin>.v<N>"` and `"record": "<type>"`.
  `<plugin>` is lowercase with underscores, for example `l2_miss` or `pc_profile`. `N` is the
  plugin's schema version (see [Versioning](#versioning)).
- One file holds one plugin's output. Record types are `plugin`, `code_object`, `dispatch`,
  `late` and `summary`. Any other record type is *context*, for example the `l2` cache geometry:
  the importer copies it into its output unchanged and does not interpret it.
- Addresses (`pc`, `code_load_bias`) are hex strings with a `0x` prefix, for example
  `"0x7f3a00149240"`, so that 64-bit values survive JSON parsers that use doubles.

## `plugin`: the header, first line, once

```json
{"schema":"rocjitsu.pc_profile.v1","record":"plugin","plugin":"pc_profile","envelope":1,
 "producer":{"tool":"rocjitsu","commit":"f3de42881b"},
 "config":{"cpu_thread_budget":24},
 "rank_by":"executions",
 "metrics":{
   "executions":   {"agg":"sum","unit":"wave instructions","desc":"times a wave executed this PC"},
   "active_lanes": {"agg":"sum","unit":"lanes","desc":"EXEC lanes set, summed over executions"},
   "max_vgpr_bank":{"agg":"max","unit":"","desc":"example of a non-additive metric"}}}
```

- `metrics` MUST declare every numeric site field, with an aggregation used across dispatches
  and across the PCs of one source line: `sum`, `max` or `min`.
- A metric value is a number, or an array of numbers for a histogram. An array is aggregated
  element by element, and its bucket edges go in the declaration as `"buckets":[...]`.
- **Do not emit ratios or means.** Emit the numerator and the denominator as two `sum` metrics
  (`lines_touched` and `lines_ideal`, not `coalescing_ratio`; `shadow_sum` and `shadow_samples`,
  not a mean). The importer derives ratios after aggregation. A ratio of sums is correct; a sum
  of ratios is not.
- `rank_by` names the metric that orders the report by default.
- `config` is free-form: the plugin settings that matter for reading the numbers.

## `code_object`: what code ran, once per distinct image

```json
{"schema":"...","record":"code_object","hash":"3d66aa720394ecf0","size":1150976,"bytes":"f0VMRgIBAUAA..."}
```

- `bytes` is the base64 of the *loaded image*: from the ELF header to the end of the furthest
  `PT_LOAD`, with each segment at its `p_vaddr`. It carries no debug sections. The importer
  matches the image to a code-object file that has DWARF (from `--binary` or `--co`) by comparing
  the executable segments byte for byte. Non-executable segments may differ, because
  `__constant__` data is written after load.
- `hash` is the 64-bit FNV-1a of `bytes` (before base64), as 16 lowercase hex digits.
- The record MUST appear before the first `dispatch` that names its hash.

## `dispatch`: one per dispatch, written when it completes

```json
{"schema":"rocjitsu.pc_profile.v1","record":"dispatch","dispatch_id":42,
 "kernel_name":"void gpuMain2<4>(double, double const*, ...)","kernel_symbol":"_Z8gpuMain2ILi4EEvdPKdPK15HIP_vector_typeIdLj2EES5_",
 "code_target":"gfx90a","code_load_bias":"0x7f3a00000000","co_hash":"3d66aa720394ecf0",
 "complete":true,"grid":[1048576,1,1],"workgroup":[256,1,1],"workgroups":4096,"workgroups_observed":4096,
 "sites":[{"pc":"0x7f3a00149240","kind":"store","executions":8100,"active_lanes":518400}]}
```

| Field | Type | Meaning |
|---|---|---|
| `dispatch_id` | uint | Unique within the file. |
| `kernel_name` | string | Demangled. |
| `kernel_symbol` | string | ELF symbol of the kernel function, without `.kd`. |
| `code_target` | string | Processor, with optional features: `gfx90a` or `gfx90a:sramecc+:xnack-`. |
| `code_load_bias` | hex string | Device address of the loaded ELF header. `pc - code_load_bias` is the ELF virtual address in the code object. |
| `co_hash` | hex string or null | The `code_object` this dispatch ran. |
| `complete` | bool | False if the process ended before the dispatch finished. |
| `grid`, `workgroup` | [3] uint | As launched. |
| `workgroups`, `workgroups_observed` | uint | Equal under full simulation. Under hybrid dispatch, `workgroups_observed` counts the simulated sample, and `sum` metrics then cover only that sample. |
| `sites` | array | Per-PC records, below. |

- A site MUST have `pc`. It MAY have `kind`, a string that splits one PC into several rows, such
  as `load`, `store` or `atomic`; it defaults to `""`. `(pc, kind)` MUST be unique within a
  dispatch.
- Other site fields are metrics declared in the header. A site MAY also carry string attributes
  that are constant for a PC (for example `mnemonic` or `route`). The importer keeps them, but
  the ISA it reports comes from the disassembly, not from these attributes.
- A dispatch MAY carry plugin-specific arrays that point into `sites` by index (for example
  `l2_miss`'s `pairs`). The importer passes through the ones it knows and ignores the rest.
- A producer that cannot tell where code was loaded MUST write `code_load_bias: "0x0"` and
  `co_hash: null`. The importer then reports those sites by absolute PC and counts them as
  unattributed, with the reason given.
- `code_load_bias: "0x0"` with a `co_hash` is valid: the image was loaded at address 0, so PCs are
  already ELF virtual addresses (rocjitsu's inverted hybrid execution does this).

`late` has the same shape as `dispatch` and holds events that arrived after the dispatch record
was written. The importer adds them to the dispatch with the same `dispatch_id`.

## `summary`: last line, at shutdown

```json
{"schema":"...","record":"summary","dispatch_records":139,"incomplete_dispatches":0,"late_events":0}
```

The summary is optional, since a process may not reach shutdown. If it is missing, the importer
says so in its report.

## Versioning

- Adding an optional field, a metric or a record type does **not** change `N`.
- Renaming or removing a field, or changing its meaning or unit, MUST increase `N`.
- The importer keeps a registry of the schemas it knows, keyed by `rocjitsu.<plugin>.v<N>`.
  Envelope-conforming schemas need no code: their header describes them. Schemas written before
  this envelope are read by adapters (below). An unknown schema without a `plugin` header is
  rejected with a message that names it.

## Schemas the importer reads

| Schema | Status | Notes |
|---|---|---|
| `rocjitsu.l2_miss.v1` | adapter | Pre-envelope: `id`→`dispatch_id`, `rows`→`sites`, no header (the adapter supplies the metric table). `pairs` give the sharing groups. |
| `rocjitsu.memory_behavior.v1`, `rocjitsu.precision.v1` | adapter | Pre-envelope: decimal `pc`, no `code_load_bias`/`co_hash`/`code_object`. Reported by absolute PC only, until a v2 carries identity. Ratios (`coalescing_ratio`, `lds_conflict_ratio`) are dropped, since they can be derived from the sums. Means (`shadow_instructions`, `shadow_arithmetic`) are turned into sums when `shadow_samples` is present, and dropped otherwise. |
| `rocjitsu.instruction_mix.v1` | rejected | Keyed by mnemonic, not by PC. |
| `rocjitsu.pc_profile.v1`, `rocjitsu.reuse_distance.v1`, `rocjitsu.memory_behavior.v2`, `rocjitsu.precision.v2` | generic | Written by rocjitsu `rjop/hybrid-l2` 3f89c95; checked against real output in `tests/test_sim_import.sh`. |
| any envelope-1 schema | generic | For example `l2_miss.v2`, `memory_behavior.v2`, `precision.v2`, `pc_profile.v1`, `reuse_distance.v1`. |
