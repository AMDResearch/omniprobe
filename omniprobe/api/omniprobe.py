"""Python API for driving Omniprobe and parsing structured JSON results."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional, Sequence, TypeVar

from . import dispatch_spec
from . import simulator
from .results import (
    AddressRecord,
    AddressTrace,
    BasicBlock,
    BasicBlockResult,
    BasicBlockTrace,
    BBRecord,
    HeatmapPage,
    HeatmapResult,
    KernelBBResult,
    KernelHeatmap,
    KernelMemoryResult,
    MemoryAccess,
    MemoryAnalysisResult,
    RunStatus,
    SimCodeObject,
    SimGroup,
    SimImportResult,
    SimKernel,
    SimLine,
    SimMetric,
    SimSite,
    SimulationResult,
    SimulationRun,
)

T = TypeVar("T")

SIM_IMPORT_EXE = "omniprobe-sim-import"

# omniprobe's end-of-run summary of kernels that ran without an instrumented
# clone (src/interceptor.cc, ~hsaInterceptor).
_UNINSTRUMENTED_HEADER = "kernel(s) ran uninstrumented because no instrumented clone was found"
_UNINSTRUMENTED_ENTRY = re.compile(r"^  (.*) \((\d+) dispatch(?:es)?\)$")


class OmniprobeRunError(RuntimeError):
    """omniprobe exited non-zero.

    ``returncode`` is omniprobe's exit status and ``status`` the run's
    :class:`RunStatus` (e.g. ``status.launcher_errors`` for a configuration
    error found before the application started).
    """

    def __init__(self, message: str, returncode: int, status: RunStatus) -> None:
        super().__init__(message)
        self.returncode = returncode
        self.status = status


class Omniprobe:
    """Programmatic interface to the Omniprobe GPU analysis toolkit.

    Drives the ``omniprobe`` CLI with ``-t json`` and parses the resulting
    JSON into structured Python objects.

    Parameters
    ----------
    omniprobe_path : str or None
        Explicit path to the ``omniprobe`` executable.  When *None*
        (the default), the executable is located via ``PATH``.

    Raises
    ------
    FileNotFoundError
        If the ``omniprobe`` executable cannot be found.
    """

    def __init__(self, omniprobe_path: Optional[str] = None) -> None:
        if omniprobe_path is not None:
            p = Path(omniprobe_path)
            if not p.exists():
                raise FileNotFoundError(
                    f"omniprobe executable not found at {omniprobe_path}"
                )
            self._exe = str(p)
        else:
            exe = shutil.which("omniprobe") or self._sibling_executable()
            if exe is None:
                raise FileNotFoundError(
                    "omniprobe executable not found on PATH or next to "
                    "this package"
                )
            self._exe = exe

    @staticmethod
    def _sibling_executable() -> Optional[str]:
        """The omniprobe launcher shipped with this package, if any.

        Install tree: ``<prefix>/omniprobe/{api,bin/omniprobe}``; source tree:
        ``omniprobe/{api,omniprobe}``. Lets callers with a minimal ``PATH``
        (e.g. MCP servers) use the API without configuring anything.
        """
        root = Path(__file__).resolve().parent.parent
        for candidate in (root / "bin" / "omniprobe", root / "omniprobe"):
            if candidate.is_file():
                return str(candidate)
        return None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def analyze_memory(
        self,
        command: str,
        kernel_filter: Optional[str] = None,
        dispatches: str = "all",
    ) -> MemoryAnalysisResult:
        """Run memory analysis on *command* and return structured results.

        Parameters
        ----------
        command : str
            The application command line to instrument (will be split by
            the shell).
        kernel_filter : str or None
            Optional ECMAScript regex to limit which kernels are analysed.
        dispatches : str
            Which dispatches of each kernel to instrument, numbered per kernel
            from 1: ``"all"`` (default), ``"1"``, ``"2,5"``, ``"1-10"``,
            ``"10-"``, ``"1,3,4:3"`` (repeat 3 times), ``"1,3,4:3:100"``,
            ``"1::100"`` (every 100th). See ``omniprobe -h`` or docs/usage.md.
            A malformed spec raises ``DispatchSpecError`` (a ``ValueError``)
            before anything is run.

        Returns
        -------
        MemoryAnalysisResult
        """
        raw, log, status = self._run(
            command,
            analyzer="MemoryAnalysis",
            kernel_filter=kernel_filter,
            dispatches=dispatches,
        )
        result = self._parse_memory(raw)
        self._attach_status(result, status, log)
        return result

    def analyze_basic_blocks(
        self,
        command: str,
        kernel_filter: Optional[str] = None,
        dispatches: str = "all",
    ) -> BasicBlockResult:
        """Run basic-block analysis on *command* and return structured results.

        Parameters
        ----------
        command : str
            The application command line to instrument.
        kernel_filter : str or None
            Optional ECMAScript regex to limit which kernels are analysed.
        dispatches : str
            Which dispatches to capture.

        Returns
        -------
        BasicBlockResult
        """
        raw, log, status = self._run(
            command,
            analyzer="BasicBlockAnalysis",
            kernel_filter=kernel_filter,
            dispatches=dispatches,
        )
        result = self._parse_basic_blocks(raw)
        self._attach_status(result, status, log)
        return result

    def analyze_heatmap(
        self,
        command: str,
        kernel_filter: Optional[str] = None,
        dispatches: str = "all",
    ) -> HeatmapResult:
        """Run the Heatmap analyzer: accesses per page, per dispatch.

        Needs a binary instrumented with the AddressMessages plugin.
        """
        def parse(path: Path) -> HeatmapResult:
            result = HeatmapResult()
            for entry in self._json_lines(path):
                result.kernels.append(
                    KernelHeatmap(
                        kernel_name=entry.get("kernel", "<unknown>"),
                        dispatch_id=entry.get("dispatch_id", 0),
                        kernel_dispatch=entry.get("kernel_dispatch", 0),
                        page_size=entry.get("page_size", 0),
                        pages=[
                            HeatmapPage(
                                start_address=p.get("start_address", 0),
                                end_address=p.get("end_address", 0),
                                accesses=p.get("accesses", 0),
                            )
                            for p in entry.get("pages", [])
                        ],
                    )
                )
            return result

        result, log, status = self._run_and_parse(
            command, "Heatmap", kernel_filter, dispatches, parse)
        self._attach_status(result, status, log)
        return result

    def log_addresses(
        self,
        command: str,
        kernel_filter: Optional[str] = None,
        dispatches: str = "all",
        max_records: Optional[int] = None,
    ) -> AddressTrace:
        """Run the AddressLogger analyzer and return its per-wave records.

        One record per instrumented memory instruction executed by a wave,
        with one address per active lane. The trace file is parsed as a
        stream, so with *max_records* set at most that many records are held
        in memory (``truncated`` tells whether more followed). Needs a binary
        instrumented with the AddressMessages plugin.
        """
        def parse(path: Path) -> AddressTrace:
            trace = AddressTrace()
            for d in self._json_lines(path):
                if d.get("user_type") != 0:
                    continue
                if max_records is not None and len(trace.records) >= max_records:
                    trace.truncated = True
                    break
                trace.records.append(
                    AddressRecord(
                        kernel_name=d.get("kernel_name", "<unknown>"),
                        dispatch_id=d.get("dispatch_id", 0),
                        kernel_dispatch=d.get("kernel_dispatch", 0),
                        timestamp=d.get("timestamp", 0),
                        exec_mask=d.get("exec", 0),
                        active_lane_count=d.get("active_lane_count", 0),
                        block_idx=(d.get("block_idx_x", 0), d.get("block_idx_y", 0), d.get("block_idx_z", 0)),
                        wave_num=d.get("wave_num", 0),
                        xcc_id=d.get("xcc_id", 0),
                        se_id=d.get("se_id", 0),
                        cu_id=d.get("cu_id", 0),
                        op_type=d.get("op_type", ""),
                        memory_space=d.get("memory_space", ""),
                        access_size=d.get("access_size", 0),
                        source_file=d.get("source_file", ""),
                        line=d.get("dwarf_line", 0),
                        column=d.get("dwarf_column", 0),
                        addresses=d.get("addresses", []),
                    )
                )
            return trace

        trace, log, status = self._run_and_parse(
            command, "AddressLogger", kernel_filter, dispatches, parse)
        self._attach_status(trace, status, log)
        return trace

    def log_basic_blocks(
        self,
        command: str,
        kernel_filter: Optional[str] = None,
        dispatches: str = "all",
        max_records: Optional[int] = None,
    ) -> BasicBlockTrace:
        """Run the BasicBlockLogger analyzer: one record per wave per block entered.

        Needs a binary instrumented with the BBStart plugin. Streamed like
        :meth:`log_addresses`.
        """
        def parse(path: Path) -> BasicBlockTrace:
            trace = BasicBlockTrace()
            for d in self._json_lines(path):
                if d.get("user_type") != 2:
                    continue
                if max_records is not None and len(trace.records) >= max_records:
                    trace.truncated = True
                    break
                trace.records.append(
                    BBRecord(
                        kernel_name=d.get("kernel_name", "<unknown>"),
                        dispatch_id=d.get("dispatch_id", 0),
                        kernel_dispatch=d.get("kernel_dispatch", 0),
                        timestamp=d.get("timestamp", 0),
                        exec_mask=d.get("exec", 0),
                        active_lane_count=d.get("active_lane_count", 0),
                        block_idx=(d.get("block_idx_x", 0), d.get("block_idx_y", 0), d.get("block_idx_z", 0)),
                        wave_num=d.get("wave_num", 0),
                        xcc_id=d.get("xcc_id", 0),
                        se_id=d.get("se_id", 0),
                        cu_id=d.get("cu_id", 0),
                        basic_block_id=d.get("basic_block_id", d.get("user_data", 0)),
                        source_file=d.get("source_file", ""),
                        line=d.get("dwarf_line", 0),
                        column=d.get("dwarf_column", 0),
                    )
                )
            return trace

        trace, log, status = self._run_and_parse(
            command, "BasicBlockLogger", kernel_filter, dispatches, parse)
        self._attach_status(trace, status, log)
        return trace

    def import_simulation(
        self,
        results: str,
        binaries: Sequence[str] = (),
        code_objects: Sequence[str] = (),
        target: Optional[str] = None,
        kernel_filter: Optional[str] = None,
        omniprobe_json: Optional[str] = None,
    ) -> SimImportResult:
        """Attribute simulator results to instructions and source lines.

        Runs ``omniprobe-sim-import`` (no GPU needed) on *results*, a JSONL file
        written by a rocjitsu plugin (docs/simulator-results-envelope.md), and
        parses its JSON report.

        Parameters
        ----------
        results : str
            The plugin's JSONL output.
        binaries : sequence of str
            Applications or libraries whose ``.hip_fatbin`` holds the code.
        code_objects : sequence of str
            Code-object files (raw ELF or offload bundle).
        target : str or None
            Processor (e.g. ``"gfx90a"``) when the records carry none.
        kernel_filter : str or None
            ECMAScript regex on kernel names.
        omniprobe_json : str or None
            Omniprobe MemoryAnalysis ``-t json`` output of the same program. Each
            :class:`SimLine` then carries ``omniprobe`` (``lines_used``,
            ``lines_needed``, ``excess_cache_lines``, ``reuse_captured`` =
            1 - misses/lines_used per dispatch). l2-miss input only.

        Raises
        ------
        FileNotFoundError
            If ``omniprobe-sim-import`` is not found.
        OmniprobeRunError
            If the importer rejects the input (its message is included).
        """
        args = [self._sim_import_executable(), str(results)]
        for b in binaries:
            args += ["--binary", str(b)]
        for c in code_objects:
            args += ["--co", str(c)]
        if target is not None:
            args += ["--target", target]
        if kernel_filter is not None:
            args += ["--kernel", kernel_filter]
        if omniprobe_json is not None:
            args += ["--omniprobe-json", str(omniprobe_json)]
        with tempfile.NamedTemporaryFile(
            suffix=".json", prefix="omniprobe_sim_", delete=False
        ) as tmp:
            out = Path(tmp.name)
        try:
            proc = subprocess.run(args + ["-t", "json", "-o", str(out)],
                                  capture_output=True, text=True)
            if proc.returncode != 0:
                raise OmniprobeRunError(
                    f"{SIM_IMPORT_EXE} exited with code {proc.returncode}: "
                    f"{proc.stderr.strip()}",
                    proc.returncode,
                    RunStatus(),
                )
            return self._parse_sim_import(out.read_text())
        finally:
            out.unlink(missing_ok=True)

    def simulate(
        self,
        command: str,
        plugins: Sequence[str] = ("l2-miss",),
        kernel_filter: Optional[str] = None,
        every: Optional[int] = None,
        threads: Optional[int] = None,
        binaries: Sequence[str] = (),
        code_objects: Sequence[str] = (),
        compare_with: Optional[str] = None,
        rocjitsu: Optional[str] = None,
        sim_config: Optional[str] = None,
        output_dir: Optional[str] = None,
        hybrid: Optional[int] = None,
        hybrid_kernel: Optional[str] = None,
    ) -> SimulationResult:
        """Run *command* under the rocjitsu GPU simulator and import each plugin's results.

        The Python form of ``omniprobe --simulator rocjitsu``: no GPU and no
        instrumentation. The application runs once per plugin, with
        ``ROCR_VISIBLE_DEVICES`` set to the simulated device. See
        docs/rocjitsu-workflows.md.

        Parameters
        ----------
        command : str
            The application command line (split by whitespace).
        plugins : sequence of str
            ``l2-miss``, ``pc-profile``, ``memory-behavior``, ``precision``,
            ``reuse-distance``.
        kernel_filter, every : optional
            Observe only matching kernels / every N-th dispatch. Both apply where
            the plugin supports them; ``kernel_filter`` also filters the report.
        threads : int or None
            Host threads for the simulator (``--cpu-thread-budget``).
        binaries, code_objects : sequences of str
            Code-object sources in addition to the application itself.
        compare_with : str or None
            Omniprobe MemoryAnalysis JSON of the same program; adds
            ``reuse_captured`` per line to the l2-miss report.
        rocjitsu, sim_config : str or None
            The simulator launcher and base config (default: located as the CLI does).
        output_dir : str or None
            Where configs, plugin output and logs go (default: a new temporary directory).
        hybrid, hybrid_kernel : optional
            Hybrid dispatch: simulate workgroups [0, hybrid) of each dispatch of the kernel
            whose symbol is *hybrid_kernel*; a real GPU (the one ``ROCR_VISIBLE_DEVICES``
            selects) runs the whole grid. pc-profile, memory-behavior and precision only.

        Raises
        ------
        simulator.SimulatorError
            For refused or invalid requests (for example timing, occupancy, or
            l2-miss under hybrid dispatch), or when rocjitsu is not found.
        """
        app = command.split()
        rj = simulator.find_rocjitsu(rocjitsu)
        cfg = simulator.find_config(rj, sim_config)
        outdir = output_dir or tempfile.mkdtemp(prefix="omniprobe_sim_")
        runs, notes = simulator.plan(app, list(plugins), outdir, rj, cfg, kernel=kernel_filter,
                                     every=every, threads=threads, hybrid=hybrid,
                                     hybrid_kernel=hybrid_kernel)
        result = SimulationResult(simulator=rj, config=cfg, output_dir=os.path.abspath(outdir), notes=notes)
        for run in runs:
            simulator.execute(run)
            entry = SimulationRun(plugin=run.plugin, returncode=run.returncode,
                                  wall_seconds=run.wall_seconds, results_path=run.results_path,
                                  log_path=run.log_path, notes=list(run.notes))
            if os.path.isfile(run.results_path):
                entry.report = self.import_simulation(
                    run.results_path,
                    binaries=simulator.default_binaries(app) + list(binaries),
                    code_objects=code_objects, kernel_filter=kernel_filter,
                    omniprobe_json=compare_with if run.plugin == "l2-miss" else None)
            result.runs.append(entry)
        return result

    def _sim_import_executable(self) -> str:
        """omniprobe-sim-import of the same tree as this omniprobe, else from PATH.

        Install tree: next to the launcher. Build tree: build/bin/omniprobe is a
        symlink, so the unresolved path's build/tools/sim_import is used.
        """
        here = Path(self._exe).parent
        for candidate in (here / SIM_IMPORT_EXE,
                          here.parent / "tools" / "sim_import" / SIM_IMPORT_EXE):
            if candidate.is_file():
                return str(candidate)
        exe = shutil.which(SIM_IMPORT_EXE)
        if exe:
            return exe
        raise FileNotFoundError(
            f"{SIM_IMPORT_EXE} not found on PATH, next to {self._exe}, or in the build tree")

    @staticmethod
    def _parse_sim_import(raw: str) -> SimImportResult:
        """Parse omniprobe-sim-import's JSON (schema omniprobe.sim_import.v1)."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed JSON from {SIM_IMPORT_EXE}: {exc}") from exc
        if data.get("schema") != "omniprobe.sim_import.v1":
            raise ValueError(f"unexpected schema {data.get('schema')!r} from {SIM_IMPORT_EXE}")

        def site(s: dict) -> SimSite:
            return SimSite(
                pc=int(s["pc"], 16), kind=s.get("kind", ""), attribution=s["attribution"],
                pc_is=s["pc_is"], metrics=s.get("metrics", {}), attrs=s.get("attrs", {}),
                isa=s.get("isa", ""), disassembly=s.get("disassembly", ""),
                source_file=s.get("source_file", ""), line=s.get("line", 0),
                column=s.get("column", 0), group=s.get("group"), records=s.get("records", 0))

        kernels = [
            SimKernel(
                kernel=k["kernel"], code_object=k["code_object"], dispatches=k["dispatches"],
                kernel_symbol=k.get("kernel_symbol", ""), code_target=k.get("code_target", ""),
                dispatch_ids=k.get("dispatch_ids", []),
                incomplete_dispatches=k.get("incomplete_dispatches", 0),
                workgroups=k.get("workgroups", 0), workgroups_observed=k.get("workgroups_observed", 0),
                totals=k.get("totals", {}),
                sites=[site(s) for s in k.get("sites", [])],
                lines=[SimLine(source_file=l["source_file"], line=l["line"],
                               pcs=[int(p, 16) for p in l.get("pcs", [])], kinds=l.get("kinds", []),
                               metrics=l.get("metrics", {}), groups=l.get("groups", []),
                               omniprobe=l.get("omniprobe"))
                       for l in k.get("lines", [])],
                groups=[SimGroup(id=g["id"], members=g.get("members", []), shared=g.get("shared", 0))
                        for g in k.get("groups", [])])
            for k in data.get("kernels", [])
        ]
        inp = data.get("input", {})
        return SimImportResult(
            input_schema=inp.get("schema", ""), plugin=inp.get("plugin", ""),
            reader=inp.get("reader", ""), rank_by=data.get("rank_by", ""),
            metrics=[SimMetric(name=m["name"], agg=m["agg"], unit=m.get("unit", ""),
                               desc=m.get("desc", ""), buckets=m.get("buckets"))
                     for m in data.get("metrics", [])],
            code_objects=[SimCodeObject(hash=c["hash"], size=c.get("size", 0), status=c["status"],
                                        files=c.get("files", []), referenced=c.get("referenced", True),
                                        nonexec_bytes_differing=c.get("nonexec_bytes_differing", 0),
                                        label=c.get("label", ""))
                          for c in data.get("code_objects", [])],
            kernels=kernels, unattributed=data.get("unattributed", {}),
            warnings=inp.get("warnings", []), notes=data.get("notes", []),
            context=inp.get("context", []), summary=inp.get("summary"))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _run_and_parse(
        self,
        command: str,
        analyzer: str,
        kernel_filter: Optional[str],
        dispatches: str,
        parse: Callable[[Path], T],
    ) -> tuple[T, str, RunStatus]:
        """Run *analyzer* with ``-t json -o <tmp>``, then ``parse(<tmp>)``.

        Returns the parsed result, omniprobe's combined stdout/stderr and the
        run's status (from OMNIPROBE_STATUS_FILE, see docs/run-status.md).
        Raises OmniprobeRunError if omniprobe exits non-zero.
        """
        dispatches = dispatch_spec.normalize(dispatches)
        with tempfile.NamedTemporaryFile(
            suffix=".json", prefix="omniprobe_", delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
        with tempfile.NamedTemporaryFile(
            suffix=".status", prefix="omniprobe_", delete=False
        ) as tmp:
            status_path = Path(tmp.name)

        try:
            args = [
                self._exe,
                "-a", analyzer,
                "-i",
                "-t", "json",
                "-o", str(tmp_path),
                "-d", dispatches,
            ]
            if kernel_filter is not None:
                args.extend(["-k", kernel_filter])
            args.append("--")
            args.extend(command.split())

            result = subprocess.run(
                args,
                capture_output=True,
                text=True,
                env={**os.environ, "OMNIPROBE_STATUS_FILE": str(status_path)},
            )
            status = RunStatus.from_file(status_path)

            if result.returncode != 0:
                raise OmniprobeRunError(
                    f"omniprobe exited with code {result.returncode}: "
                    f"{result.stderr or result.stdout}",
                    result.returncode,
                    status,
                )

            return parse(tmp_path), (result.stdout or "") + (result.stderr or ""), status
        finally:
            tmp_path.unlink(missing_ok=True)
            status_path.unlink(missing_ok=True)

    def _run(
        self,
        command: str,
        analyzer: str,
        kernel_filter: Optional[str],
        dispatches: str,
    ) -> tuple[str, str, RunStatus]:
        """Invoke the omniprobe CLI; return the raw JSON text, its log and the run status."""
        def read(path: Path) -> str:
            if path.exists() and path.stat().st_size > 0:
                return path.read_text()
            return "[]"

        return self._run_and_parse(command, analyzer, kernel_filter, dispatches, read)

    @staticmethod
    def _json_lines(path: Path):
        """Yield the objects of a one-object-per-line JSON file, lazily."""
        if not path.exists():
            return
        with path.open() as f:
            for n, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"Malformed JSON from omniprobe on line {n}: {exc}"
                    ) from exc

    @classmethod
    def _attach_status(cls, result, status: RunStatus, log: str) -> None:
        """Set ``status`` and ``uninstrumented_kernels`` on a top-level result.

        The kernel counts come from the status records; the log's exit summary
        is read only when there are none (a launcher without the status channel).
        """
        result.status = status
        if status.interceptor_loaded:
            result.uninstrumented_kernels = dict(status.uninstrumented_kernels)
        else:
            result.uninstrumented_kernels = cls._parse_uninstrumented(log)

    @staticmethod
    def _parse_uninstrumented(log: str) -> dict[str, int]:
        """Kernels omniprobe reported as having run without an instrumented clone."""
        result: dict[str, int] = {}
        in_summary = False
        for line in log.splitlines():
            if _UNINSTRUMENTED_HEADER in line:
                in_summary = True
                continue
            if in_summary:
                m = _UNINSTRUMENTED_ENTRY.match(line)
                if not m:
                    in_summary = False
                    continue
                result[m.group(1)] = int(m.group(2))
        return result

    @staticmethod
    def _parse_memory(raw: str) -> MemoryAnalysisResult:
        """Parse JSON text into a MemoryAnalysisResult."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed JSON from omniprobe: {exc}") from exc

        # Normalize: the handler emits a single object per dispatch or an
        # array of objects when there are multiple dispatches.
        if isinstance(data, dict):
            data = [data]

        result = MemoryAnalysisResult()
        for entry in data:
            kernel_name = entry.get("kernel", "<unknown>")
            dispatch_id = entry.get("dispatch_id", 0)
            accesses_raw = entry.get("accesses", [])
            accesses = []
            for a in accesses_raw:
                accesses.append(
                    MemoryAccess(
                        source_file=a.get("source_file", ""),
                        line=a.get("line", 0),
                        column=a.get("column", 0),
                        excess_cache_lines=a.get("excess_cache_lines", 0),
                        bank_conflicts=a.get("bank_conflicts", 0),
                        serialized_lanes=a.get("serialized_lanes", 0),
                        memory_space=a.get("memory_space", ""),
                        access_type=a.get("access_type", ""),
                        execution_count=a.get("execution_count", 0),
                        cache_lines_needed=a.get("cache_lines_needed", 0),
                        cache_lines_used=a.get("cache_lines_used", 0),
                        isa_instruction=a.get("isa_instruction", ""),
                        ir_bytes=a.get("ir_bytes", 0),
                        isa_bytes=a.get("isa_bytes", 0),
                    )
                )
            result.kernels.append(
                KernelMemoryResult(
                    kernel_name=kernel_name,
                    dispatch_id=dispatch_id,
                    kernel_dispatch=entry.get("kernel_dispatch", 0),
                    accesses=accesses,
                    unanalyzed_flat_accesses=entry.get("unanalyzed_flat_accesses", 0),
                    unattributed_accesses=entry.get("unattributed_accesses", 0),
                    merged_lds_accesses=entry.get("merged_lds_accesses", 0),
                )
            )
        return result

    @staticmethod
    def _parse_basic_blocks(raw: str) -> BasicBlockResult:
        """Parse JSON text into a BasicBlockResult."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed JSON from omniprobe: {exc}") from exc

        if isinstance(data, dict):
            data = [data]

        result = BasicBlockResult()
        for entry in data:
            kernel_name = entry.get("kernel", "<unknown>")
            dispatch_id = entry.get("dispatch_id", 0)
            blocks_raw = entry.get("basic_blocks", [])
            blocks = []
            for b in blocks_raw:
                blocks.append(
                    BasicBlock(
                        bb_id=b.get("basic_block_id", 0),
                        source_file=b.get("source_file", ""),
                        line=b.get("line", 0),
                        column=b.get("column", 0),
                        wave_visits=b.get("wave_visits", 0),
                        active_lanes=b.get("active_lanes", 0),
                    )
                )
            result.kernels.append(
                KernelBBResult(
                    kernel_name=kernel_name,
                    dispatch_id=dispatch_id,
                    kernel_dispatch=entry.get("kernel_dispatch", 0),
                    basic_blocks=blocks,
                )
            )
        return result
