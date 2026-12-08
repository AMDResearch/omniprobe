# Dossier: ft_sim-import

## Metadata

- Workflow ID: ft_sim-import
- Workflow Type: feature
- Lifecycle State: active
- Owner / Current Executor: claude (Omniprobe-side worker of the rocjitsu prototype), supervised
- Intended Write Scope:
- Dependencies On Other Active Workflows: none (rf_lazy-kerneldb-loading is suspended; this packet touches kerneldb's public API additively, not src/interceptor.cc)
- Base Commit: 378fb861a87b7520e1c6908fd01ad6ccdbe7ebbd

```write-scope
tools/sim_import/
tests/sim_import/
tests/test_sim_import.sh
tests/test_sim_import_api.py
tests/run_all_tests.sh
omniprobe/api/
CMakeLists.txt
docs/simulator-results-envelope.md
docs/sim-import.md
docs/rocjitsu-workflows.md          # amended 2026-12-08 — supervisor: user-facing walkthrough per use case
omniprobe/omniprobe                 # amended 2026-12-09 — AC-10: --simulator rocjitsu in the CLI
tests/test_simulator.py             # amended 2026-12-09 — AC-10
external/kerneldb
```

## Objective

A standalone, GPU-free importer `omniprobe-sim-import` that reads per-PC JSONL written by rocjitsu
plugins, attributes every PC to its ISA instruction (kernelDB) and, where DWARF exists, its source
line, and writes an Omniprobe-style text report and a JSON document; plus
`Omniprobe.import_simulation()` in the Python API for IntelliKit.

## Background / Context

Prototype step 1 of "rocjitsu as a data source for Omniprobe" (research consolidation,
`rjop/research/report.md` §3.3). rocjitsu runs the uninstrumented application; Omniprobe never runs
under the simulator. Input format: `docs/simulator-results-envelope.md` (envelope 1) plus adapters
for pre-envelope schemas (`rocjitsu.l2_miss.v1`, `memory_behavior.v1`, `precision.v1`).
kerneldb (branch rvanoo/rocjitsu-sim-import) gained an agent-free constructor (c771f84) and
TMPDIR-honouring temp files (637544f).

## Contract

- The importer never calls hsa_init or opens /dev/kfd.
- PC-native: a site whose code object has no DWARF is still reported with PC, instruction and
  disassembly; source location is optional.
- Nothing is dropped silently: every site is either attributed or counted under `unattributed`
  with a reason; code-object images that match no file, or several, are reported as such.
- `pc - code_load_bias` is the ELF virtual address; the importer owns that subtraction.

## Acceptance Criteria

- **AC-1**: `omniprobe-sim-import` is built by the default build and installed to `omniprobe/bin/`.
- **AC-2**: `tests/test_sim_import.sh` passes without a GPU: it imports the committed l2-miss
  fixture against the committed code object and checks a known PC's instruction and source line,
  totals, unattributed counts, and the JSON schema name.
- **AC-3**: the same suite imports a synthetic envelope-1 fixture (a plugin the importer has no
  code for) and checks header-declared aggregation (`sum` and `max`) and the derived per-line rollup.
- **AC-4**: the importer opens no `/dev/kfd` (strace check in the suite; reported WEAK if strace
  is unavailable).
- **AC-5**: `tests/test_sim_import_api.py` passes: `Omniprobe.import_simulation()` returns a typed
  result for the fixture (needs the built tool; skips cleanly otherwise).
- **AC-6**: the suite is registered in `tests/run_all_tests.sh` as GPU-free (text presence: WEAK).
- **AC-7**: the envelope spec and a usage page exist (text presence: WEAK).
- **AC-8**: writes stay inside the write-scope block.
- **AC-9** (added 2026-12-08, supervisor ruling on gate 1): with `--omniprobe-json`, each source line
  carries Omniprobe's `cache_lines_used` and `reuse_captured = 1 - misses/lines_used` (per dispatch),
  checked in `tests/test_sim_import.sh` against real MemoryAnalysis output of the fixture app.
- **AC-10** (added 2026-12-09, supervisor: one-command integration): `omniprobe --simulator rocjitsu
  --sim-plugins ... -- app` generates the config from the MI210 kmd config, runs the application once
  per plugin in local mode with the simulated device selected, imports, and reports; refuses timing,
  occupancy and l2-miss under hybrid dispatch. GPU-free tests in `tests/test_simulator.py`; an
  end-to-end run in `tests/test_sim_import.sh` when a rocjitsu build is given (else SKIP).

## Failure Policy

Stop and report to the supervisor if kernelDB cannot attribute a fixture PC that the reference
script (`rocjitsu-l2-report.py`) symbolizes, rather than adding a second symbolizer.

## Scope

New `tools/sim_import/` (C++17/20, links kernelDB64 and nlohmann_json), CMake wiring, Python API
method and result dataclasses, tests and fixtures, docs.

## Non-Goals

- Changing rocjitsu (the rocjitsu worker implements envelope-1 plugins).
- Running Omniprobe's runtime under the simulator; replaying silicon traces.
- Gates 1/2 themselves (experiments; their results are recorded in artifacts.md only).

## Constraints and Assumptions

- nlohmann_json 3.x via find_package (Ubuntu nlohmann-json3-dev); the tool is skipped with a
  message when it is missing.
- Fixtures must be small (a single test kernel's code object), committed, and independent of the
  host compiler, so the test never needs a GPU or a rebuild-identical binary.

## Dependencies

kerneldb rvanoo/rocjitsu-sim-import (c771f84, 637544f).

## Plan Of Record

1. Envelope spec (docs/simulator-results-envelope.md).
2. Reader with schema registry and adapters -> normalized dispatches.
3. Code-object matching (executable PT_LOAD bytes) and kernelDB-based PC index.
4. Aggregation (per kernel, per (pc, kind), per source line; l2-miss sharing groups).
5. Text and JSON output; CLI.
6. Fixtures (simple test kernel under rocjitsu l2-miss; synthetic envelope-1 file) and test suite.
7. Python API method + unittest.
8. Usage doc.

## Verification Strategy

| AC | Check |
|---|---|
| AC-1 | file exists in `$BUILD_DIR/tools/sim_import/omniprobe-sim-import` and in install manifest |
| AC-2, AC-3, AC-4 | `tests/test_sim_import.sh` exit status (per-check lines inside) |
| AC-5 | `python3 -m unittest tests/test_sim_import_api.py` exit status |
| AC-6, AC-7 | grep (text presence only, WEAK) |
| AC-8 | `ac_check_write_scope` |
| AC-9 | `tests/test_sim_import.sh` [AC-9] lines |
| AC-10 | `tests/test_sim_import.sh` [AC-10] lines (the end-to-end one SKIPs without rocjitsu) |

## References

- `docs/simulator-results-envelope.md`
- rocjitsu `scripts/rocjitsu-l2-report.py` (reference symbolization, ambiguity rules)

## Open Questions
