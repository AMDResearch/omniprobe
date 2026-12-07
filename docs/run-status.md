# Run status file (`OMNIPROBE_STATUS_FILE`)

A program that drives Omniprobe needs to know more than the exit status: whether the
interceptor loaded at all, whether kernelDB could run `llvm-objdump`, which kernels ran
without an instrumented clone, whether `-k` matched anything. Omniprobe prints all of
this to stderr for people; the status file says it for programs, so that they need not
match log text that may change.

Set `OMNIPROBE_STATUS_FILE` to a path, run `omniprobe` as usual, and read the file
afterwards. The [Python API](usage.md#python-api) does this for you: every result has a
`status` (a `RunStatus`), and a failed run raises `OmniprobeRunError`, which carries it too.

```bash
OMNIPROBE_STATUS_FILE=/tmp/run.status omniprobe -i -a MemoryAnalysis -- ./app
```

## Format

JSON lines: one JSON object per line. Every record has

| Field | Type | Meaning |
|-------|------|---------|
| `v` | int | Format version, `1` |
| `event` | string | Record type, below |
| `pid` | int | Process that wrote the record |

The launcher (`omniprobe`) truncates the file and writes the first record, so one run
gives one file. Every process that loads the interceptor (the application, and any
child process it starts with the same environment) appends its own records. Each record
is a single `write(2)` to a file opened with `O_APPEND`; on a local file system that
keeps records from several processes and threads whole and unmixed. That guarantee does
not extend to network file systems written from several nodes (NFS clients do not
append atomically): for a multi-node run, give each node's processes a node-local path
(e.g. under `/tmp`). Records of one process are in the order they happened; records of
different processes may interleave in any order. A record cut short (a full disk, a
killed writer) still ends its line, and readers skip it.

Strings are UTF-8. Paths and messages are passed through as bytes; a byte that is not
part of well-formed UTF-8 is written as U+FFFD.

**Use a new path for every run**, and do not share one between concurrent runs:

- The launcher truncates the file, so a second run, or an `omniprobe` started from inside
  the application (a nested run), erases the first one's records.
- With `OMNIPROBE_STATUS_FILE` exported but the application started *without* the
  launcher, nothing truncates the file: the interceptor appends to whatever earlier runs
  left there, and since there is no `launcher` record, readers report `channel` False.
- A child that the application `fork`s without `exec` inherits the interceptor's state
  and can write its own `interceptor_end` with counts that repeat the parent's (rare:
  HIP programs seldom fork after initializing the GPU).

If the file cannot be opened, the run is otherwise unchanged; the launcher prints one
`omniprobe: WARNING: cannot write OMNIPROBE_STATUS_FILE ...` on stderr.

## Record types

| `event` | Written by | When | Fields |
|---------|------------|------|--------|
| `launcher` | launcher | first, before the arguments are checked | — |
| `launcher_error` | launcher | a configuration error found before the application starts | `kind`, `message` |
| `interceptor_loaded` | interceptor | when a process loads the interceptor | — |
| `handler_error` | interceptor | a handler plugin cannot be used (the run then ends with exit 1) | `message` |
| `kerneldb_failed` | interceptor | the first time kernelDB fails on a code object | `code_object`, `error`, `objdump`, `objdump_exists` |
| `kernel_uninstrumented` | interceptor | the first dispatch of a kernel that has no instrumented clone | `kernel` |
| `interceptor_end` | interceptor | at exit, with the end-of-run summary | see below |

`launcher_error.kind` is one of

| `kind` | Cause |
|--------|-------|
| `no_rocm` | An instrumented run, and no ROCm with `llvm/bin/llvm-objdump` was found |
| `python_handler` | `-a PythonHandler` with `OMNIPROBE_PYTHON_HANDLER` unset, or naming a `.py` file that does not exist |
| `dispatch_spec` | A malformed `-d` (exit status 2) |
| `usage` | Any other command-line error argparse rejects (exit status 2) |
| `analyzer` | An unknown analyzer name, or a handler plugin that does not exist |
| `config` | Another launcher configuration error (analyzer configuration files, Triton/HIP configuration, instrumentation scope) |

`message` is the text printed after `omniprobe: ERROR:`. For `dispatch_spec` it is the
validator's message, `invalid dispatch spec '<spec>': <reason>`; for `usage`, argparse's
message (printed after `omniprobe: error:`). A `PythonHandler` module that exists but cannot be used is found
by the interceptor and reported as `handler_error`.

`kerneldb_failed`: `code_object` is the file kernelDB read, `error` its error message,
`objdump` the `llvm-objdump` kernelDB runs (`$ROCM_PATH/llvm/bin/llvm-objdump`, else
`/opt/rocm/llvm/bin/llvm-objdump`), and `objdump_exists` whether that file exists and is
executable. `objdump_exists: false` means a ROCm tool is missing: an environment
problem, not a build problem. The kernels of that code object still run, instrumented,
but without source attribution.

`kernel_uninstrumented.kernel` is the kernel's name as in the analysis output (e.g.
`plain_kernel(int*) [clone .kd]`). The HIP runtime's own helper kernels
(`__amd_rocclr_*`) are never instrumented and are not reported.

`interceptor_end` fields:

| Field | Type | Meaning |
|-------|------|---------|
| `uninstrumented` | object | kernel → dispatches that ran without an instrumented clone |
| `kernel_filter` | string or null | the `-k` regex; null without `-k` |
| `kernel_filter_matched` | int | instrumented dispatches the filter let through |
| `kernel_filter_excluded` | object | kernel → instrumented dispatches the filter turned away |
| `kerneldb_failures` | int | code objects kernelDB failed on |
| `dispatch_spec_error` | string or null | `LOGDUR_DISPATCHES` was malformed (set without the launcher); nothing was instrumented |

`-k` matched nothing when `kernel_filter` is not null, `kernel_filter_matched` is 0 and
`kernel_filter_excluded` is not empty.

## Reading the file

- **No file, or no `launcher` record**: the Omniprobe that ran does not write status
  records. Everything is *unknown*, not OK; fall back to whatever you did before.
- **`launcher` but no `interceptor_loaded`**: the interceptor never loaded, so no
  dispatch was observed. If there is a `launcher_error`, the launcher stopped before
  starting the application. If there is none, the application was started but did not
  load the interceptor: it did not use the GPU through HSA, or its environment lost
  `LD_PRELOAD`. `launcher_error` covers every configuration and usage error the launcher
  reports; an exit it does not cover (e.g. the launcher itself killed or crashing) leaves
  no `launcher_error` and a non-zero exit status.
- **`interceptor_loaded` without an `interceptor_end` from the same `pid`**: that process
  ended without the interceptor's exit summary (killed, crashed, or `_exit`). Its
  `kernel_uninstrumented` records still name the kernels it ran uninstrumented.

## Versioning

`v` changes only when a record's meaning changes incompatibly. Within `v: 1`, new record
types and new fields may be added. Readers skip records whose `v` they do not know,
record types they do not know, and fields they do not know. The absence of a record type
or field means *unknown*, not *false*: an Omniprobe that predates it never writes it.
