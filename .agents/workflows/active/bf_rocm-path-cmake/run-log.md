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
