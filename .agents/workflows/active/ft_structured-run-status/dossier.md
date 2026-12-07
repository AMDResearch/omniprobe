# Dossier: ft_structured-run-status

## Metadata

- Workflow ID: ft_structured-run-status
- Workflow Type: feature
- Lifecycle State: active
- Owner / Current Executor: opdiag (worker), supervised
- Dependencies On Other Active Workflows: none
- Base Commit: fb26461 (branch `structured-diagnostics`)

```write-scope
src/run_status.cc
inc/run_status.h
src/interceptor.cc
inc/interceptor.h
src/utils.cc
src/CMakeLists.txt
omniprobe/omniprobe
omniprobe/api/
tests/
docs/
```

## Objective

Give Omniprobe a structured run status so that callers (IntelliKit PR #214, reviewer comment on
`omniprobe/tests/test_uninstrumented.py:98`) stop matching Omniprobe's log text. Approved by Rene
2026-12-07 as "design A".

## Design (approved)

- A caller sets `OMNIPROBE_STATUS_FILE=<path>`. The launcher truncates it and writes a `launcher`
  record; the interceptor (and every process that loads it) appends JSON lines, one `write(2)` per
  line with `O_APPEND`. Every record has `"v": 1`, `"event"`, `"pid"`.
- Records: `launcher`, `launcher_error {kind, message}`, `interceptor_loaded`,
  `handler_error {message}`, `kerneldb_failed {code_object, error, objdump, objdump_exists}`,
  `kernel_uninstrumented {kernel}` (first dispatch only), `interceptor_end {...summary}`.
- Absence of the file (or of a `launcher` record) means unknown — an Omniprobe without the channel.
- Python API: every result gets `status: RunStatus`; a non-zero exit raises
  `OmniprobeRunError(RuntimeError)` with `.returncode` and `.status`.

## Acceptance Criteria

Decided by `tests/test_run_status.sh` (named checks) and `tests/test_python_api.py`.

- AC-1 no env var: no file written, behaviour unchanged.
- AC-2 normal run: launcher, interceptor_loaded, interceptor_end records; valid JSON lines.
- AC-3 missing llvm-objdump (ROCM_PATH at a dir without it, launcher bypassed via --env-dump):
  kerneldb_failed with objdump_exists=false.
- AC-4 interceptor does not load: launcher record, no interceptor_loaded.
- AC-5 `-k` matching nothing: interceptor_end has kernel_filter, matched 0, excluded non-empty.
- AC-6 bad `-d`: launcher_error kind dispatch_spec; at runtime (LOGDUR_DISPATCHES) dispatch_spec_error.
- AC-7 PythonHandler errors: launcher_error kind python_handler; unusable module: handler_error.
- AC-8 concurrent writers (two instrumented processes in one run): every line valid JSON, two pids.
- AC-9 Python API: `status` on every result, `OmniprobeRunError`; unit tests + one e2e run.
- AC-10 each new check fails on fb26461; Python API, handler, module-load suites pass on gfx90a.
- AC-11 file format documented in docs/.

## Non-goals

- No IntelliKit change (a separate worker switches it over).
- No kerneldb change.
