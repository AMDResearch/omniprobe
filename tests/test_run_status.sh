#!/bin/bash
################################################################################
# Structured run status: OMNIPROBE_STATUS_FILE (ft_structured-run-status).
#
# A caller that sets OMNIPROBE_STATUS_FILE gets JSON lines saying what the
# launcher and the interceptor did, so it need not match log text. Format:
# docs/run-status.md. Each check names its acceptance criterion.
#
# Must never print the string run_all_tests.sh treats as a whole-suite skip marker.
################################################################################

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/test_common.sh"

check_omniprobe

K="${BUILD_DIR}/tests/test_kernels"
WORK="$OUTPUT_DIR/run_status"
rm -rf "$WORK"; mkdir -p "$WORK"
check_kernel "$K/python_handler_test"
APP=("$K/python_handler_test" 1 2 1024 1)

echo "================================================================================"
echo "Structured run status (OMNIPROBE_STATUS_FILE)"
echo "================================================================================"

begin() { TESTS_RUN=$((TESTS_RUN + 1)); echo -e "\n${YELLOW}[TEST $TESTS_RUN]${NC} $1"; }
pass() { echo -e "  ${GREEN}✓ PASS${NC} - $1"; TESTS_PASSED=$((TESTS_PASSED + 1)); }
fail() { echo -e "  ${RED}✗ FAIL${NC} - $1"; TESTS_FAILED=$((TESTS_FAILED + 1)); }

# run <name> <omniprobe args...>: status file $WORK/<name>.status, log <name>.log, sets STATUS.
run() {
    local name="$1"; shift
    OMNIPROBE_STATUS_FILE="$WORK/$name.status" ROCR_VISIBLE_DEVICES="$ROCR_VISIBLE_DEVICES" \
        timeout -k 5 120 "$OMNIPROBE" "$@" > "$WORK/$name.log" 2>&1
    STATUS=$?
}

# check <name> <python expression>: evaluated with `recs` (every record of
# $WORK/<name>.status, in order) and `ev(event)` (the records of one event).
# Prints OK or the reason; a line that is not JSON fails the check.
check() {
    python3 -I - "$WORK/$1.status" "$2" <<'PY'
import json, sys
path, expr = sys.argv[1], sys.argv[2]
try:
    lines = open(path).read().splitlines()
except OSError as e:
    print(f"no status file ({e.strerror})"); sys.exit()
try:
    recs = [json.loads(l) for l in lines]
except ValueError as e:
    print(f"not JSON lines: {e}"); sys.exit()
if any(r.get("v") != 1 or "event" not in r or "pid" not in r for r in recs):
    print("a record lacks v=1, event or pid"); sys.exit()
ev = lambda name: [r for r in recs if r["event"] == name]
try:
    ok = eval("(" + expr + ")")
except Exception as e:
    ok = False
    print(f"{type(e).__name__}: {e}; ", end="")
print("OK" if ok else "BAD: " + " | ".join(l[:160] for l in lines))
PY
}

verdict() {   # verdict <check output> <what passed>
    if [ "$1" = OK ]; then pass "$2"; else fail "$1"; fi
}

# --- AC-1: no OMNIPROBE_STATUS_FILE: nothing written, behaviour unchanged ---
begin "AC-1: no_env_var_no_file"
( cd "$WORK" && env -u OMNIPROBE_STATUS_FILE ROCR_VISIBLE_DEVICES="$ROCR_VISIBLE_DEVICES" \
      timeout -k 5 120 "$OMNIPROBE" -i -a MemoryAnalysis -- "${APP[@]}" > "$WORK/no_env.log" 2>&1 )
rc=$?
extra="$(ls "$WORK" | grep -v '^no_env.log$')"
if [ "$rc" -eq 0 ] && grep -q "2 dispatches, 0 wrong results" "$WORK/no_env.log" && [ -z "$extra" ]; then
    pass "exit 0, kernels correct, no file created"
else
    fail "exit $rc, files created: '${extra}'; see $WORK/no_env.log"
fi

# --- AC-2: a normal run ---------------------------------------------------------
begin "AC-2: normal_run"
run normal -i -a MemoryAnalysis -- "${APP[@]}"
out="$(check normal 'recs[0]["event"] == "launcher" and len(ev("interceptor_loaded")) == 1
    and len(ev("interceptor_end")) == 1 and ev("interceptor_end")[0]["uninstrumented"] == {}
    and ev("interceptor_end")[0]["kernel_filter"] is None and ev("interceptor_end")[0]["kerneldb_failures"] == 0
    and ev("interceptor_end")[0]["dispatch_spec_error"] is None
    and not ev("kerneldb_failed") and not ev("launcher_error") and not ev("kernel_uninstrumented")
    and ev("interceptor_loaded")[0]["pid"] != recs[0]["pid"]')"
[ "$STATUS" -eq 0 ] || out="exit $STATUS; $out"
verdict "$out" "launcher, interceptor_loaded, interceptor_end; nothing else"

# A second run into the same file replaces it (the launcher truncates).
begin "AC-2: rerun_replaces_file"
run normal -i -a MemoryAnalysis -- "${APP[@]}"
verdict "$(check normal 'len(ev("launcher")) == 1 and len(ev("interceptor_end")) == 1')" "one run's records"

# --- AC-2: a kernel without an instrumented clone -------------------------------
begin "AC-2: uninstrumented_kernel"
HIPCC="${ROCM_PATH:-/opt/rocm-7.2.0}/bin/hipcc"
[ -x "$HIPCC" ] || HIPCC="$(command -v hipcc)"
ARCH="$(rocminfo 2>/dev/null | sed -n 's/^ *Name: *\(gfx[0-9a-z]*\) *$/\1/p' | head -1)"
cat > "$WORK/plain.hip" <<'HIP'
#include <hip/hip_runtime.h>
__global__ void plain_kernel(int* d) { d[threadIdx.x] = 1; }
int main() { int* d; (void)hipMalloc(&d, 256); plain_kernel<<<1, 64>>>(d); plain_kernel<<<1, 64>>>(d);
             plain_kernel<<<1, 64>>>(d); (void)hipDeviceSynchronize(); return 0; }
HIP
"$HIPCC" --offload-arch="${ARCH:-gfx90a}" "$WORK/plain.hip" -o "$WORK/plain" > "$WORK/plain_build.log" 2>&1
run uninstrumented -i -a MemoryAnalysis -- "$WORK/plain"
verdict "$(check uninstrumented '[r["kernel"] for r in ev("kernel_uninstrumented")] == ["plain_kernel(int*) [clone .kd]"]
    and ev("interceptor_end")[0]["uninstrumented"] == {"plain_kernel(int*) [clone .kd]": 3}')" \
    "one kernel_uninstrumented record, 3 dispatches in interceptor_end"

# --- AC-3: kernelDB cannot run llvm-objdump --------------------------------------
# The launcher replaces a ROCM_PATH without llvm-objdump, so take its environment
# (--env-dump) and run the application directly, as an older launcher would.
begin "AC-3: missing_objdump"
NOTOOL="$WORK/rocm_without_objdump"
mkdir -p "$NOTOOL/llvm/bin"
DUMP="$("$OMNIPROBE" -i -a MemoryAnalysis --env-dump -- true 2>/dev/null | grep 'LOGDUR_HANDLERS=' | tail -1)"
if [ -z "$DUMP" ]; then
    fail "no environment from --env-dump"
else
    # shellcheck disable=SC2086
    env $DUMP ROCM_PATH="$NOTOOL" OMNIPROBE_STATUS_FILE="$WORK/missing_objdump.status" \
        ROCR_VISIBLE_DEVICES="$ROCR_VISIBLE_DEVICES" timeout -k 5 120 "${APP[@]}" > "$WORK/missing_objdump.log" 2>&1
    rc=$?
    out="$(check missing_objdump 'not ev("launcher") and len(ev("interceptor_loaded")) == 1
        and len(ev("kerneldb_failed")) == len({r["code_object"] for r in ev("kerneldb_failed")}) >= 1
        and ev("kerneldb_failed")[0]["objdump"] == sys.argv[1].rsplit("/", 1)[0] + "/rocm_without_objdump/llvm/bin/llvm-objdump"
        and ev("kerneldb_failed")[0]["objdump_exists"] is False
        and ev("kerneldb_failed")[0]["code_object"] and ev("kerneldb_failed")[0]["error"]
        and ev("interceptor_end")[0]["kerneldb_failures"] == len(ev("kerneldb_failed"))')"
    [ "$rc" -eq 0 ] || out="exit $rc; $out"
    verdict "$out" "kerneldb_failed, objdump_exists=false"
fi

# An llvm-objdump that exists but fails.
begin "AC-3: failing_objdump"
FAKE="$WORK/fake_rocm"
mkdir -p "$FAKE/llvm/bin"
printf '#!/bin/sh\nexit 1\n' > "$FAKE/llvm/bin/llvm-objdump"
chmod +x "$FAKE/llvm/bin/llvm-objdump"
ROCM_PATH="$FAKE" run failing_objdump -i -a MemoryAnalysis -- "${APP[@]}"
verdict "$(check failing_objdump 'ev("kerneldb_failed") and ev("kerneldb_failed")[0]["objdump_exists"] is True
    and ev("kerneldb_failed")[0]["objdump"].endswith("fake_rocm/llvm/bin/llvm-objdump")')" \
    "kerneldb_failed, objdump_exists=true"

# --- AC-4: the interceptor does not load ----------------------------------------
begin "AC-4: interceptor_not_loaded"
run not_loaded -i -a MemoryAnalysis -- env -u LD_PRELOAD "${APP[@]}"
verdict "$(check not_loaded 'len(ev("launcher")) == 1 and not ev("interceptor_loaded") and not ev("interceptor_end")')" \
    "launcher record, no interceptor_loaded"

# --- AC-5: -k matching nothing --------------------------------------------------
begin "AC-5: kernel_filter_matched_nothing"
run filter_missed -i -a MemoryAnalysis -k no_such_kernel_xyz -- "${APP[@]}"
verdict "$(check filter_missed 'ev("interceptor_end")[0]["kernel_filter"] == "no_such_kernel_xyz"
    and ev("interceptor_end")[0]["kernel_filter_matched"] == 0
    and len(ev("interceptor_end")[0]["kernel_filter_excluded"]) >= 1
    and all(n >= 1 for n in ev("interceptor_end")[0]["kernel_filter_excluded"].values())')" \
    "kernel_filter, matched 0, excluded kernels with counts"

begin "AC-5: kernel_filter_matched"
run filter_hit -i -a MemoryAnalysis -k . -- "${APP[@]}"
verdict "$(check filter_hit 'ev("interceptor_end")[0]["kernel_filter"] == "."
    and ev("interceptor_end")[0]["kernel_filter_matched"] >= 2
    and ev("interceptor_end")[0]["kernel_filter_excluded"] == {}')" "matched counted"

# --- AC-6: a bad -d --------------------------------------------------------------
begin "AC-6: bad_dispatch_spec_launcher"
run bad_spec -i -a MemoryAnalysis -d 5x -- "${APP[@]}"
out="$(check bad_spec 'recs[0]["event"] == "launcher" and len(ev("launcher_error")) == 1
    and ev("launcher_error")[0]["kind"] == "dispatch_spec" and "5x" in ev("launcher_error")[0]["message"]
    and not ev("interceptor_loaded")')"
[ "$STATUS" -eq 2 ] || out="exit $STATUS; $out"
verdict "$out" "exit 2, launcher_error kind dispatch_spec"

begin "AC-6: bad_dispatch_spec_runtime"
if [ -n "$DUMP" ]; then
    # shellcheck disable=SC2086
    env $DUMP LOGDUR_DISPATCHES=5x OMNIPROBE_STATUS_FILE="$WORK/bad_spec_env.status" \
        ROCR_VISIBLE_DEVICES="$ROCR_VISIBLE_DEVICES" timeout -k 5 120 "${APP[@]}" > "$WORK/bad_spec_env.log" 2>&1
    verdict "$(check bad_spec_env 'ev("interceptor_end")[0]["dispatch_spec_error"] is not None
        and "5x" in ev("interceptor_end")[0]["dispatch_spec_error"]')" "interceptor_end dispatch_spec_error"
else
    fail "no environment from --env-dump"
fi

# --- AC-7: PythonHandler configuration errors -----------------------------------
begin "AC-7: python_handler_unset"
OMNIPROBE_PYTHON_HANDLER= run py_unset -i -a PythonHandler -- "${APP[@]}"
out="$(check py_unset 'len(ev("launcher_error")) == 1 and ev("launcher_error")[0]["kind"] == "python_handler"
    and "OMNIPROBE_PYTHON_HANDLER" in ev("launcher_error")[0]["message"]')"
[ "$STATUS" -eq 1 ] || out="exit $STATUS; $out"
verdict "$out" "exit 1, launcher_error kind python_handler"

begin "AC-7: python_handler_unusable"
printf 'x = 1\n' > "$WORK/no_functions.py"
OMNIPROBE_PYTHON_HANDLER="$WORK/no_functions.py" run py_unusable -i -a PythonHandler -- "${APP[@]}"
out="$(check py_unusable 'len(ev("interceptor_loaded")) == 1 and len(ev("handler_error")) == 1
    and "PythonHandler" in ev("handler_error")[0]["message"] and not ev("interceptor_end")')"
[ "$STATUS" -eq 1 ] || out="exit $STATUS; $out"
verdict "$out" "exit 1, handler_error from the interceptor"

begin "AC-7: unknown_analyzer"
run bad_analyzer -i -a MemoryAnalyss -- "${APP[@]}"
verdict "$(check bad_analyzer 'ev("launcher_error") and ev("launcher_error")[0]["kind"] == "analyzer"')" \
    "launcher_error kind analyzer"

# --- AC-8: more than one instrumented process writes the file -------------------
begin "AC-8: concurrent_writers"
run concurrent -i -a MemoryAnalysis -- sh -c "\"$WORK/plain\" & \"$WORK/plain\" & \"$WORK/plain\" & wait"
verdict "$(check concurrent 'len(ev("launcher")) == 1 and len({r["pid"] for r in ev("interceptor_loaded")}) == 3
    and len({r["pid"] for r in ev("interceptor_end")}) == 3
    and len({r["pid"] for r in ev("kernel_uninstrumented")}) == 3')" \
    "3 processes, each loaded/uninstrumented/end, every line intact"

# --- AC-12: review fixes (2026-12-07) -------------------------------------------
# An unwritable status file changes nothing the application or the caller sees
# on stdout; the launcher warns once, on stderr.
begin "AC-12: unwritable_status_file"
OMNIPROBE_STATUS_FILE=/nonexistent/dir/x ROCR_VISIBLE_DEVICES="$ROCR_VISIBLE_DEVICES" \
    timeout -k 5 120 "$OMNIPROBE" -i -a MemoryAnalysis -- "${APP[@]}" > "$WORK/unwritable.out" 2> "$WORK/unwritable.err"
rc=$?
n_warn=$(grep -c "cannot write OMNIPROBE_STATUS_FILE" "$WORK/unwritable.err")
if [ "$rc" -eq 0 ] && cat "$WORK/unwritable.out" "$WORK/unwritable.err" | grep -q "2 dispatches, 0 wrong results" \
   && ! grep -q "OMNIPROBE_STATUS_FILE" "$WORK/unwritable.out" && [ "$n_warn" -eq 1 ]; then
    pass "exit 0, kernels correct, one warning on stderr, none on stdout"
else
    fail "exit $rc, stderr warnings $n_warn, stdout mentions it: $(grep -c OMNIPROBE_STATUS_FILE "$WORK/unwritable.out")"
fi

# Quotes and backslashes survive the C++ writer: -k 'a\"b\\d' (an ECMAScript regex).
begin "AC-12: escaping_round_trip"
run escaping -i -a MemoryAnalysis -k 'a\"b\\d' -- "${APP[@]}"
verdict "$(check escaping 'ev("interceptor_end")[0]["kernel_filter"] == r"a\"b\\d"')" "kernel_filter round-trips"

# Invalid UTF-8 in a field (here the objdump path, from ROCM_PATH): the file is still UTF-8.
begin "AC-12: non_utf8_field"
BADDIR="$WORK/rocm_$(printf '\377\376')x"
mkdir -p "$BADDIR/llvm/bin"
if [ -n "$DUMP" ]; then
    # shellcheck disable=SC2086
    env $DUMP ROCM_PATH="$BADDIR" OMNIPROBE_STATUS_FILE="$WORK/non_utf8.status" \
        ROCR_VISIBLE_DEVICES="$ROCR_VISIBLE_DEVICES" timeout -k 5 120 "${APP[@]}" > "$WORK/non_utf8.log" 2>&1
    out="$(python3 -I - "$WORK/non_utf8.status" <<'PY2'
import json, sys
try:
    text = open(sys.argv[1], "rb").read().decode("utf-8")
except UnicodeDecodeError as e:
    print(f"not UTF-8: {e}"); sys.exit()
f = [json.loads(l) for l in text.splitlines() if json.loads(l)["event"] == "kerneldb_failed"]
print("OK" if f and "�" in f[0]["objdump"] and f[0]["objdump"].endswith("x/llvm/bin/llvm-objdump") else f"BAD {f[:1]}")
PY2
)"
    verdict "$out" "valid UTF-8, invalid bytes replaced by U+FFFD"
else
    fail "no environment from --env-dump"
fi

# stderr summary and status file agree on the number of failed code objects.
begin "AC-12: kerneldb_failures_agree"
n_rec=$(grep -c '"event": "kerneldb_failed"' "$WORK/failing_objdump.status")
n_sum=$(sed -n 's/.*kernelDB failed on \([0-9]*\) code object.*/\1/p' "$WORK/failing_objdump.log")
if [ "$n_rec" -ge 1 ] && [ "$n_sum" = "$n_rec" ]; then
    pass "$n_rec code object(s) in both"
else
    fail "status file $n_rec, stderr summary '${n_sum}'"
fi

# Launcher usage errors (argparse) are launcher_error kind usage, not silence.
begin "AC-12: usage_error"
run usage -i -a MemoryAnalysis --no-such-option -- "${APP[@]}"
out="$(check usage 'len(ev("launcher_error")) == 1 and ev("launcher_error")[0]["kind"] == "usage"
    and "no-such-option" in ev("launcher_error")[0]["message"]')"
[ "$STATUS" -eq 2 ] || out="exit $STATUS; $out"
verdict "$out" "exit 2, launcher_error kind usage"

# 8 processes, each dispatching 48 uninstrumented kernels 3 times, all at once.
begin "AC-12: concurrent_writers_many"
cat > "$WORK/many.hip" <<'HIP'
#include <hip/hip_runtime.h>
template <int N> __global__ void k(int* d) { d[threadIdx.x] = N; }
template <int N> void launch(int* d) { if constexpr (N > 0) { k<N><<<1, 64>>>(d); launch<N - 1>(d); } }
int main() { int* d; (void)hipMalloc(&d, 256); for (int i = 0; i < 3; i++) launch<48>(d);
             (void)hipDeviceSynchronize(); return 0; }
HIP
"$HIPCC" --offload-arch="${ARCH:-gfx90a}" -std=c++17 "$WORK/many.hip" -o "$WORK/many" > "$WORK/many_build.log" 2>&1
run many -i -a MemoryAnalysis -- sh -c 'for i in 1 2 3 4 5 6 7 8; do "$0" & done; wait' "$WORK/many"
verdict "$(check many 'len({r["pid"] for r in ev("interceptor_loaded")}) == 8
    and len({r["pid"] for r in ev("interceptor_end")}) == 8
    and len(ev("kernel_uninstrumented")) == 8 * 48
    and all(len(e["uninstrumented"]) == 48 and set(e["uninstrumented"].values()) == {3} for e in ev("interceptor_end"))
    and sum(sum(e["uninstrumented"].values()) for e in ev("interceptor_end")) == 8 * 48 * 3')" \
    "8 processes x 48 kernels: every line parses, counts sum to 1152"

print_summary
