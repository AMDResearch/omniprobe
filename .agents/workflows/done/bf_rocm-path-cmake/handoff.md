# Handoff

## Current Status

**Done 2026-12-16. All acceptance criteria met.** Fix 60b70ec (CMakeLists.txt,
cmake_modules/env.cmake), docs + packet 9f83980.

- Last Verified: 2026-12-16, `acceptance.sh` 6/6 on d121ed0; full suite minus 20 and
  module-load tests pass (run-log).
- Next Exact Step: N/A. Downstream: IntelliKit can bump `OMNIPROBE_COMMIT` past 60b70ec and
  drop PR #217's three `-DHSA_*` pins and its environment workaround; the hook's own
  `-DROCM_PATH` is now honoured. Its pins still work if kept (tested, run-log).
- Active Risks / Blockers: none. An existing build directory keeps its cached find results
  when upgraded across this commit; configure fresh.

## Addendum 2026-12-16

Supervisor review: hipcc-on-PATH fallback 96e1acc, AC-8, IntelliKit hook and integration
evidence (run-log). Done; acceptance.sh 0 failures on the working tree.

## Scope Amendments

None.
