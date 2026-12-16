# Artifacts — bf_rocm-path-cmake

2026-12-16, gfx90a (MI210, bare metal), ROCm 7.2.0 target, 7.1.0 as the other ROCm.

- `acceptance.sh` (this directory): fix 6/6 PASS. Unfixed 7777ec9: AC-1/2/3/5/6 FAIL, AC-4
  PASS (regression guard by design). No JUDGE or WEAK criteria.
- AC-6 is GPU and needs `PYBIN` (a python3 with pyfiglet); without it the script prints SKIP
  for AC-6 and does not count it.
- AC-7: full suite minus suite 20, 29 suites pass (3-5 after rebuilding their drivers in a clean
  7.2.0 environment, see run-log), module-load tests pass.
- How layouts were simulated: `unshare -rm` (unprivileged user + mount namespace) bind-mounts
  another ROCm over `/opt/rocm` for the commands inside it only; builds run under `env -i`.
