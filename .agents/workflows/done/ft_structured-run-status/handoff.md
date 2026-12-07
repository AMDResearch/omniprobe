# Handoff: ft_structured-run-status

State: done (2026-12-07). Commits on `structured-diagnostics`: 2136f83 (C++ + launcher + suite 30),
17b60b1 (Python API + docs), 3ead9ff/a341f3e (state), 9975ca8 (independent-review fixes:
UTF-8, record validation, `usage` launcher errors, short writes, docs on NFS/truncation/fork).

For IntelliKit (separate worker): `from omniprobe.api import RunStatus, OmniprobeRunError,
KernelDBFailure, LauncherError`; `result.status`; `RunStatus.from_file(path)` for the CLI path
(set OMNIPROBE_STATUS_FILE yourself). Older Omniprobe: no `status` attribute / no
`OmniprobeRunError` in omniprobe.api; or `status.channel is False`. Format: docs/run-status.md.

Not done: suites 3-5 (need INSTRUMENTED_ROCBLAS_LIB_DIR / INSTRUMENTED_HIPBLASLT_LIB_DIR and the
hand-built drivers); suite 20 (never on purpose).
