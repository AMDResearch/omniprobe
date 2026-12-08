# Run-Log

### 2026-12-08 20:30

- **Actor**: claude (Omniprobe-side worker)
- **Planned step**: open the packet after the supervisor approved the importer design
- **Action taken**: created dossier, acceptance.sh, handoff, artifacts; placed directly in active/ (design approved by the supervisor acting for Rene); base commit stamped 378fb86
- **Result**: success
- **Files touched**: this packet; docs/simulator-results-envelope.md
- **Verification run**: acceptance.sh (expected to fail: nothing built yet)
- **Criteria impact**: none yet
- **Blocker or risk**: none

### 2026-12-08 21:00

- **Actor**: claude (Omniprobe-side worker)
- **Planned step**: implement the importer, fixtures, tests, Python API, docs
- **Action taken**: tools/sim_import (reader with schema registry and adapters, code-object matcher, kernelDB PC index, aggregation, text/JSON); fixtures from tests/sim_import/fixture_app.cpp under rocjitsu f3de42881b l2-miss; tests/test_sim_import.sh (18 checks) + test_sim_import_api.py; Omniprobe.import_simulation(); docs/sim-import.md
- **Result**: success; acceptance 6 PASS, 2 WEAK (text-presence checks), 0 FAIL with BUILD_DIR=scratch build
- **Files touched**: tools/sim_import/*, tests/sim_import/*, tests/test_sim_import*.{sh,py}, tests/run_all_tests.sh, omniprobe/api/*, CMakeLists.txt, docs/sim-import.md
- **Verification run**: acceptance.sh; importer on Pennant sedovsmall and sedovflat (cstop 200, 892 dispatches, 3.7 s) reproduces rocjitsu-l2-report.py's rows (e.g. gpuMain4 0x14b010 -> HydroGPU.cc:721)
- **Criteria impact**: AC-1..AC-5, AC-8 pass; AC-6, AC-7 weak by construction
- **Blocker or risk**: rocjitsu l2-miss writes code_target "unknown" on gfx90a; the importer falls back to the image's ELF e_flags

### 2026-12-08 21:40

- **Actor**: claude (Omniprobe-side worker) + review subagent
- **Planned step**: correctness review of the importer and the kerneldb changes
- **Action taken**: review found 12 issues; fixed the high/medium ones: kernelDB blocks skip branches and operand-less instructions and leave instruction_t uninitialised without DWARF (crash on stripped code objects) -> kerneldb f2568a7 adds an address index of every instruction and default member values; overflow-safe ELF bounds; no_target reason; late-before-dispatch merge; strict parsing; histogram padding; memory_behavior.v1 mean handling (spec amended); Python lookup order; CCOB shell quoting
- **Result**: success; tests/test_sim_import.sh 22/22; acceptance 6 PASS 2 WEAK; Omniprobe MemoryAnalysis sanity output unchanged
- **Files touched**: tools/sim_import/*, external/kerneldb (f2568a7), docs/*, omniprobe/api/omniprobe.py, tests/test_sim_import.sh
- **Verification run**: test suite, acceptance.sh, MI210 sanity run (GPUs 2,3)
- **Criteria impact**: none changed
- **Blocker or risk**: not fixed (low): temp dir survives a crash/signal; kernelDB index is built for the first target seen per candidate file

### 2026-12-08 22:15

- **Actor**: claude (Omniprobe-side worker)
- **Planned step**: gates 1 and 2 on Pennant sedovflat (cstop 200)
- **Action taken**: rocjitsu l2-miss at budgets default/32/16/4 and Omniprobe MemoryAnalysis on MI210 (GPUs 2,3); imported with omniprobe-sim-import; compared with gates.py
- **Result**: see artifacts.md (gate 2: same top-5 set at every budget; gate 1: novelty vs excess_cache_lines yes, vs cache_lines_used partial)
- **Files touched**: artifacts.md, gates.py (this packet)
- **Verification run**: gates.py outputs
- **Criteria impact**: none (gates are not acceptance criteria)
- **Blocker or risk**: none

### 2026-12-08 21:45

- **Actor**: claude (Omniprobe-side worker)
- **Planned step**: supervisor turn 4: comparison column, gate 3 preparation, new-format outputs
- **Action taken**: --omniprobe-json (AC-9, real fixture); gate 0 on MI210 (TCC_MISS within 0-1.1% of the simulator for gpuMain2/3/4, 7% for gpuMain5); gate 3: no lost reuse on sedovflat, footprint change in a scratch Pennant (derive mapsp2/mapss3/mapss4), bit-identical on 4 decks; TCC_MISS -13.64%/-9.29% exactly as rocjitsu predicted; kernel time -1.7%/-6.8%; energy unresolved; real pc_profile/reuse_distance/memory_behavior.v2/precision.v2 output (rocjitsu 3f89c95) imports unchanged (fixtures + tests)
- **Result**: success; test_sim_import.sh 32/32; acceptance 7 PASS 2 WEAK
- **Files touched**: tools/sim_import/*, omniprobe/api/*, tests/*, docs/*, this packet (artifacts, patch, scripts)
- **Verification run**: test suite, acceptance.sh, rocprofv3 PMC and kernel-trace runs on GPU 2
- **Criteria impact**: AC-9 added and passing
- **Blocker or risk**: exclusive GPU lock for the long energy runs starved by the other worker's back-to-back shared holders

### 2026-12-08 22:15

- **Actor**: claude (Omniprobe-side worker)
- **Planned step**: act on the rocjitsu worker's importer-gaps report (scratch/rj/demo/importer-gaps.md)
- **Action taken**: kerneldb fbf98e7: kernels by function address (Tensile local labels and an alias at the kernel entry split kernels and lost instructions); importer: no-source-line rollup in --by line and JSON; assembly fixture; docs on blit kernels and assembly code objects
- **Result**: rocBLAS SGEMM / hipBLASLt HGEMM GEMM kernels fully attributed (pc-profile, memory-behavior, precision); remaining unattributed are runtime blit kernels (no_match) and "?" dispatches (no_code_identity); test suite 34/34; Omniprobe MemoryAnalysis output unchanged (simple test and Pennant sedovsmall JSON)
- **Files touched**: external/kerneldb (fbf98e7), tools/sim_import/report.cc, tests/*, docs/sim-import.md
- **Verification run**: test_sim_import.sh, acceptance.sh, MI210 sanity
- **Criteria impact**: none
- **Blocker or risk**: kerneldb lazy single-kernel path (--disassemble-symbols) still stops at the first label for assembly kernels; not used by the importer

### 2026-12-08 22:30

- **Actor**: claude (Omniprobe-side worker)
- **Planned step**: supervisor turn 5 (CPU only): kernelDB lazy path for assembly kernels; user walkthrough; gate commands
- **Action taken**: kerneldb 0f2408a (lazy loads disassemble the function's address range, function starts cached, kernelDB(target), test/kdb_offline_test); docs/rocjitsu-workflows.md (U1-U5 recipes with real output, do-not-use list); exact gate commands and scripts in artifacts.md
- **Result**: kdb_offline_test passes eager and lazy (lazy failed before the fix); kernelDB lazy output for 1058 kernels (Pennant + 4 Omniprobe test binaries) identical to fbf98e7 at the same speed (165 s); test_sim_import.sh 35/35; acceptance 7 PASS 2 WEAK. Omniprobe GPU runs not repeated (no GPU this turn): the offline kernelDB dump is the equivalence check
- **Files touched**: external/kerneldb, tests/test_sim_import.sh, docs/rocjitsu-workflows.md, docs/sim-import.md, this packet
- **Verification run**: as above
- **Criteria impact**: none; scope amended (docs/rocjitsu-workflows.md)
- **Blocker or risk**: kernelDB class layout changed (new members): consumers must rebuild with it (Omniprobe builds it in-tree)

### 2026-12-08 23:00

- **Actor**: claude (Omniprobe-side worker)
- **Planned step**: supervisor turn 6 (exclusive GPU window): gate-3 energy; Omniprobe GPU regression on kerneldb 0f2408a; importer items
- **Action taken**: 2 exclusive batches (16 long + 5 init-only runs per variant); MemoryAnalysis simple test and Pennant sedovsmall JSON; importer: empty histograms, runtime_blit_kernel label/reason, processor-only code-object labels
- **Result**: hydro-phase energy -2.8% (IQRs disjoint, 2 outliers), hydro time -3.2%, power constant ~41 W; Omniprobe output identical; test_sim_import.sh 38/38
- **Files touched**: tools/sim_import/*, tests/test_sim_import.sh, docs/*, omniprobe/api/*, this packet
- **Verification run**: as above
- **Criteria impact**: none
- **Blocker or risk**: none

### 2026-12-09 00:30

- **Actor**: claude (Omniprobe-side worker), node radha5
- **Planned step**: supervisor turn 7: one-command integration (omniprobe --simulator rocjitsu), tests, U4 doc example
- **Action taken**: omniprobe/api/simulator.py (locate rocjitsu and config, refusals, per-plugin config and run, local mode with ROCR_VISIBLE_DEVICES=0, JSONL collection with a stderr fallback), CLI group "Simulator (rocjitsu)" in omniprobe/omniprobe, Omniprobe.simulate(); importer accepts code_load_bias 0 with a co_hash (inverted hybrid); docs lead with the one-command path; U4 with rocSOLVER getf2_npvt_small_kernel<20,float> produced by the new command
- **Result**: tests/test_simulator.py 15 GPU-free tests; test_sim_import.sh 41/41 with ROCJITSU set (end-to-end l2-miss + pc-profile on fixture_app, run with ROCR_VISIBLE_DEVICES=2,3 in the caller's environment); test_python_api / test_run_status_api OK; instrumented MemoryAnalysis output unchanged; acceptance 8 PASS 2 WEAK
- **Files touched**: omniprobe/omniprobe, omniprobe/api/*, tools/sim_import/reader.cc, tests/test_simulator.py, tests/test_sim_import*.{sh,py}, docs/*, this packet (scope amended: omniprobe/omniprobe, tests/test_simulator.py)
- **Verification run**: as above
- **Criteria impact**: AC-10 added and passing
- **Blocker or risk**: rocjitsu's file sink needs an existing directory (front end creates it); hybrid dispatch is refused for extensive plugins and not driven for the others

### 2026-12-09 01:00

- **Actor**: claude (Omniprobe-side worker), radha5
- **Planned step**: supervisor turn 8: hybrid dispatch in the simulator mode; session wrap-up
- **Action taken**: --sim-hybrid K / --sim-hybrid-kernel SYMBOL (forward hybrid, prefix policy, redundant grid, gfx90a target ids), hardware agent launched through a wrapper that restores the caller's ROCR_VISIBLE_DEVICES (the application keeps the simulated device 0); refusal kept for l2-miss/reuse-distance; Omniprobe.simulate(hybrid=, hybrid_kernel=); docs "U2 at scale"
- **Result**: rocBLAS SGEMM 1024^3 beta=0, K=4, pc-profile, ROCR_VISIBLE_DEVICES=2: hash c5268ef18ff11ea3 == native, Tensile kernel workgroups 512 / observed 4, 500 sites all attributed, 11 s; with ROCR_VISIBLE_DEVICES=7 the hardware half fails (rocjitsu faults the grid, exit 1), which shows the agent honours the caller's value; test_simulator.py 17/17; test_sim_import.sh 42/42 with the GPU hybrid check enabled, 40/40 + 2 SKIP without rocjitsu
- **Files touched**: omniprobe/api/simulator.py, omniprobe/api/omniprobe.py, omniprobe/omniprobe, tests/test_simulator.py, tests/test_sim_import.sh, docs/rocjitsu-workflows.md
- **Verification run**: as above
- **Criteria impact**: AC-10 extended (hybrid)
- **Blocker or risk**: kernel selection is an exact mangled symbol (rocjitsu's matching); one split kernel per run
