"""Result dataclasses for Omniprobe analysis output."""

import json
from dataclasses import dataclass, field
from typing import Optional


# Every top-level result carries ``uninstrumented_kernels``: kernel name ->
# number of dispatches that ran without an instrumented clone (from omniprobe's
# end-of-run summary). Those kernels are missing from the analysis; a non-empty
# dict means the result is partial. Every top-level result also carries
# ``status``, a :class:`RunStatus`.


STATUS_VERSION = 1


@dataclass
class KernelDBFailure:
    """kernelDB could not read a code object, so its kernels have no source attribution.

    ``objdump`` is the llvm-objdump kernelDB runs (``$ROCM_PATH/llvm/bin/llvm-objdump``,
    else ``/opt/rocm/llvm/bin/llvm-objdump``); ``objdump_exists`` False means a ROCm
    tool is missing: an environment problem, not a build problem.
    """
    code_object: str
    error: str
    objdump: str
    objdump_exists: bool


@dataclass
class LauncherError:
    """A configuration error the launcher found before starting the application.

    ``kind`` is one of ``no_rocm``, ``python_handler``, ``dispatch_spec``,
    ``usage``, ``analyzer``, ``config``; new kinds may be added.
    """
    kind: str
    message: str


@dataclass
class RunStatus:
    """What happened in a run, from the records of ``OMNIPROBE_STATUS_FILE``.

    See docs/run-status.md. ``channel`` False means no launcher record was
    seen: an Omniprobe without the status channel, so every other field is
    unknown rather than OK. Counts and kernel lists are summed over every
    process that loaded the interceptor.
    """
    channel: bool = False                 # a launcher record was written
    interceptor_loaded: bool = False      # some process loaded the interceptor
    interceptor_finished: bool = False    # every such process reached its exit summary
    launcher_errors: list[LauncherError] = field(default_factory=list)
    handler_errors: list[str] = field(default_factory=list)
    kerneldb_failures: list[KernelDBFailure] = field(default_factory=list)
    # Kernel -> dispatches without an instrumented clone (HIP runtime helper kernels
    # __amd_rocclr_* left out). For a process that died before its exit summary,
    # each kernel it reported counts 1.
    uninstrumented_kernels: dict[str, int] = field(default_factory=dict)
    kernel_filter: Optional[str] = None   # the -k regex, None without -k
    kernel_filter_matched: int = 0        # instrumented dispatches the filter let through
    kernel_filter_excluded: dict[str, int] = field(default_factory=dict)   # kernel -> dispatches turned away
    dispatch_spec_error: Optional[str] = None   # LOGDUR_DISPATCHES rejected by the runtime
    records: list[dict] = field(default_factory=list)   # every record, as read

    @classmethod
    def from_records(cls, records: list[dict]) -> "RunStatus":
        """Summarize records. A record with a wrong-typed field is skipped; this never raises."""
        try:
            return cls._summarize(records)
        except Exception:
            return cls()

    @classmethod
    def _summarize(cls, records: list[dict]) -> "RunStatus":
        status = cls(records=list(records))
        loaded, ended, early = set(), set(), {}
        for r in records:
            if not _valid(r):
                continue
            event, pid = r["event"], r["pid"]
            if event == "launcher":
                status.channel = True
            elif event == "launcher_error":
                status.launcher_errors.append(LauncherError(r.get("kind", ""), r.get("message", "")))
            elif event == "interceptor_loaded":
                loaded.add(pid)
            elif event == "handler_error":
                status.handler_errors.append(r.get("message", ""))
            elif event == "kerneldb_failed":
                status.kerneldb_failures.append(KernelDBFailure(
                    r.get("code_object", ""), r.get("error", ""), r.get("objdump", ""),
                    r.get("objdump_exists", False)))
            elif event == "kernel_uninstrumented":
                early.setdefault(pid, []).append(r.get("kernel", ""))
            elif event == "interceptor_end":
                ended.add(pid)
                _add_counts(status.uninstrumented_kernels, r.get("uninstrumented", {}))
                if r.get("kernel_filter") is not None:
                    status.kernel_filter = r["kernel_filter"]
                status.kernel_filter_matched += r.get("kernel_filter_matched", 0)
                _add_counts(status.kernel_filter_excluded, r.get("kernel_filter_excluded", {}))
                if r.get("dispatch_spec_error") and status.dispatch_spec_error is None:
                    status.dispatch_spec_error = r["dispatch_spec_error"]
        for pid, kernels in early.items():
            if pid not in ended:
                _add_counts(status.uninstrumented_kernels, {k: 1 for k in kernels})
        status.interceptor_loaded = bool(loaded)
        status.interceptor_finished = bool(loaded) and loaded <= ended
        return status

    @classmethod
    def from_file(cls, path) -> "RunStatus":
        """Read a status file; a missing or unreadable file gives the all-unknown status.

        Lines that are not JSON objects (e.g. a writer that died mid-record) are
        skipped; bytes that are not UTF-8 become U+FFFD. This never raises.
        """
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except Exception:
            return cls()
        records = []
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
        return cls.from_records(records)


# The fields of each v1 record type and their types; _COUNTS is {str: int}.
_COUNTS = "counts"
_FIELDS = {
    "launcher": {},
    "launcher_error": {"kind": str, "message": str},
    "interceptor_loaded": {},
    "handler_error": {"message": str},
    "kerneldb_failed": {"code_object": str, "error": str, "objdump": str, "objdump_exists": bool},
    "kernel_uninstrumented": {"kernel": str},
    "interceptor_end": {"uninstrumented": _COUNTS, "kernel_filter": (str, type(None)),
                        "kernel_filter_matched": int, "kernel_filter_excluded": _COUNTS,
                        "kerneldb_failures": int, "dispatch_spec_error": (str, type(None))},
}


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _valid(r) -> bool:
    """A v1 record of a known type whose known fields have their documented types.

    Unknown versions, unknown record types and unknown fields are skipped or
    ignored (docs/run-status.md, Versioning); a missing known field takes its default.
    """
    if not isinstance(r, dict) or r.get("v") != STATUS_VERSION or not _is_int(r.get("pid")):
        return False
    fields = _FIELDS.get(r.get("event"))
    if fields is None:
        return False
    for name, kind in fields.items():
        if name not in r:
            continue
        value = r[name]
        if kind is _COUNTS:
            if not (isinstance(value, dict)
                    and all(isinstance(k, str) and _is_int(n) for k, n in value.items())):
                return False
        elif kind is int:
            if not _is_int(value):
                return False
        elif not isinstance(value, kind):
            return False
    return True


def _add_counts(total: dict[str, int], counts: dict[str, int]) -> None:
    for name, n in counts.items():
        total[name] = total.get(name, 0) + n


@dataclass
class MemoryAccess:
    """A single memory access observation at a source location.

    ``cache_lines_needed`` / ``cache_lines_used`` are summed over the
    ``execution_count`` wave-level executions (global accesses); their
    difference is ``excess_cache_lines``. ``ir_bytes`` is the accessed type's
    size in the IR, ``isa_bytes`` the size the ISA instruction moves.
    ``serialized_lanes`` (LDS float atomics on gfx950): active lanes served one
    at a time; the hardware does not count these as bank conflicts.
    """
    source_file: str
    line: int
    column: int
    excess_cache_lines: int
    bank_conflicts: int
    memory_space: str = ""
    access_type: str = ""
    execution_count: int = 0
    cache_lines_needed: int = 0
    cache_lines_used: int = 0
    isa_instruction: str = ""
    ir_bytes: int = 0
    isa_bytes: int = 0
    serialized_lanes: int = 0


@dataclass
class KernelMemoryResult:
    """Memory analysis results for a single kernel dispatch.

    ``unanalyzed_flat_accesses`` counts wave-level accesses through flat
    pointers whose lanes pointed into different address spaces; they are not
    analyzed. Other flat accesses (-O0 builds, pointers loaded from memory)
    are classified at run time and analyzed like any other.
    ``unattributed_accesses`` counts wave-level global accesses dropped because
    no ISA instruction was found for their source line; all of them when the
    binary has no debug info (build with -g).
    ``merged_lds_accesses`` counts wave-level LDS accesses that the compiler
    merged into a DS instruction carrying another access's source location
    (gfx950); that access counts the instruction's bank conflicts.
    """
    kernel_name: str
    dispatch_id: int
    accesses: list[MemoryAccess] = field(default_factory=list)
    unanalyzed_flat_accesses: int = 0
    unattributed_accesses: int = 0
    merged_lds_accesses: int = 0
    # Per-kernel dispatch number (the n-th dispatch of this kernel, from 1), as
    # selected with dispatches=; dispatch_id counts all kernels together.
    kernel_dispatch: int = 0


@dataclass
class MemoryAnalysisResult:
    """Top-level result from memory analysis."""
    kernels: list[KernelMemoryResult] = field(default_factory=list)
    uninstrumented_kernels: dict[str, int] = field(default_factory=dict)
    status: RunStatus = field(default_factory=RunStatus)


@dataclass
class BasicBlock:
    """Execution counts and source location for one basic block.

    bb_id is the BBStart plugin's number for the block (its position in the
    instrumented kernel), stable for a given binary. wave_visits counts how
    often a wave entered the block; active_lanes sums the active lanes over
    those entries, so active_lanes / wave_visits is the mean lane occupancy.
    There is no timing: per-block durations are not measured (see docs/usage.md).
    """
    bb_id: int
    source_file: str
    line: int
    column: int = 0
    wave_visits: int = 0
    active_lanes: int = 0


@dataclass
class KernelBBResult:
    """Basic block analysis results for a single kernel dispatch."""
    kernel_name: str
    dispatch_id: int
    basic_blocks: list[BasicBlock] = field(default_factory=list)
    # Per-kernel dispatch number (the n-th dispatch of this kernel, from 1), as
    # selected with dispatches=; dispatch_id counts all kernels together.
    kernel_dispatch: int = 0


@dataclass
class BasicBlockResult:
    """Top-level result from basic block analysis."""
    kernels: list[KernelBBResult] = field(default_factory=list)
    uninstrumented_kernels: dict[str, int] = field(default_factory=dict)
    status: RunStatus = field(default_factory=RunStatus)


@dataclass
class HeatmapPage:
    """Accesses to one page (``end_address`` is inclusive)."""
    start_address: int
    end_address: int
    accesses: int


@dataclass
class KernelHeatmap:
    """Per-page access counts for a single kernel dispatch."""
    kernel_name: str
    dispatch_id: int
    page_size: int
    pages: list[HeatmapPage] = field(default_factory=list)
    # Per-kernel dispatch number (the n-th dispatch of this kernel, from 1), as
    # selected with dispatches=; dispatch_id counts all kernels together.
    kernel_dispatch: int = 0


@dataclass
class HeatmapResult:
    """Top-level result from the Heatmap analyzer."""
    kernels: list[KernelHeatmap] = field(default_factory=list)
    uninstrumented_kernels: dict[str, int] = field(default_factory=dict)
    status: RunStatus = field(default_factory=RunStatus)


@dataclass
class AddressRecord:
    """One instrumented memory instruction executed by one wave.

    ``addresses`` has one entry per active lane, in increasing lane order
    (``len(addresses) == active_lane_count``). ``source_file``/``line``/
    ``column`` are the instruction's own debug location, which for code
    inlined from a header (e.g. HIP's ``blockDim``) is the header.
    ``access_size`` is the accessed type's size in bytes.
    """
    kernel_name: str
    dispatch_id: int
    timestamp: int
    exec_mask: int
    active_lane_count: int
    block_idx: tuple[int, int, int]
    wave_num: int
    xcc_id: int
    se_id: int
    cu_id: int
    op_type: str
    memory_space: str
    access_size: int
    source_file: str
    line: int
    column: int
    addresses: list[int] = field(default_factory=list)
    # Per-kernel dispatch number (the n-th dispatch of this kernel, from 1), as
    # selected with dispatches=; dispatch_id counts all kernels together.
    kernel_dispatch: int = 0


@dataclass
class AddressTrace:
    """Records from the AddressLogger analyzer.

    ``truncated`` is True when ``max_records`` stopped the parse before the
    end of the trace.
    """
    records: list[AddressRecord] = field(default_factory=list)
    truncated: bool = False
    uninstrumented_kernels: dict[str, int] = field(default_factory=dict)
    status: RunStatus = field(default_factory=RunStatus)


@dataclass
class BBRecord:
    """One wave entering one basic block (BasicBlockLogger, BBStart binary).

    ``basic_block_id`` is the same id BasicBlockAnalysis reports.
    """
    kernel_name: str
    dispatch_id: int
    timestamp: int
    exec_mask: int
    active_lane_count: int
    block_idx: tuple[int, int, int]
    wave_num: int
    xcc_id: int
    se_id: int
    cu_id: int
    basic_block_id: int
    source_file: str
    line: int
    column: int
    # Per-kernel dispatch number (the n-th dispatch of this kernel, from 1), as
    # selected with dispatches=; dispatch_id counts all kernels together.
    kernel_dispatch: int = 0


@dataclass
class BasicBlockTrace:
    """Records from the BasicBlockLogger analyzer."""
    records: list[BBRecord] = field(default_factory=list)
    truncated: bool = False
    uninstrumented_kernels: dict[str, int] = field(default_factory=dict)
    status: RunStatus = field(default_factory=RunStatus)


# ---------------------------------------------------------------------------
# Simulator results (omniprobe-sim-import, schema omniprobe.sim_import.v1).
# Metrics are named by the input plugin's header (docs/simulator-results-
# envelope.md); a value is a number, or a list for a histogram metric.
# ---------------------------------------------------------------------------


@dataclass
class SimMetric:
    """A metric the simulator plugin declared, with its aggregation (sum, max, min)."""
    name: str
    agg: str
    unit: str = ""
    desc: str = ""
    buckets: Optional[list[float]] = None


@dataclass
class SimCodeObject:
    """A code-object image the simulator ran, and the file it was matched to.

    ``status`` is ``matched``, ``no_match``, ``ambiguous`` (several files match;
    never guessed), ``no_image`` (dispatch names a hash with no image) or
    ``unused``.
    """
    hash: str
    size: int
    status: str
    files: list[str] = field(default_factory=list)
    referenced: bool = True
    nonexec_bytes_differing: int = 0
    label: str = ""   # e.g. "HIP runtime blit kernels (...)" for a no_match that cannot match


@dataclass
class SimSite:
    """One instruction (PC, plus the plugin's ``kind``), aggregated over dispatches.

    ``pc`` is the ELF virtual address in the code object (``pc_is ==
    "elf_vaddr"``), or the device address when the dispatch carried no code
    identity (``"absolute"``). ``attribution`` is ``ok`` or the reason it is not:
    ``no_code_identity``, ``image_missing``, ``no_matching_code_object``,
    ``ambiguous_code_object``, ``no_target``, ``runtime_blit_kernel`` (the HIP
    runtime's own copy/fill kernels, which no file holds), ``pc_not_an_instruction``. ``isa`` and
    ``disassembly`` are set whenever the PC was found; ``source_file``/``line``
    only when the code object has DWARF for it.
    """
    pc: int
    kind: str
    attribution: str
    pc_is: str
    metrics: dict = field(default_factory=dict)
    attrs: dict[str, str] = field(default_factory=dict)
    isa: str = ""
    disassembly: str = ""
    source_file: str = ""
    line: int = 0
    column: int = 0
    group: Optional[int] = None
    records: int = 0


@dataclass
class SimLine:
    """Sites of one source line rolled up with each metric's aggregation."""
    source_file: str
    line: int
    pcs: list[int] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    groups: list[int] = field(default_factory=list)
    # With omniprobe_json=: Omniprobe's lines_used, lines_needed,
    # excess_cache_lines, isa and reuse_captured for this line; None when
    # Omniprobe has no global access on it.
    omniprobe: Optional[dict] = None


@dataclass
class SimGroup:
    """Sites whose cache lines overlap (l2-miss sharing groups).

    How misses split between members depends on wave scheduling; their sum
    does not. ``shared`` sums the pairwise line overlaps.
    """
    id: int
    members: list[dict] = field(default_factory=list)
    shared: int = 0


@dataclass
class SimKernel:
    """One kernel (per code object), aggregated over its dispatches."""
    kernel: str
    code_object: str
    dispatches: int
    kernel_symbol: str = ""
    code_target: str = ""
    dispatch_ids: list[int] = field(default_factory=list)
    incomplete_dispatches: int = 0
    workgroups: int = 0
    workgroups_observed: int = 0
    totals: dict = field(default_factory=dict)
    sites: list[SimSite] = field(default_factory=list)
    lines: list[SimLine] = field(default_factory=list)
    groups: list[SimGroup] = field(default_factory=list)


@dataclass
class SimImportResult:
    """Simulator results attributed to instructions and source lines.

    ``kernels``, their ``sites`` and ``lines`` are ordered by ``rank_by``,
    highest first. ``unattributed`` maps a reason to counts; a non-empty dict
    means some sites could not be tied to an instruction (they are still in
    ``kernels``, by address).
    """
    input_schema: str
    plugin: str
    reader: str
    rank_by: str
    metrics: list[SimMetric] = field(default_factory=list)
    code_objects: list[SimCodeObject] = field(default_factory=list)
    kernels: list[SimKernel] = field(default_factory=list)
    unattributed: dict[str, dict] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    context: list[dict] = field(default_factory=list)
    summary: Optional[dict] = None


@dataclass
class SimulationRun:
    """One run of the application under the simulator, with one plugin."""
    plugin: str
    returncode: int
    wall_seconds: float
    results_path: str          # the plugin's JSONL
    log_path: str              # the application's and the simulator's output
    report: Optional[SimImportResult] = None
    notes: list[str] = field(default_factory=list)


@dataclass
class SimulationResult:
    """``Omniprobe.simulate()``: one run per plugin, each with its imported report."""
    simulator: str
    config: str
    output_dir: str
    runs: list[SimulationRun] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def report(self, plugin: str) -> Optional[SimImportResult]:
        """The imported report of *plugin*'s run, or None."""
        for r in self.runs:
            if r.plugin == plugin:
                return r.report
        return None
