# Run log: ft_structured-run-status

- 2026-12-07 opdiag: survey (IntelliKit text matchers, message sources), design A approved.
  Submodules initialised from GitHub. Baseline fb26461 built in /tmp/opdiag/build (gfx90a).
- 2026-12-07 opdiag: tests first. tests/test_run_status.sh (suite 30) on fb26461: AC-1 (control)
  passes, the other 14 checks fail ("no status file"). Implemented run_status.{h,cc}, interceptor
  and handler-error records, launcher records → 2136f83; 15/15 pass. kerneldb_failed was first
  written per dispatch (every dispatch retries the scan); now once per code object.
- 2026-12-07 opdiag: Python API. tests/test_run_status_api.py (18) against fb26461's
  omniprobe/api: 2 failures + 16 errors; the 3 new e2e checks in test_python_api_e2e.sh fail with
  AttributeError/ImportError (run with cwd in the old tree: cwd is first on sys.path, so running
  from the worktree silently imported the new API). Implemented RunStatus/OmniprobeRunError +
  docs/run-status.md → 17b60b1; unit 18/18 + 18/18, e2e 12/12.
- 2026-12-07 opdiag: broader run, gfx90a GPU 0, flock -s, suite 20 excluded, build
  /tmp/opdiag/build. First attempt failed from suite 2 on: /work1/amd fileset full (0 blocks);
  suite 15 had just written an 806 MB trace.jsonl into tests/test_output. Moved test_output to
  /tmp and symlinked it. Rerun: 24 pass, 3 skip (3-5: no instrumented rocBLAS/hipBLASLt env),
  3 env failures (filter chain needs OMNIPROBE_ROOT; build lacked -DTRITON_LLVM). After adding
  TRITON_LLVM and OMNIPROBE_ROOT: filter chain 5/5, Triton 6/6, Python host 6/6, module-load 3/3.
  acceptance.sh: 10 pass, 1 weak (docs text), 0 fail.
- 2026-12-07 opdiag: independent review fixes (no blockers found). New suite-30 checks AC-12 on
  the a341f3e build: unwritable status file (warning on stdout), non-UTF-8 field (file not UTF-8),
  stderr/status kerneldb count (2 vs 1), argparse usage error (no launcher_error) fail; escaping
  round trip and 8x48 concurrency pass (coverage). New unit tests: 4 of 8 error on a341f3e (non-UTF-8 x2,
  wrong-typed fields, from_records raising). After the fix: suite 30 21/21, unit 26/26 + 18/18,
  Python API e2e 12/12, module-load 3/3, robustness 9, dispatch selection 25, handler 27,
  PythonHandler 10, exit status 7, kernel filter semantics 2.
