"""omniprobe --simulator rocjitsu: config generation, command assembly, refusals.

Needs no GPU and no rocjitsu: the simulator is never started here (the end-to-end
run is in tests/test_sim_import.sh, when a rocjitsu build is available).
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "omniprobe"))

from api import simulator  # noqa: E402
from api.simulator import SimulatorError  # noqa: E402

BASE = {"thread_allocations": [{"num_threads": 1}], "vm": {"l2_size_kb": 8192}}


class RequestTest(unittest.TestCase):
    def refused(self, *args, **kw):
        with self.assertRaises(SimulatorError) as ctx:
            simulator.check_request(*args, **kw)
        return ctx.exception

    def test_timing_and_occupancy_are_refused_with_the_reason(self):
        e = self.refused(["timing"])
        self.assertEqual(e.kind, "refused")
        self.assertIn("no clock model", str(e))
        self.assertIn("VGPR", str(self.refused(["occupancy"])))
        self.assertIn("no banks", str(self.refused(["lds-banks"])))

    def test_l2_miss_under_hybrid_is_refused(self):
        e = self.refused(["l2-miss"], hybrid=4, hybrid_kernel="k")
        self.assertEqual(e.kind, "refused")
        self.assertIn("neighbours", str(e))
        self.assertEqual(self.refused(["reuse-distance"], hybrid=4, hybrid_kernel="k").kind, "refused")
        self.assertEqual(self.refused(["pc-profile"], hybrid=4).kind, "usage")      # needs the kernel
        notes = simulator.check_request(["pc-profile", "memory-behavior"], hybrid=4, hybrid_kernel="k")
        self.assertTrue(any("beta=0" in n for n in notes))

    def test_every_needs_a_plugin_that_samples_dispatches(self):
        self.assertIn("cannot observe a subset", str(self.refused(["l2-miss"], every=4)))
        self.assertEqual(simulator.check_request(["pc-profile"], every=4), [])

    def test_unknown_and_duplicate_plugins(self):
        self.assertEqual(self.refused(["l2miss"]).kind, "usage")
        self.assertEqual(self.refused(["pc-profile", "pc-profile"]).kind, "usage")
        self.assertEqual(self.refused([]).kind, "usage")

    def test_several_plugins_run_separately_and_say_so(self):
        notes = simulator.check_request(["l2-miss", "pc-profile"])
        self.assertTrue(any("once per plugin" in n for n in notes))


class ConfigTest(unittest.TestCase):
    def test_l2_miss_writes_its_own_file_and_keeps_the_base(self):
        cfg = simulator.make_config(BASE, "l2-miss", "/out", kernel="k", every=2)
        self.assertEqual(cfg["plugins"], {"l2-miss": {"out": "/out/l2-miss.jsonl"}})   # no filter keys
        self.assertTrue(cfg["require_all_plugins"])
        self.assertEqual(cfg["sinks"], {"types": ["file"], "dir": "/out/sinks"})
        self.assertEqual(cfg["vm"], BASE["vm"])
        self.assertNotIn("plugins", BASE)                     # base not modified

    def test_filter_keys_go_to_plugins_that_take_them(self):
        cfg = simulator.make_config(BASE, "pc-profile", "/out", kernel="gpuMain3", every=4)
        self.assertEqual(cfg["plugins"], {"pc-profile": {"kernel": "gpuMain3", "every": 4}})
        self.assertEqual(simulator.results_path("pc-profile", "/out"), "/out/sinks/pc-profile.log")

    def test_environment_selects_the_simulated_device(self):
        env = simulator.make_env({"ROCR_VISIBLE_DEVICES": "2,3", "HIP_VISIBLE_DEVICES": "2", "PATH": "/bin"},
                                 "/rt")
        self.assertEqual(env["ROCR_VISIBLE_DEVICES"], "0")
        self.assertNotIn("HIP_VISIBLE_DEVICES", env)
        self.assertEqual(env["ROCJITSU_RUNTIME_DIR"], "/rt")
        self.assertEqual(env["PATH"], "/bin")

    def test_command_is_local_mode(self):
        self.assertEqual(simulator.make_argv("/rj", "/c.json", ["./app", "x"], threads=16),
                         ["/rj", "--config", "/c.json", "--cpu-thread-budget", "16", "--", "./app", "x"])
        self.assertNotIn("--daemon", simulator.make_argv("/rj", "/c.json", ["./app"]))


class LocateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        exe = self.root / "build" / "tools" / "rocjitsu" / "rocjitsu"
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\n")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        self.exe = exe
        src = self.root / "src"
        (src / "configs").mkdir(parents=True)
        (src / "configs" / simulator.DEFAULT_CONFIG_NAME).write_text(json.dumps(BASE))
        (self.root / "build" / "CMakeCache.txt").write_text(f"CMAKE_HOME_DIRECTORY:INTERNAL={src}\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_rocjitsu_from_root_and_config_from_its_source_tree(self):
        exe = simulator.find_rocjitsu(env={"ROCJITSU_ROOT": str(self.root / "build")})
        self.assertEqual(exe, str(self.exe))
        cfg = simulator.find_config(exe, env={})
        self.assertTrue(cfg.endswith(f"src/configs/{simulator.DEFAULT_CONFIG_NAME}"), cfg)

    def test_missing_rocjitsu_is_reported(self):
        with self.assertRaises(SimulatorError) as ctx:
            simulator.find_rocjitsu("/nonexistent/rocjitsu", env={})
        self.assertEqual(ctx.exception.kind, "not_found")

    def test_plan_writes_one_config_per_plugin(self):
        cfg = simulator.find_config(str(self.exe), env={})
        out = self.root / "out"
        runs, notes = simulator.plan(["./app"], ["l2-miss", "pc-profile"], str(out), str(self.exe), cfg,
                                     env={"ROCR_VISIBLE_DEVICES": "2,3"})
        self.assertEqual([r.plugin for r in runs], ["l2-miss", "pc-profile"])
        for r in runs:
            written = json.loads(Path(r.config_path).read_text())
            self.assertEqual(list(written["plugins"]), [r.plugin])
            self.assertTrue(Path(written["sinks"]["dir"]).is_dir())   # rocjitsu does not create it
            self.assertEqual(r.env["ROCR_VISIBLE_DEVICES"], "0")
            self.assertEqual(r.argv[-2:], ["--", "./app"])


class HybridTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.rj = root / "build" / "tools" / "rocjitsu" / "rocjitsu"
        self.rj.parent.mkdir(parents=True)
        for exe in (self.rj, root / "build" / "tools" / "rocjitsu-hwagent"):
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
        self.cfg = root / simulator.DEFAULT_CONFIG_NAME
        self.cfg.write_text(json.dumps(BASE))
        self.out = root / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def test_block_and_agent_on_the_callers_gpu(self):
        runs, notes = simulator.plan(["./gemm"], ["pc-profile"], str(self.out), str(self.rj), str(self.cfg),
                                     hybrid=4, hybrid_kernel="Cijk_X", env={"ROCR_VISIBLE_DEVICES": "2"})
        cfg = json.loads(Path(runs[0].config_path).read_text())
        h = cfg["hybrid_dispatch"]
        self.assertEqual((h["enabled"], h["policy"], h["count"], h["kernel_name"], h["redundant_hardware_grid"]),
                         (True, "prefix", 4, "Cijk_X", True))
        self.assertEqual(h["guest_target_id"], "gfx90a")
        wrapper = Path(h["agent_path"]).read_text()
        self.assertIn("ROCR_VISIBLE_DEVICES='2'", wrapper)
        self.assertIn("rocjitsu-hwagent", wrapper)
        self.assertEqual(runs[0].env["ROCR_VISIBLE_DEVICES"], "0")     # the application: simulated device
        self.assertTrue(any("ROCR_VISIBLE_DEVICES=2" in n for n in notes))

    def test_without_devices_the_default_agent_is_used_and_said(self):
        runs, notes = simulator.plan(["./gemm"], ["precision"], str(self.out), str(self.rj), str(self.cfg),
                                     hybrid=2, hybrid_kernel="k", env={})
        self.assertNotIn("agent_path", json.loads(Path(runs[0].config_path).read_text())["hybrid_dispatch"])
        self.assertTrue(any("first GPU" in n for n in notes))


class CliTest(unittest.TestCase):
    """The omniprobe launcher's refusals, which happen before anything is run."""

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(self.exe), "--simulator", "rocjitsu", "--rocjitsu", sys.executable,
                               *args], capture_output=True, text=True)

    @classmethod
    def setUpClass(cls):
        # The launcher needs a build or install tree (it reads <root>/config).
        cls.exe = Path(os.environ.get("BUILD_DIR", REPO / "build")) / "bin" / "omniprobe"
        if not cls.exe.exists():
            raise unittest.SkipTest(f"no omniprobe launcher at {cls.exe} (set BUILD_DIR)")
        try:
            import pyfiglet  # noqa: F401  (the launcher prints a banner with it)
        except ImportError:
            raise unittest.SkipTest("pyfiglet not installed; the launcher cannot start")

    def test_timing_is_refused_before_running(self):
        p = self.run_cli("--sim-plugins", "timing", "--sim-config", os.devnull, "--", "true")
        self.assertEqual(p.returncode, 1)
        self.assertIn("no clock model", p.stdout)
        self.assertNotIn("simulating with", p.stdout)

    def test_l2_miss_with_hybrid_is_refused(self):
        p = self.run_cli("--sim-plugins", "l2-miss", "--sim-hybrid", "4", "--sim-hybrid-kernel", "k", "--sim-config", os.devnull, "--", "true")
        self.assertEqual(p.returncode, 1)
        self.assertIn("hybrid dispatch would be wrong", p.stdout)

    def test_instrumented_flag_does_not_combine(self):
        p = self.run_cli("-i", "--sim-config", os.devnull, "--", "true")
        self.assertEqual(p.returncode, 1)
        self.assertIn("does not apply to --simulator", p.stdout)


if __name__ == "__main__":
    unittest.main()
