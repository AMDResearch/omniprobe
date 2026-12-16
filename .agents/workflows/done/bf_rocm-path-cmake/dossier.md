# Dossier — bf_rocm-path-cmake

## Metadata

- Workflow ID: bf_rocm-path-cmake
- Workflow Type: bugfix
- Lifecycle State: done
- Owner / Current Executor: opcm worker (supervised run, 2026-12-16)
- Base Commit: 7777ec9 (branch `rvanoo/rocm-path-cmake`)

```write-scope
CMakeLists.txt
cmake_modules/env.cmake
docs/building-from-source.md
README.md
.agents/workflows/active/bf_rocm-path-cmake/
.agents/state/
```

## Objective

Omniprobe builds against exactly one ROCm, the one named by `ROCM_PATH` (`-DROCM_PATH`, else
the `ROCM_PATH` environment variable, else `/opt/rocm`), also on a machine whose `/opt/rocm` is
a different ROCm. No header, library, CMake package, compiler or RUNPATH entry comes from
another ROCm.

## Background

IntelliKit's eval hook builds Omniprobe at a pinned commit. On a runner whose `/opt/rocm` is a
different ROCm than `ROCM_PATH`, the build failed under `-Werror` in `stresstest` and
`example_heatmap` on the other ROCm's HIP headers (IntelliKit PR #217 works around it in the
hook by pinning three HSA cache entries). Reviewed and reproduced in the IntelliKit sidecar
(run ik217, 2026-12-15) with an unprivileged mount namespace that replaces `/opt/rocm`.

Mechanism at 7777ec9 [read]:
- `CMakeLists.txt:25` appends `/opt/rocm/lib/cmake` to `CMAKE_PREFIX_PATH`, and
  `cmake_modules/env.cmake:28` appends `/opt/rocm`: `find_package(hip)`, rocprofiler-sdk,
  `amd_comgr` and the unconstrained `find_file`/`find_library` calls resolve there.
- `ROCM_ROOT_DIR` is the parent of wherever `find_library(libhsakmt.a)` lands
  (`env.cmake:143-145`); it supplies `-I${ROCM_ROOT_DIR}/include` to src/, plugins/ and both
  submodules. `libhsakmt.a` is never linked; a ROCm without it falls through to `/opt/rocm`.
- `CMakeLists.txt:45-50` sets `ROCM_PATH` as a normal variable from the environment or
  `/opt/rocm`, so `-DROCM_PATH` is ignored. hipcc comes from `PATH`; the HIP compiler from
  CMake's `hipconfig` probe on `PATH`.
- Submodules: kerneldb (`external/kerneldb/CMakeLists.txt:40-49`, `test/CMakeLists.txt:30-36`)
  re-reads `$ENV{ROCM_PATH}`; dh_comms and kerneldb include their own copy of env.cmake, which
  derives `ROCM_ROOT_DIR` from the cached `HSA_KMT_LIB`.

Fix (no submodule changes): `ROCM_PATH` is a cache variable decided once before `project()`;
it is exported to the configure environment (kerneldb, hipconfig, clang's HIP detection read
it there), prepended to `CMAKE_PREFIX_PATH`, and names hipcc and the HIP compiler. env.cmake's
HSA and comgr finds search only `ROCM_PATH`, and `HSA_KMT_LIB` is set to
`${ROCM_PATH}/lib/libhsakmt.a`, which makes every copy of env.cmake derive
`ROCM_ROOT_DIR = ROCM_PATH`. Reconfiguring an existing build directory with a different
`ROCM_PATH` is a configure error rather than a silent mix of cached results.

## Acceptance Criteria

All checked by `acceptance.sh` (this directory). Layouts are simulated with `unshare -rm`
(unprivileged user+mount namespace): "split" bind-mounts a second ROCm (`OTHER`, default
`/opt/rocm-7.1.0`) over `/opt/rocm`; "classic" bind-mounts the target ROCm (`ROCM`, default
`/opt/rocm-7.2.0`) there. Each build runs in a clean environment (`env -i`). "No foreign
reference" means: no path under `/opt/rocm/` or `OTHER` in `CMakeCache.txt`, the compiler
description files, `compile_commands.json`, any `flags.make` or `link.txt`, or the RUNPATH of
any installed ELF file.

- **AC-1** (split, `ROCM_PATH=$ROCM` in the environment, `$ROCM/bin` on PATH): configure,
  build and install succeed, with no foreign reference. *Unfixed: the build fails
  (`-Werror,-Wunused-parameter` in `/opt/rocm/include/hip/...`).*
- **AC-2** (split, `-DROCM_PATH=$ROCM` only: no `ROCM_PATH` in the environment, no ROCm on
  PATH): same as AC-1. *Unfixed: configure fails; the log shows `ROCM_PATH: /opt/rocm`.*
- **AC-3** (split, `ROCM_PATH` = a symlink copy of `$ROCM` without `lib/libhsakmt.a`): same as
  AC-1. *Unfixed: the build fails as in AC-1 (`ROCM_ROOT_DIR` is `/opt/rocm`).*
- **AC-4** (classic, no `ROCM_PATH`, `/opt/rocm/bin` on PATH): builds; every resolved ROCm
  location is under `/opt/rocm` (no reference to `$ROCM`'s versioned path or `OTHER`).
  *Regression guard; also passes unfixed.*
- **AC-5** (AC-1's build directory reconfigured with `-DROCM_PATH=$OTHER`): configure fails
  with a message naming both paths. *Unfixed: `-DROCM_PATH` is ignored and configure succeeds.*
- **AC-6** (GPU, split, AC-1's install): `omniprobe -i -a MemoryAnalysis` on an instrumented
  test kernel exits 0 with a memory-analysis report, and the process loads `libamdhip64`,
  `libhsa-runtime64`, `libamd_comgr` and `librocprofiler-sdk` from `$ROCM` only (`LD_DEBUG`).
  *Unfixed: no build to run.*
- **AC-7**: on the node's own layout with the usual configuration (Triton plugins, tests on),
  `tests/run_all_tests.sh` passes except suite 20 (deliberately faults the GPU; excluded on
  this run's rules), and `tests/run_module_load_tests.sh` passes.

## Non-goals

- Run-time ROCm discovery (launcher `_rocm_candidates`, `src/run_status.cc`, kerneldb's
  `disassemble.cc`/`co_extract.cc` defaults). Already `ROCM_PATH`-first.
- Editing the submodules (their env.cmake copies and kerneldb's ROCM_PATH block are steered
  from the parent instead).
- `tests/library_filter_chain` (standalone project configured by its own test script).
- Building against TheRock core-10.2 (fails on LLVM API drift in the pass plugins, separate).

## Addendum 2026-12-16 — supervisor review of 60b70ec

Reopened in place (packet stays in `done/`; all criteria below are met). Requested by the
supervising agent after reading 60b70ec.

Change (96e1acc, `CMakeLists.txt` ROCm-selection block only): with neither `-DROCM_PATH` nor
`$ROCM_PATH`, use the ROCm of the first `hipcc` on `PATH` (symlinks resolved; accepted only if
`<root>/bin/hipcc` and `<root>/lib/cmake/hip/hip-config.cmake` exist), then `/opt/rocm`. The
configure log prints `ROCM_PATH=<root>, from <source>`. Mirrors IntelliKit's `_rocm_path()`.

- **AC-8** (no `ROCM_PATH`, no `-DROCM_PATH`, `$ROCM/bin` on PATH; `/opt/rocm` = `OTHER`
  ("split") or an empty tmpfs ("empty")): builds with no foreign reference and the log names
  the hipcc on PATH as the source. *60b70ec: split builds entirely against `/opt/rocm`
  (7.1.0), empty fails (FATAL_ERROR, no `/opt/rocm/bin/hipcc`). 7777ec9: split fails under
  `-Werror`, empty fails (HSA not found; with `-DCMAKE_PREFIX_PATH=$ROCM` it still fails, on
  `llvm-config` under `/opt/rocm/llvm`), so this case was never supported, not a regression of
  60b70ec.*
- **Evidence D-1** (IntelliKit integration, not a gating criterion): IntelliKit origin/main
  69fb9cd `pytest omniprobe/tests/integration` against Omniprobe 96e1acc built by the hook.
- **Evidence D-2**: the eval hook of origin/main and of PR #217 (902ada1), pin overridden to
  96e1acc, each builds in the split layout.
