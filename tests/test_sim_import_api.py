"""Omniprobe.import_simulation() over the committed sim_import fixtures.

Needs no GPU. Needs the built omniprobe-sim-import: BUILD_DIR (default
<repo>/build) is searched, as tests/test_sim_import.sh does; the tests skip
when it is missing. The parser test runs on a canned report regardless.
"""

import json
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "omniprobe"))

from api import Omniprobe, OmniprobeRunError, SimImportResult  # noqa: E402

FIX = REPO / "tests" / "sim_import"
BUILD = Path(os.environ.get("BUILD_DIR", REPO / "build"))
TOOL = BUILD / "tools" / "sim_import" / "omniprobe-sim-import"


def make_api() -> Omniprobe:
    # build/bin/omniprobe is a symlink to the launcher; the importer is found
    # relative to it (build/tools/sim_import) when it is not on PATH.
    launcher = BUILD / "bin" / "omniprobe"
    return Omniprobe(str(launcher) if launcher.exists() else str(REPO / "omniprobe" / "omniprobe"))


class ParseTest(unittest.TestCase):
    def test_canned_report(self):
        raw = json.dumps({
            "schema": "omniprobe.sim_import.v1",
            "input": {"schema": "rocjitsu.x.v1", "plugin": "x", "reader": "envelope", "warnings": ["w"]},
            "rank_by": "n",
            "metrics": [{"name": "n", "agg": "sum"}],
            "code_objects": [{"hash": "ab", "size": 3, "status": "matched", "files": ["f"]}],
            "kernels": [{"kernel": "k", "code_object": "f", "dispatches": 2, "totals": {"n": 5},
                         "sites": [{"pc": "0x10", "kind": "", "attribution": "ok", "pc_is": "elf_vaddr",
                                    "metrics": {"n": 5}, "isa": "s_nop", "group": None}],
                         "lines": [{"source_file": "a.cpp", "line": 3, "pcs": ["0x10"], "metrics": {"n": 5}}]}],
            "unattributed": {}})
        r = Omniprobe._parse_sim_import(raw)
        self.assertIsInstance(r, SimImportResult)
        self.assertEqual(r.kernels[0].sites[0].pc, 0x10)
        self.assertEqual(r.kernels[0].lines[0].pcs, [0x10])
        self.assertEqual(r.metrics[0].agg, "sum")
        self.assertEqual(r.warnings, ["w"])

    def test_wrong_schema(self):
        with self.assertRaises(ValueError):
            Omniprobe._parse_sim_import('{"schema": "something.else"}')


@unittest.skipUnless(TOOL.is_file(), f"omniprobe-sim-import not built at {TOOL}")
class ImportTest(unittest.TestCase):
    def test_l2_miss_fixture(self):
        r = make_api().import_simulation(str(FIX / "fixture.l2miss.jsonl"),
                                         code_objects=[str(FIX / "fixture_gfx90a.hsaco")])
        self.assertEqual(r.input_schema, "rocjitsu.l2_miss.v1")
        self.assertEqual(r.rank_by, "misses")
        self.assertEqual([c.status for c in r.code_objects if c.referenced], ["matched"])
        k = {k.kernel.split("(")[0]: k for k in r.kernels}["strided_copy"]
        top = k.sites[0]
        self.assertEqual((top.attribution, top.isa, top.line), ("ok", "global_load_dword", 10))
        self.assertEqual(top.metrics["misses"], 2048)
        self.assertEqual(r.unattributed, {})

    def test_envelope_fixture_reports_unattributed(self):
        r = make_api().import_simulation(str(FIX / "fixture.envelope.jsonl"),
                                         code_objects=[str(FIX / "fixture_gfx90a.hsaco")])
        self.assertEqual(r.reader, "envelope")
        self.assertEqual(set(r.unattributed), {"pc_not_an_instruction", "no_code_identity"})
        hist = [m for m in r.metrics if m.name == "hist"][0]
        self.assertEqual(hist.buckets, [0, 1, 2])

    def test_omniprobe_comparison(self):
        r = make_api().import_simulation(str(FIX / "fixture.l2miss.jsonl"),
                                         code_objects=[str(FIX / "fixture_gfx90a.hsaco")],
                                         omniprobe_json=str(FIX / "fixture.omniprobe-ma.json"))
        k = {k.kernel.split("(")[0]: k for k in r.kernels}["scale"]
        line = [l for l in k.lines if l.line == 17][0]
        self.assertEqual(line.omniprobe["reuse_captured"], 0.5)

    def test_bad_input_raises(self):
        with self.assertRaises(OmniprobeRunError) as ctx:
            make_api().import_simulation(str(FIX / "fixture_app.cpp"))
        self.assertEqual(ctx.exception.returncode, 1)
        self.assertIn("invalid JSON", str(ctx.exception))


@unittest.skipUnless(TOOL.is_file() and (os.environ.get("ROCJITSU") or os.environ.get("ROCJITSU_ROOT")),
                     "needs omniprobe-sim-import and a rocjitsu build (ROCJITSU or ROCJITSU_ROOT)")
class SimulateTest(unittest.TestCase):
    def test_simulate_fixture_app(self):
        import shutil, subprocess, tempfile
        hipcc = os.path.join(os.environ.get("ROCM_PATH", "/opt/rocm"), "bin", "hipcc")
        with tempfile.TemporaryDirectory() as tmp:
            app = os.path.join(tmp, "fixture_app")
            if subprocess.run([hipcc, "-O2", "-g", "--offload-arch=gfx90a", str(FIX / "fixture_app.cpp"), "-o", app],
                              capture_output=True).returncode != 0:
                self.skipTest("hipcc could not build fixture_app")
            r = make_api().simulate(app, plugins=["pc-profile"], kernel_filter="scale",
                                    output_dir=os.path.join(tmp, "sim"))
            self.assertEqual([x.plugin for x in r.runs], ["pc-profile"])
            rep = r.report("pc-profile")
            self.assertEqual([k.kernel.split("(")[0] for k in rep.kernels], ["scale"])
            self.assertEqual(rep.unattributed, {})


if __name__ == "__main__":
    unittest.main()
