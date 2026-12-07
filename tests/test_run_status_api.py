"""Unit tests for RunStatus and OmniprobeRunError (ft_structured-run-status).

The omniprobe CLI is replaced by a stand-in that writes the -o file and the
records of OMNIPROBE_STATUS_FILE, so these need neither a GPU nor a build.
Format of the records: docs/run-status.md.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "omniprobe"))

import api  # noqa: E402

# Looked up by name, so that against an API without them each test fails on its own.
RunStatus = getattr(api, "RunStatus", None)
OmniprobeRunError = getattr(api, "OmniprobeRunError", None)
KernelDBFailure = getattr(api, "KernelDBFailure", None)
LauncherError = getattr(api, "LauncherError", None)


def rec(event, pid=200, **fields):
    return {"v": 1, "event": event, "pid": pid, **fields}


LAUNCHER = rec("launcher", pid=100)
LOADED = rec("interceptor_loaded")


def end(pid=200, **fields):
    base = {"uninstrumented": {}, "kernel_filter": None, "kernel_filter_matched": 0,
            "kernel_filter_excluded": {}, "kerneldb_failures": 0, "dispatch_spec_error": None}
    return rec("interceptor_end", pid=pid, **{**base, **fields})


def fake_cli(records=None, payload="[]", returncode=0, log=""):
    """subprocess.run stand-in: writes *payload* to -o and *records* to the status file.

    records=None writes no status file, as an Omniprobe without the channel.
    """
    seen = {}

    def run(args, **kwargs):
        env = kwargs.get("env") or {}
        seen["status_file"] = env.get("OMNIPROBE_STATUS_FILE")
        Path(args[args.index("-o") + 1]).write_text(payload)
        if records is not None and seen["status_file"]:
            Path(seen["status_file"]).write_text("".join(json.dumps(r) + "\n" for r in records))
        return MagicMock(returncode=returncode, stdout="", stderr=log)

    run.seen = seen
    return run


SPLIT_SUMMARY_LOG = (
    "omniprobe: WARNING: 1 kernel(s) ran uninstrumented because no instrumented clone was found; "
    "they are missing from the analysis:\n"
    "  a(int*) [clone .kd] (2 dispatch"  # split by another writer
    "Runner shutting down\n"
)


class TestRunStatus(unittest.TestCase):

    @patch("shutil.which", return_value="/usr/bin/omniprobe")
    def setUp(self, mock_which):
        self.op = api.Omniprobe()

    def run_memory(self, **kw):
        cli = fake_cli(**kw)
        with patch("subprocess.run", side_effect=cli):
            result = self.op.analyze_memory("./app")
        return result, cli

    def test_exports(self):
        for name in ("RunStatus", "OmniprobeRunError", "KernelDBFailure", "LauncherError"):
            self.assertIn(name, api.__all__)
        self.assertTrue(issubclass(OmniprobeRunError, RuntimeError))

    def test_status_file_is_set_and_removed(self):
        _, cli = self.run_memory(records=[LAUNCHER, LOADED, end()])
        path = cli.seen["status_file"]
        self.assertTrue(path)
        self.assertFalse(Path(path).exists())

    def test_no_status_file_means_unknown(self):
        r, _ = self.run_memory(records=None)
        self.assertIsInstance(r.status, RunStatus)
        self.assertFalse(r.status.channel)
        self.assertFalse(r.status.interceptor_loaded)
        self.assertFalse(r.status.interceptor_finished)
        self.assertEqual(r.status.records, [])

    def test_normal_run(self):
        r, _ = self.run_memory(records=[LAUNCHER, LOADED, end()])
        s = r.status
        self.assertEqual((s.channel, s.interceptor_loaded, s.interceptor_finished), (True, True, True))
        self.assertEqual((s.launcher_errors, s.handler_errors, s.kerneldb_failures), ([], [], []))
        self.assertEqual(s.uninstrumented_kernels, {})
        self.assertIsNone(s.kernel_filter)
        self.assertIsNone(s.dispatch_spec_error)
        self.assertEqual(len(s.records), 3)

    def test_interceptor_not_loaded(self):
        r, _ = self.run_memory(records=[LAUNCHER])
        self.assertTrue(r.status.channel)
        self.assertFalse(r.status.interceptor_loaded)
        self.assertFalse(r.status.interceptor_finished)

    def test_uninstrumented_from_status_not_log(self):
        records = [LAUNCHER, LOADED, rec("kernel_uninstrumented", kernel="a(int*) [clone .kd]"),
                   end(uninstrumented={"a(int*) [clone .kd]": 2})]
        r, _ = self.run_memory(records=records, log=SPLIT_SUMMARY_LOG)
        self.assertEqual(r.status.uninstrumented_kernels, {"a(int*) [clone .kd]": 2})
        self.assertEqual(r.uninstrumented_kernels, {"a(int*) [clone .kd]": 2})

    def test_died_before_end(self):
        records = [LAUNCHER, LOADED, rec("kernel_uninstrumented", kernel="a(int*) [clone .kd]")]
        r, _ = self.run_memory(records=records)
        self.assertTrue(r.status.interceptor_loaded)
        self.assertFalse(r.status.interceptor_finished)
        self.assertEqual(r.status.uninstrumented_kernels, {"a(int*) [clone .kd]": 1})

    def test_kerneldb_failure(self):
        f = rec("kerneldb_failed", code_object="/tmp/fileX", error="Command failed with return code: 32512",
                objdump="/opt/rocm/llvm/bin/llvm-objdump", objdump_exists=False)
        r, _ = self.run_memory(records=[LAUNCHER, LOADED, f, end(kerneldb_failures=1)])
        self.assertEqual(r.status.kerneldb_failures, [KernelDBFailure(
            code_object="/tmp/fileX", error="Command failed with return code: 32512",
            objdump="/opt/rocm/llvm/bin/llvm-objdump", objdump_exists=False)])

    def test_kernel_filter_matched_nothing(self):
        e = end(kernel_filter="nomatch", kernel_filter_excluded={"k(int*) [clone .kd]": 3})
        r, _ = self.run_memory(records=[LAUNCHER, LOADED, e])
        s = r.status
        self.assertEqual((s.kernel_filter, s.kernel_filter_matched), ("nomatch", 0))
        self.assertEqual(s.kernel_filter_excluded, {"k(int*) [clone .kd]": 3})

    def test_dispatch_spec_error_at_runtime(self):
        e = end(dispatch_spec_error="invalid dispatch spec '5x': bad")
        r, _ = self.run_memory(records=[LAUNCHER, LOADED, e])
        self.assertEqual(r.status.dispatch_spec_error, "invalid dispatch spec '5x': bad")

    def test_launcher_error_raises_with_status(self):
        records = [LAUNCHER, rec("launcher_error", pid=100, kind="python_handler", message="set it")]
        with self.assertRaises(OmniprobeRunError) as ctx:
            self.run_memory(records=records, returncode=1, log="omniprobe: ERROR: set it")
        err = ctx.exception
        self.assertIsInstance(err, RuntimeError)
        self.assertEqual(err.returncode, 1)
        self.assertEqual(err.status.launcher_errors, [LauncherError(kind="python_handler", message="set it")])
        self.assertIn("set it", str(err))

    def test_handler_error(self):
        records = [LAUNCHER, LOADED, rec("handler_error", message="PythonHandler: no functions")]
        with self.assertRaises(OmniprobeRunError) as ctx:
            self.run_memory(records=records, returncode=1)
        self.assertEqual(ctx.exception.status.handler_errors, ["PythonHandler: no functions"])

    def test_nonzero_exit_without_channel(self):
        with self.assertRaises(OmniprobeRunError) as ctx:
            self.run_memory(records=None, returncode=3, log="boom")
        self.assertEqual(ctx.exception.returncode, 3)
        self.assertFalse(ctx.exception.status.channel)

    def test_several_processes(self):
        records = [LAUNCHER,
                   rec("interceptor_loaded", pid=201), rec("interceptor_loaded", pid=202),
                   end(pid=201, uninstrumented={"a": 2}, kernel_filter="k", kernel_filter_matched=1),
                   end(pid=202, uninstrumented={"a": 1, "b": 4}, kernel_filter="k", kernel_filter_matched=2,
                       kernel_filter_excluded={"c": 1})]
        r, _ = self.run_memory(records=records)
        s = r.status
        self.assertTrue(s.interceptor_finished)
        self.assertEqual(s.uninstrumented_kernels, {"a": 3, "b": 4})
        self.assertEqual((s.kernel_filter, s.kernel_filter_matched, s.kernel_filter_excluded), ("k", 3, {"c": 1}))

    def test_one_process_unfinished(self):
        records = [LAUNCHER, rec("interceptor_loaded", pid=201), rec("interceptor_loaded", pid=202),
                   end(pid=201)]
        r, _ = self.run_memory(records=records)
        self.assertFalse(r.status.interceptor_finished)

    def test_unknown_events_and_versions_are_skipped(self):
        records = [LAUNCHER, LOADED, rec("something_new", detail=1),
                   {"v": 2, "event": "interceptor_end", "pid": 200}, end()]
        r, _ = self.run_memory(records=records)
        self.assertTrue(r.status.interceptor_finished)
        self.assertEqual(len(r.status.records), 5)

    def test_every_result_has_status(self):
        records = [LAUNCHER, LOADED, end()]
        for method in ("analyze_memory", "analyze_basic_blocks", "analyze_heatmap",
                       "log_addresses", "log_basic_blocks"):
            with patch("subprocess.run", side_effect=fake_cli(records=records, payload="")):
                r = getattr(self.op, method)("./app")
            self.assertTrue(r.status.interceptor_finished, method)

    def test_from_file(self):
        self.assertFalse(RunStatus.from_file("/nonexistent/omniprobe.status").channel)


class TestRunStatusRobustness(unittest.TestCase):
    """A corrupt status file degrades, it never raises (review of 2026-12-07)."""

    def write(self, data: bytes) -> str:
        import tempfile
        f = tempfile.NamedTemporaryFile(suffix=".status", delete=False)
        f.write(data)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    def lines(self, *records) -> bytes:
        return b"".join(json.dumps(r).encode() + b"\n" for r in records)

    def test_non_utf8_byte_in_a_record(self):
        bad = b'{"v": 1, "event": "kerneldb_failed", "pid": 200, "code_object": "/tmp/f\xff", ' \
              b'"error": "e", "objdump": "/x/llvm-objdump", "objdump_exists": false}\n'
        s = RunStatus.from_file(self.write(self.lines(LAUNCHER, LOADED) + bad + self.lines(end())))
        self.assertTrue(s.interceptor_finished)
        self.assertEqual(s.kerneldb_failures[0].code_object, "/tmp/f\ufffd")

    def test_non_utf8_with_failed_run_still_raises_run_error(self):
        @patch("shutil.which", return_value="/usr/bin/omniprobe")
        def make(_):
            return api.Omniprobe()
        op = make()

        def run(args, **kwargs):
            Path(kwargs["env"]["OMNIPROBE_STATUS_FILE"]).write_bytes(
                self.lines(LAUNCHER) + b'{"v": 1, "event": "launcher_error", "pid": 100, '
                b'"kind": "config", "message": "bad \xfe"}\n')
            return MagicMock(returncode=1, stdout="", stderr="omniprobe: ERROR: bad")
        with patch("subprocess.run", side_effect=run):
            with self.assertRaises(OmniprobeRunError) as ctx:
                op.analyze_memory("./app")
        self.assertEqual(ctx.exception.status.launcher_errors[0].message, "bad \ufffd")

    def test_malformed_json_line_is_skipped(self):
        s = RunStatus.from_file(self.write(self.lines(LAUNCHER, LOADED) + b"{not json\n" + self.lines(end())))
        self.assertTrue(s.interceptor_finished)

    def test_partial_last_line(self):
        data = self.lines(LAUNCHER, LOADED) + b'{"v": 1, "event": "interceptor_end", "pid": 2'
        s = RunStatus.from_file(self.write(data))
        self.assertTrue(s.interceptor_loaded)
        self.assertFalse(s.interceptor_finished)

    def test_wrong_typed_fields_skip_the_record(self):
        records = [LAUNCHER, LOADED,
                   end(uninstrumented=None),
                   end(kernel_filter_matched="x"),
                   end(kernel_filter_excluded={"k": "many"}),
                   rec("interceptor_loaded", pid=[1]),
                   rec("kerneldb_failed", code_object=3, error="e", objdump="o", objdump_exists=False),
                   rec("launcher_error", pid=100, kind=None, message="m"),
                   rec("kernel_uninstrumented", kernel={"a": 1}),
                   rec("handler_error", message=7),
                   end(uninstrumented={"good": 2})]
        s = RunStatus.from_records(records)
        self.assertEqual(s.uninstrumented_kernels, {"good": 2})
        self.assertEqual(s.kernel_filter_matched, 0)
        self.assertEqual((s.kerneldb_failures, s.launcher_errors, s.handler_errors), ([], [], []))
        self.assertTrue(s.interceptor_finished)
        self.assertEqual(len(s.records), len(records))

    def test_records_that_are_not_objects(self):
        s = RunStatus.from_file(self.write(self.lines(LAUNCHER, [1, 2], "x", None, LOADED, end())))
        self.assertTrue(s.interceptor_finished)

    def test_unknown_version_only(self):
        s = RunStatus.from_file(self.write(self.lines({"v": 7, "event": "launcher", "pid": 1})))
        self.assertFalse(s.channel)

    def test_from_records_never_raises(self):
        self.assertIsInstance(RunStatus.from_records(None), RunStatus)
        self.assertIsInstance(RunStatus.from_records([object()]), RunStatus)


if __name__ == "__main__":
    unittest.main()
