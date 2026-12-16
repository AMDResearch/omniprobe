# Run Log — bf_rocm-path-cmake

### 2026-12-16

- Baseline at 7777ec9 (gfx90a node, bare metal; `/opt/rocm` there holds only a TheRock
  `core-10.2` directory, so every layout below is simulated with `unshare -rm`):
  split + env `ROCM_PATH=/opt/rocm-7.2.0`: build fails, `amd_hip_runtime.h:206:53: error: unused
  parameter 'kernel' [-Werror,-Wunused-parameter]` from `/opt/rocm/include`; `ROCM_ROOT_DIR`,
  HSA, comgr, hip_DIR, rocprofiler-sdk_DIR all `/opt/rocm`. Split + `-DROCM_PATH` only: configure
  fails, log `ROCM_PATH: /opt/rocm` (ignored), hipcc and HIP compiler NOTFOUND. Split + hsakmt-less
  symlink copy of 7.2.0 as `ROCM_PATH`: fails as the first. Classic (7.2.0 at `/opt/rocm`, no
  `ROCM_PATH`): builds, everything `/opt/rocm`.
- Audit (subagent, spot-checked): see dossier § Background for the discovery paths, including
  the submodules' env.cmake copies and kerneldb's `$ENV{ROCM_PATH}` block.
- Fix 60b70ec. Same four scenarios: split/env, split/-D, split/farm build with 0 references to
  `/opt/rocm/` or 7.1.0 (cache, compiler files, compile_commands, flags.make, link.txt,
  installed RUNPATHs). Classic: resolved locations identical to the unfixed build except
  `CMAKE_HIP_COMPILER` spelled `/opt/rocm/llvm/bin/clang++` (symlink to `lib/llvm`) and
  `ROCM_PATH` now a cache entry.
- `acceptance.sh` (packet): fixed tree (9f83980's parent 60b70ec) 6/6 PASS, with `PYBIN` set
  for AC-6: `omniprobe -i -a MemoryAnalysis` exit 0, L2 cache-line report present,
  `libamd_comgr`, `libamdhip64`, `libhsa-runtime64`, `librocprofiler-sdk` all loaded from
  `/opt/rocm-7.2.0` while `/opt/rocm` was 7.1.0. Unfixed 7777ec9 (scratch copy): AC-1/2/3/5/6
  FAIL as the dossier predicts, AC-4 PASS (regression guard).
- Node's own layout (shell `ROCM_PATH` = TheRock core-10.2, `-DROCM_PATH=/opt/rocm-7.2.0`):
  configure warns naming both paths; 0 core-10.2 references in cache, compile_commands, HIP
  compiler file.
- IntelliKit #217's hook flags (`-DHSA_RUNTIME_INC/-DHSA_RUNTIME_LIB/-DHSA_KMT_LIB` pinned to
  ROCM_PATH, plus env and `-DROCM_PATH`) on the fixed tree, split layout: builds, 0 foreign
  references. So the hook works unchanged at a new pin; its pins become redundant.
- AC-7, node's own layout, `build/` configured with `ROCM_PATH=/opt/rocm-7.2.0` (env and PATH
  overridden per command; the shell's module env names TheRock core-10.2), Triton 3.9.0 plugins,
  tests on: `run_all_tests.sh` minus suite 20 (scratch copy of the runner): 29 run, 27 passed,
  2 failed (4, 5), then 3-5 re-run 5/5 each; `run_module_load_tests.sh` exit 0.
  The two failures were mine: I rebuilt the gitignored rocBLAS/hipBLASLt drivers in a shell
  whose `ROCM_PATH` was core-10.2, and hipcc (7.2.0's) then linked with a DT_RPATH listing
  core-10.2 directories. DT_RPATH beats `LD_LIBRARY_PATH`, so the uninstrumented
  `/opt/rocm-7.2.0/lib/librocblas.so.5` was loaded ("No instrumented alternative found").
  Rebuilt in a 7.2.0 environment: RUNPATH `/opt/rocm-7.2.0/lib`, suites 3-5 pass.
  A first suite attempt was stopped early for the same kind of reason: the module env's
  `LD_LIBRARY_PATH` holds `/opt/rocm/core-10.2/lib`, which beats RUNPATH, so test processes
  loaded core-10.2's HIP and HSA; the suite env now strips `/opt/rocm*` from it.

### 2026-12-16 — completion

- **Actor**: opcm worker
- **Planned step**: Workflow completion
- **Action taken**: `acceptance.sh` on d121ed0 (with `PYBIN`): 6/6 PASS, `failed: 0`. AC-7
  verified as above. Workflow marked done.
- **Result**: success
- **Files touched**: dossier.md, handoff.md, run-log.md, artifacts.md, active-workflows.md, current-focus.md
- **Verification**: AC-1..AC-6 by `acceptance.sh` (5 of them FAIL on 7777ec9); AC-7 by the suite.
- **Criteria impact**: All criteria met
- **Blocker / Risk**: none

### 2026-12-16 — addendum (supervisor review)

- 96e1acc: hipcc-on-PATH fallback. `acceptance.sh` gains AC-8 (split and empty layouts; the
  `empty` layout mounts a tmpfs over `/opt/rocm`). Working tree: AC-1..AC-6, AC-8 all PASS.
  60b70ec snapshot: AC-8 split FAIL (48 `/opt/rocm/bin`, 49 `/opt/rocm/include`, 76
  `/opt/rocm/lib`, 17 `/opt/rocm/llvm` references; no source line), AC-8 empty FAIL
  (`CMakeLists.txt:36` FATAL_ERROR); the rest PASS. 7777ec9 snapshot: AC-8 split FAIL
  (`-Werror` in `/opt/rocm/include/hip`), empty FAIL (`env.cmake:167`, HSA not found);
  configure-only with `-DCMAKE_PREFIX_PATH=/opt/rocm-7.2.0` also fails (`llvm-config` not found
  at `/opt/rocm/llvm`).
- Only the selection block changed (plus the FATAL_ERROR text), so the full suite was not re-run.
- IntelliKit, scratch clone in /tmp (origin/main 69fb9cd, PR #217 head 902ada1 fetched into the
  scratch clone only). The hook's `_build_omniprobe` was run unchanged by a driver that only
  overrides `OMNIPROBE_COMMIT` to 96e1acc; cache pre-seeded with a clone of this branch.
  Builds (`unshare -rm`, `env -i`): origin/main hook split OK (33 s), PR #217 hook split OK
  (34 s), origin/main hook classic OK (34 s). Log: `ROCM_PATH=<rocm>, from -DROCM_PATH`.
- Foreign-ROCm counts (split: `/opt/rocm/` or 7.1.0; classic: any versioned ROCm or core-10.2),
  identical for both hooks in split: compile_commands 0 (101 own), 11 link.txt 0 (26 own),
  flags.make 0 (35 own), CMakeCache 0 (20 own), RUNPATH of 8 ELF files 0 (8 own). Classic: all
  0 foreign.
- `pytest omniprobe/tests/integration` (origin/main): split 65 passed, 1 skipped; classic 65
  passed, 1 skipped (skip: `test_unset_rocm_path_still_reports` needs `/opt/rocm` without
  llvm-objdump); empty `/opt/rocm` 66 passed. ik217 measured 64 passed, 1 failed for PR #217
  alone in split (`test_check`: Omniprobe's ROCm `/opt/rocm` != hipcc's).
- SYSTEM includes (question 3), measured: `${ROCM_PATH}/include` is in hipcc's
  `CMAKE_CXX_IMPLICIT_INCLUDE_DIRECTORIES`, so CMake drops the explicit
  `-I${ROCM_ROOT_DIR}/include` once ROCM_ROOT_DIR == ROCM_PATH; the headers are then reached
  through clang's own `-idirafter <rocm>/include`, which is a system directory (test: a header
  with an unused parameter under `-Wall -Wextra -Werror` passes via `-idirafter` and `-isystem`,
  fails via `-I`). Remaining non-system ROCm dirs in `-Werror` targets: `-I<rocm>/include/hsa`
  (kerneldb, which includes `<hsa.h>` through `kernelDB.h`; dh_comms; stresstest; heatmap),
  `-I<rocm>/llvm/include` (one kerneldb TU), `-I<rocm>/lib/..`. kerneldb and dh_comms built
  with 0 warnings against core-10.2's own compiler and headers; kerneldb, dh_comms, stresstest
  and example_heatmap with 0 ROCm warnings against 7.1.0. Omniprobe's own sources do not build
  against core-10.2 (`rocprofiler/rocprofiler.h` missing, besides the known LLVM drift).
