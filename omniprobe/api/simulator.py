"""Running an application under the rocjitsu GPU simulator for Omniprobe.

This is the module behind ``omniprobe --simulator rocjitsu`` and
``Omniprobe.simulate()``. It turns a request ("these plugins, on this
application") into rocjitsu runs and then hands the plugins' JSONL to
``omniprobe-sim-import``. No GPU is needed.

What the module does:

- finds rocjitsu and its MI210 config;
- refuses requests that the simulator cannot answer;
- writes one config per plugin and runs the application once per plugin;
- sets ``ROCR_VISIBLE_DEVICES`` to the simulated device;
- collects each plugin's JSONL.

See docs/rocjitsu-workflows.md for the use cases and the limits.
"""

import copy
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

DEFAULT_CONFIG_NAME = "gfx90a_mi210_kmd.json"

# Plugins the front end can drive. "filters": the plugin takes the "kernel" and
# "every" keys (observe a subset of dispatches). "hooks": it hooks every
# instruction, which turns off the simulator's fast paths and changes how
# uncached traffic reaches the L2.
PLUGINS = {
    "l2-miss": {"filters": False, "hooks": False, "extensive": True},
    "reuse-distance": {"filters": True, "hooks": False, "extensive": True},
    "pc-profile": {"filters": True, "hooks": True, "extensive": False},
    "memory-behavior": {"filters": False, "hooks": True, "extensive": False},
    "precision": {"filters": False, "hooks": True, "extensive": False},
}

# Questions the simulator must not be used for (research consolidation §3.2),
# keyed by the words a user is likely to type as a plugin name.
_TIMING = ("rocjitsu has no clock model: cycles, stalls, latency, bandwidth and memory-level "
           "parallelism cannot be measured in it. Use PC sampling, SQTT/ATT or rocprof-compute "
           "on the GPU.")
NOT_FOR = {
    "timing": _TIMING, "time": _TIMING, "cycles": _TIMING, "latency": _TIMING, "stalls": _TIMING,
    "bandwidth": _TIMING, "throughput": _TIMING,
    "occupancy": ("theoretical occupancy follows from the code object's register, LDS and scratch "
                  "usage (no simulation needed); achieved occupancy needs a clock; and rocjitsu's own "
                  "wave residency ignores VGPR usage, so it is wrong for high-VGPR kernels."),
    "slack": ("memory-behavior's latency-shadow metrics are a numerator without a denominator and "
              "are uncalibrated; do not base decisions on them."),
    "lds-banks": ("rocjitsu's LDS has no banks. Omniprobe's own LDS bank-conflict analysis "
                  "(-a MemoryAnalysis) reproduces the hardware counter."),
    "tlb": "rocjitsu models no TLB, instruction cache or MALL/memory-side cache for this target.",
    "mall": "rocjitsu models no TLB, instruction cache or MALL/memory-side cache for this target.",
    "icache": "rocjitsu models no TLB, instruction cache or MALL/memory-side cache for this target.",
}
NOT_FOR["lds-bank-conflicts"] = NOT_FOR["lds-banks"]


class SimulatorError(Exception):
    """A request that cannot or must not be run.

    ``kind`` is one of ``refused``, ``usage``, ``not_found``, ``failed``.
    """

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass
class SimRun:
    """One application run under the simulator, with one plugin."""
    plugin: str
    config_path: str
    argv: list
    env: dict
    results_path: str          # the plugin's JSONL
    log_path: str              # the application's and simulator's output
    returncode: Optional[int] = None
    wall_seconds: float = 0.0
    notes: list = field(default_factory=list)


def check_request(plugins: Sequence[str], every: Optional[int] = None, hybrid: Optional[int] = None,
                  hybrid_kernel: Optional[str] = None) -> list:
    """Validate a request and return notes for the user. Raises SimulatorError on refusal.

    hybrid: simulate this many workgroups of each dispatch of hybrid_kernel and run the
    rest on a real GPU (rocjitsu's forward hybrid dispatch).
    """
    if not plugins:
        raise SimulatorError("usage", "no simulator plugin given (--sim-plugins)")
    notes = []
    for p in plugins:
        if p in NOT_FOR:
            raise SimulatorError("refused", f"'{p}' is not something the simulator can answer: {NOT_FOR[p]}")
        if p not in PLUGINS:
            raise SimulatorError("usage", f"unknown simulator plugin '{p}'; known: {', '.join(PLUGINS)}")
    if len(set(plugins)) != len(plugins):
        raise SimulatorError("usage", "a plugin is listed twice")
    if hybrid is not None:
        bad = [p for p in plugins if PLUGINS[p]["extensive"]]
        if bad:
            raise SimulatorError(
                "refused",
                f"{', '.join(bad)} under hybrid dispatch would be wrong: a sampled workgroup runs without "
                "its neighbours and without capacity pressure, so L2 misses and reuse distances of the "
                "sample do not describe the kernel. Run the full simulation instead.")
        if hybrid < 1:
            raise SimulatorError("usage", "--sim-hybrid needs a positive number of workgroups")
        if not hybrid_kernel:
            raise SimulatorError("usage", "--sim-hybrid needs --sim-hybrid-kernel: the kernel's symbol, exactly "
                                          "as in the code object (rocjitsu splits one kernel, matched by name)")
        notes.append(f"hybrid dispatch: the simulator runs workgroups [0, {hybrid}) of each {hybrid_kernel} "
                     "dispatch and a real GPU runs the whole grid (redundant grid): the kernel must be "
                     "idempotent over its output (for GEMMs, beta=0); totals are of the sample "
                     "(workgroups_observed)")
    if every is not None:
        if every < 1:
            raise SimulatorError("usage", "--sim-every needs a positive number")
        bad = [p for p in plugins if not PLUGINS[p]["filters"]]
        if bad:
            raise SimulatorError(
                "usage", f"{', '.join(bad)} cannot observe a subset of dispatches (only "
                         f"{', '.join(p for p in PLUGINS if PLUGINS[p]['filters'])} can); the simulator "
                         "runs every dispatch either way.")
    if len(plugins) > 1:
        notes.append(f"running the application {len(plugins)} times, once per plugin: plugins that hook "
                     "every instruction change the L2 traffic the others would see")
    return notes


def find_rocjitsu(explicit: Optional[str] = None, env: Optional[dict] = None) -> str:
    """The rocjitsu launcher: --rocjitsu, $ROCJITSU, $ROCJITSU_ROOT/tools/rocjitsu/rocjitsu, PATH."""
    env = os.environ if env is None else env
    candidates = []
    if explicit:
        candidates.append(explicit)
    if env.get("ROCJITSU"):
        candidates.append(env["ROCJITSU"])
    if env.get("ROCJITSU_ROOT"):
        candidates.append(os.path.join(env["ROCJITSU_ROOT"], "tools", "rocjitsu", "rocjitsu"))
    for c in candidates:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return os.path.abspath(c)
    if explicit or candidates:
        raise SimulatorError("not_found", f"rocjitsu not found at {candidates[0]}")
    found = shutil.which("rocjitsu")
    if found:
        return found
    raise SimulatorError("not_found", "rocjitsu not found: pass --rocjitsu PATH or set ROCJITSU_ROOT "
                                      "to a rocjitsu build directory")


def find_config(rocjitsu: str, explicit: Optional[str] = None, env: Optional[dict] = None) -> str:
    """The base simulator config: --sim-config, $ROCJITSU_CONFIG, else the MI210 kmd config of the
    rocjitsu source tree that the build was configured from (its CMakeCache.txt), or of
    $ROCJITSU_SRC."""
    env = os.environ if env is None else env
    if explicit or env.get("ROCJITSU_CONFIG"):
        path = explicit or env["ROCJITSU_CONFIG"]
        if not os.path.isfile(path):
            raise SimulatorError("not_found", f"simulator config {path} does not exist")
        return os.path.abspath(path)
    roots = []
    if env.get("ROCJITSU_SRC"):
        roots.append(env["ROCJITSU_SRC"])
    build = Path(rocjitsu).resolve().parent.parent.parent      # <build>/tools/rocjitsu/rocjitsu
    cache = build / "CMakeCache.txt"
    if cache.is_file():
        for line in cache.read_text(errors="replace").splitlines():
            if line.startswith("CMAKE_HOME_DIRECTORY:INTERNAL="):
                roots.append(line.split("=", 1)[1])
    roots.append(str(build))
    for r in roots:
        path = os.path.join(r, "configs", DEFAULT_CONFIG_NAME)
        if os.path.isfile(path):
            return path
    raise SimulatorError("not_found", f"no {DEFAULT_CONFIG_NAME} found (looked in {', '.join(roots)}); "
                                      "pass --sim-config or set ROCJITSU_CONFIG")


def results_path(plugin: str, outdir: str) -> str:
    """Where a plugin's JSONL ends up: l2-miss writes its own file, the others go to the file sink."""
    if plugin == "l2-miss":
        return os.path.join(outdir, "l2-miss.jsonl")
    return os.path.join(outdir, "sinks", f"{plugin}.log")


def make_config(base: dict, plugin: str, outdir: str, kernel: Optional[str] = None,
                every: Optional[int] = None, hybrid: Optional[dict] = None) -> dict:
    """The base config with one plugin, its output location and its dispatch filters,
    and the hybrid_dispatch block if given."""
    cfg = copy.deepcopy(base)
    entry = {}
    if plugin == "l2-miss":
        entry["out"] = results_path(plugin, outdir)
    if PLUGINS[plugin]["filters"]:
        if kernel:
            entry["kernel"] = kernel
        if every:
            entry["every"] = every
    cfg["plugins"] = {plugin: entry}
    cfg["require_all_plugins"] = True
    cfg["sinks"] = {"types": ["file"], "dir": os.path.join(outdir, "sinks")}
    if hybrid:
        cfg["hybrid_dispatch"] = dict(hybrid)
    return cfg


def hybrid_block(count: int, kernel_name: str, base_config: str, agent_path: Optional[str] = None) -> dict:
    """rocjitsu's forward hybrid dispatch: the simulator runs workgroups [0, count), the hardware
    agent the whole grid (redundant_hardware_grid: gfx90a cannot take the filter prologue)."""
    block = {"enabled": True, "policy": "prefix", "count": count, "kernel_name": kernel_name,
             "redundant_hardware_grid": True}
    if "gfx90a" in os.path.basename(base_config):
        block["guest_target_id"] = block["host_target_id"] = "gfx90a"
    if agent_path:
        block["agent_path"] = agent_path
    return block


def hwagent_wrapper(rocjitsu: str, outdir: str, devices: str) -> str:
    """A launcher for rocjitsu's hardware agent that selects the caller's GPUs.

    The agent inherits the application's environment, where ROCR_VISIBLE_DEVICES names the
    simulated device, and takes the first GPU HSA lists. The wrapper restores the caller's
    ROCR_VISIBLE_DEVICES for the agent alone.
    """
    agent = Path(rocjitsu).resolve().parent.parent / "rocjitsu-hwagent"
    if not agent.is_file():
        raise SimulatorError("not_found", f"rocjitsu's hardware agent not found at {agent}")
    if any(c not in "0123456789,-abcdefABCDEFxGPU" for c in devices):
        raise SimulatorError("usage", f"unexpected ROCR_VISIBLE_DEVICES value {devices!r}")
    path = Path(outdir) / "hwagent.sh"
    path.write_text(f"#!/bin/sh\nROCR_VISIBLE_DEVICES='{devices}'\nexport ROCR_VISIBLE_DEVICES\n"
                    f"exec '{agent}' \"$@\"\n")
    path.chmod(0o755)
    return str(path)


def make_env(base_env: dict, runtime_dir: str) -> dict:
    """The application's environment under the simulator.

    ROCR_VISIBLE_DEVICES selects simulated devices there: the simulated MI210 is
    device 0, and a value meant for real GPUs (say 2,3) would hide it. The HIP and
    CUDA variants are dropped for the same reason.
    """
    env = dict(base_env)
    for var in ("HIP_VISIBLE_DEVICES", "CUDA_VISIBLE_DEVICES", "GPU_DEVICE_ORDINAL"):
        env.pop(var, None)
    env["ROCR_VISIBLE_DEVICES"] = "0"
    env["ROCJITSU_RUNTIME_DIR"] = runtime_dir
    return env


def make_argv(rocjitsu: str, config_path: str, app: Sequence[str], threads: Optional[int] = None) -> list:
    """Local mode: the simulator runs inside the application's process."""
    argv = [rocjitsu, "--config", config_path]
    if threads:
        argv += ["--cpu-thread-budget", str(threads)]
    return argv + ["--"] + list(app)


def plan(app: Sequence[str], plugins: Sequence[str], outdir: str, rocjitsu: str, base_config: str,
         kernel: Optional[str] = None, every: Optional[int] = None, threads: Optional[int] = None,
         hybrid: Optional[int] = None, hybrid_kernel: Optional[str] = None,
         env: Optional[dict] = None) -> tuple:
    """Validate, write the configs and return (runs, notes). Nothing is run.

    Under hybrid dispatch the hardware half runs on the GPU the caller's ROCR_VISIBLE_DEVICES
    selects (first listed); without it, on the first GPU HSA enumerates.
    """
    if not app:
        raise SimulatorError("usage", "no application given (omniprobe --simulator rocjitsu ... -- app args)")
    if threads is not None and threads < 1:
        raise SimulatorError("usage", "--sim-threads needs a positive number")
    notes = check_request(plugins, every=every, hybrid=hybrid, hybrid_kernel=hybrid_kernel)
    caller_env = os.environ if env is None else env
    if kernel:
        no_filter = [p for p in plugins if not PLUGINS[p]["filters"]]
        if no_filter:
            notes.append(f"{', '.join(no_filter)} observe every dispatch; --sim-kernel filters their report only")
    base = json.loads(Path(base_config).read_text())
    hybrid_cfg = None
    if hybrid is not None:
        os.makedirs(outdir, exist_ok=True)
        devices = caller_env.get("ROCR_VISIBLE_DEVICES", "")
        agent = hwagent_wrapper(rocjitsu, os.path.abspath(outdir), devices) if devices else None
        if not devices:
            notes.append("hybrid dispatch: ROCR_VISIBLE_DEVICES is not set, so the hardware half runs on "
                         "the first GPU HSA lists; set it to choose the GPU")
        else:
            notes.append(f"hybrid dispatch: the hardware half runs with ROCR_VISIBLE_DEVICES={devices}")
        hybrid_cfg = hybrid_block(hybrid, hybrid_kernel, base_config, agent)
    runs = []
    for plugin in plugins:
        pdir = os.path.abspath(os.path.join(outdir, plugin))
        os.makedirs(os.path.join(pdir, "sinks"), exist_ok=True)   # rocjitsu does not create the sink dir
        runtime_dir = os.path.join(pdir, "runtime")
        os.makedirs(runtime_dir, exist_ok=True)
        cfg_path = os.path.join(pdir, "rocjitsu-config.json")
        Path(cfg_path).write_text(json.dumps(make_config(base, plugin, pdir, kernel, every, hybrid_cfg), indent=1))
        runs.append(SimRun(plugin=plugin, config_path=cfg_path,
                           argv=make_argv(rocjitsu, cfg_path, app, threads),
                           env=make_env(caller_env, runtime_dir),
                           results_path=results_path(plugin, pdir),
                           log_path=os.path.join(pdir, "simulator.log")))
    return runs, notes


def execute(run: SimRun, echo=None) -> SimRun:
    """Run one plan entry; the application's and simulator's output go to run.log_path."""
    start = time.time()
    with open(run.log_path, "w") as log:
        proc = subprocess.run(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT)
    run.returncode = proc.returncode
    run.wall_seconds = time.time() - start
    if os.path.isfile(run.results_path) and os.path.getsize(run.results_path) > 0:
        return run
    # Fallback: if the sink could not be opened, the records go to stderr.
    records = [l for l in Path(run.log_path).read_text(errors="replace").splitlines()
               if l.startswith('{"schema":"rocjitsu.')]
    if records:
        Path(run.results_path).write_text("\n".join(records) + "\n")
        run.notes.append("plugin records were taken from the simulator's output, not its file sink")
    return run


def find_importer(omniprobe_exe: Optional[str] = None) -> str:
    """omniprobe-sim-import of the same tree as the omniprobe launcher, else from PATH."""
    if omniprobe_exe:
        here = Path(omniprobe_exe).parent
        for c in (here / "omniprobe-sim-import", here.parent / "tools" / "sim_import" / "omniprobe-sim-import"):
            if c.is_file():
                return str(c)
    found = shutil.which("omniprobe-sim-import")
    if found:
        return found
    raise SimulatorError("not_found", "omniprobe-sim-import not found next to omniprobe or on PATH")


def import_argv(importer: str, run: SimRun, binaries: Sequence[str], code_objects: Sequence[str],
                kernel: Optional[str] = None, compare_with: Optional[str] = None) -> list:
    """The importer command for one run (output options are added by the caller)."""
    argv = [importer, run.results_path]
    for b in binaries:
        argv += ["--binary", b]
    for c in code_objects:
        argv += ["--co", c]
    if kernel:
        argv += ["--kernel", kernel]
    if compare_with and run.plugin == "l2-miss":
        argv += ["--omniprobe-json", compare_with]
    return argv


def default_binaries(app: Sequence[str]) -> list:
    """The application itself, resolved like the shell would, as the code-object source."""
    exe = app[0]
    path = exe if os.sep in exe else (shutil.which(exe) or exe)
    return [os.path.abspath(path)] if os.path.isfile(path) else []
