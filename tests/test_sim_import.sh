#!/bin/bash
################################################################################
# omniprobe-sim-import: offline import of simulator results (ft_sim-import).
#
# Needs no GPU: the inputs are committed fixtures in tests/sim_import/ (a
# rocjitsu l2-miss run of fixture_app.cpp, its gfx90a code object, and a
# synthetic envelope-1 file derived from them; regen-fixtures.sh rebuilds them).
# Numbers asserted below are exact: the fixtures are fixed files.
#
# Lines start with PASS/FAIL and carry the dossier's criterion id in brackets,
# which .agents/workflows/*/ft_sim-import/acceptance.sh greps for.
################################################################################

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/test_common.sh"

FIX="${SCRIPT_DIR}/sim_import"
TOOL="${SIM_IMPORT:-}"
for cand in "${OMNIPROBE_ROOT}/tools/sim_import/omniprobe-sim-import" "${OMNIPROBE_ROOT}/bin/omniprobe-sim-import"; do
    [ -z "$TOOL" ] && [ -x "$cand" ] && TOOL="$cand"
done
if [ -z "$TOOL" ]; then
    echo "SKIP: omniprobe-sim-import not built under ${OMNIPROBE_ROOT} (nlohmann_json missing?)"
    exit 0
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/test-sim-import-XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

echo "================================================================================"
echo "Simulator results import"
echo "================================================================================"
echo "Tool:     $TOOL"
echo "Fixtures: $FIX"
echo "================================================================================"

check() {   # check AC-ID "name" command...
    local ac="$1" name="$2"; shift 2
    TESTS_RUN=$((TESTS_RUN + 1))
    local out
    if out=$("$@" 2>&1); then
        TESTS_PASSED=$((TESTS_PASSED + 1))
        echo "PASS [$ac] $name"
    else
        TESTS_FAILED=$((TESTS_FAILED + 1))
        echo "FAIL [$ac] $name"
        echo "$out" | sed 's/^/    /' | head -20
    fi
}

# Assertions over the JSON report: python3 -c "<asserts>" report.json
pyassert() { python3 -I -c "import json,sys; r=json.load(open(sys.argv[1])); $1" "$2"; }

L2="$FIX/fixture.l2miss.jsonl"
ENV="$FIX/fixture.envelope.jsonl"
CO="$FIX/fixture_gfx90a.hsaco"

"$TOOL" "$L2" --co "$CO" -t json -o "$WORK/l2.json" 2>"$WORK/l2.err"; rc=$?
check AC-2 "l2-miss fixture imports (exit 0)" test $rc -eq 0
check AC-2 "JSON schema and matched code object" pyassert '
assert r["schema"] == "omniprobe.sim_import.v1", r["schema"]
assert r["input"]["reader"] == "adapter:l2_miss.v1"
cos = [c for c in r["code_objects"] if c["referenced"]]
assert len(cos) == 1 and cos[0]["status"] == "matched", cos' "$WORK/l2.json"
check AC-2 "PC 0x1ecc is strided_copy line 10:18, global_load_dword, 2048 misses" pyassert '
k = {k["kernel"].split("(")[0]: k for k in r["kernels"]}["strided_copy"]
s = {(x["pc"], x["kind"]): x for x in k["sites"]}[("0x1ecc", "load")]
assert s["attribution"] == "ok" and s["pc_is"] == "elf_vaddr", s
assert s["source_file"].endswith("fixture_app.cpp") and s["line"] == 10 and s["column"] == 18, s
assert s["isa"] == "global_load_dword" and s["disassembly"] == "global_load_dword v2, v[2:3], off", s
assert s["metrics"]["misses"] == 2048 and s["metrics"]["hits"] == 63488, s
assert k["totals"]["misses"] == 4096 and k["dispatches"] == 1, k["totals"]' "$WORK/l2.json"
check AC-2 "scale: load and store of line 17 form one sharing group" pyassert '
k = {k["kernel"].split("(")[0]: k for k in r["kernels"]}["scale"]
assert len(k["groups"]) == 1 and sorted(m["pc"] for m in k["groups"][0]["members"]) == ["0x1f54", "0x1f64"], k["groups"]
line = [l for l in k["lines"] if l["line"] == 17][0]
assert line["kinds"] == ["load", "store"] and line["metrics"]["misses"] == 2048, line' "$WORK/l2.json"
check AC-2 "nothing unattributed; missing summary is reported" pyassert '
assert r["unattributed"] == {}, r["unattributed"]
assert any("no summary record" in w for w in r["input"]["warnings"]), r["input"]["warnings"]' "$WORK/l2.json"

"$TOOL" "$L2" --co "$CO" -t json > "$WORK/stdout.json" 2>/dev/null
check AC-2 "JSON on stdout is clean (kernelDB chatter goes to stderr)" pyassert 'assert r["kernels"]' "$WORK/stdout.json"

"$TOOL" "$L2" --co "$CO" > "$WORK/l2.txt" 2>/dev/null
check AC-2 "text report shows the attributed instruction" \
    grep -qE '0x1ecc +load +2048 .*fixture_app.cpp:10:18 +global_load_dword v2, v\[2:3\], off' "$WORK/l2.txt"
"$TOOL" "$L2" --co "$CO" --by line > "$WORK/l2-line.txt" 2>/dev/null
check AC-2 "--by line rolls up per source line" grep -qE 'fixture_app.cpp:10 +4096 ' "$WORK/l2-line.txt"

"$TOOL" "$L2" -t json -o "$WORK/noco.json" 2>/dev/null
check AC-2 "without --co every site is unattributed, none dropped" pyassert '
u = r["unattributed"]["no_matching_code_object"]
assert u["sites"] == sum(len(k["sites"]) for k in r["kernels"]) and u["misses"] == 6144, u' "$WORK/noco.json"

printf '{"schema":"rocjitsu.l2_miss.v1","record":"l2"}\nnot json\n' > "$WORK/bad.jsonl"
"$TOOL" "$WORK/bad.jsonl" > /dev/null 2> "$WORK/bad.err"; rc=$?
check AC-2 "malformed input: exit 1, error names line 2" bash -c "[ $rc -eq 1 ] && grep -q 'bad.jsonl:2: invalid JSON' '$WORK/bad.err'"
echo '{"schema":"rocjitsu.instruction_mix.v1","record":"dispatch"}' > "$WORK/mix.jsonl"
"$TOOL" "$WORK/mix.jsonl" > /dev/null 2> "$WORK/mix.err"; rc=$?
check AC-2 "instruction_mix.v1 is rejected with the reason" bash -c "[ $rc -eq 1 ] && grep -q 'keyed by mnemonic' '$WORK/mix.err'"
"$TOOL" > /dev/null 2>&1; rc=$?
check AC-2 "usage error exits 2" test $rc -eq 2

"$TOOL" "$ENV" --co "$CO" -t json -o "$WORK/env.json" 2>/dev/null; rc=$?
check AC-3 "envelope-1 fixture of an unknown plugin imports (exit 0)" test $rc -eq 0
check AC-3 "header-declared aggregation: sum, max, histogram sum" pyassert '
assert r["input"]["reader"] == "envelope" and r["rank_by"] == "executions"
k = {k["kernel"].split("(")[0]: k for k in r["kernels"]}["strided_copy"]
assert k["totals"] == {"executions": 69639, "peak": 5, "hist": [3, 2]}, k["totals"]
line = [l for l in k["lines"] if l["line"] == 10][0]
assert line["metrics"] == {"executions": 69632, "peak": 5, "hist": [0, 2]}, line
s = [x for x in k["sites"] if x["pc"] == "0x1ecc"][0]
assert s["attrs"] == {"mnemonic": "from-fixture"}, s' "$WORK/env.json"
check AC-3 "unattributed reasons: pc_not_an_instruction and no_code_identity" pyassert '
u = r["unattributed"]
assert u["pc_not_an_instruction"]["sites"] == 1 and u["pc_not_an_instruction"]["executions"] == 7, u
assert u["no_code_identity"]["sites"] == 1, u
k = [k for k in r["kernels"] if k["kernel"] == "no_identity_kernel"][0]
assert k["sites"][0]["pc_is"] == "absolute" and k["workgroups_observed"] == 1 and k["incomplete_dispatches"] == 1, k' "$WORK/env.json"
sed 's/"peak":{"agg":"max","unit":"","desc":"[^"]*"},//' "$ENV" > "$WORK/undeclared.jsonl"
"$TOOL" "$WORK/undeclared.jsonl" > /dev/null 2> "$WORK/undeclared.err"; rc=$?
check AC-3 "an undeclared metric is an error" bash -c "[ $rc -eq 1 ] && grep -q \"'peak' is not a declared metric\" '$WORK/undeclared.err'"

# Real envelope-1 output of rocjitsu's plugins (rjop/hybrid-l2 3f89c95, full simulation of
# fixture_app.cpp; trimmed to its own code object, envelope_gfx90a.hsaco). No importer code is
# specific to these schemas: their headers describe them.
ECO="$FIX/envelope_gfx90a.hsaco"
for p in pc_profile reuse_distance memory_behavior precision; do
    "$TOOL" "$FIX/rocjitsu.$p.jsonl" --co "$ECO" -t json -o "$WORK/$p.json" 2>/dev/null; rc=$?
    check AC-3 "rocjitsu $p output imports through the generic envelope reader" pyassert "
assert $rc == 0 and r['input']['reader'] == 'envelope', r['input']
assert r['unattributed'] == {}, r['unattributed']
assert [c['status'] for c in r['code_objects'] if c['referenced']] == ['matched']" "$WORK/$p.json"
done
check AC-3 "pc_profile: s_cbranch_execz of strided_copy, line 9, never taken" pyassert '
s = {x["pc"]: x for k in r["kernels"] for x in k["sites"]}["0x1e2c"]
assert s["isa"] == "s_cbranch_execz" and s["line"] == 9, s
assert s["metrics"]["branch_taken"] == 0 and s["metrics"]["branch_not_taken"] == 1024, s' "$WORK/pc_profile.json"
check AC-3 "reuse_distance: histogram metric with bucket edges, line 10" pyassert '
s = {x["pc"]: x for k in r["kernels"] for x in k["sites"]}["0x1ecc"]
assert s["line"] == 10 and s["metrics"]["accesses"] == 65536 and isinstance(s["metrics"]["histogram"], list), s
assert [m for m in r["metrics"] if m["name"] == "histogram"][0]["buckets"], r["metrics"]' "$WORK/reuse_distance.json"
check AC-3 "memory_behavior.v2: lines_touched vs lines_ideal of the strided load" pyassert '
s = {x["pc"]: x for k in r["kernels"] for x in k["sites"]}["0x1ecc"]
assert s["metrics"]["lines_touched"] == 65536 and s["metrics"]["lines_ideal"] == 2048, s' "$WORK/memory_behavior.json"

# Assembly kernel with local labels (asm_labels.s), as in Tensile code objects: llvm-objdump
# names the kernel's first address after a local alias and prints a "<label>:" line inside
# the kernel. No DWARF, so --by line must show the sites as one "no source line" row.
"$TOOL" "$FIX/fixture.asm.jsonl" --co "$FIX/asm_labels_gfx90a.hsaco" -t json -o "$WORK/asm.json" 2>/dev/null; rc=$?
check AC-2 "assembly kernel: instructions after local labels are attributed to the kernel" pyassert "
assert $rc == 0 and r['unattributed'] == {}, r['unattributed']
s = {x['pc']: x for k in r['kernels'] for x in k['sites']}
assert all(x['kernel_db_name'] == 'asm_kernel' for x in s.values()), [x['kernel_db_name'] for x in s.values()]
assert s['0x1400']['isa'] == 's_mov_b32' and s['0x140c']['isa'] == 's_cbranch_scc0' and s['0x1414']['isa'] == 's_endpgm', s
k = r['kernels'][0]
assert k['lines'] == [] and k['without_source_line'] == {'sites': 6, 'metrics': {'executions': 15}}, k['without_source_line']" "$WORK/asm.json"
"$TOOL" "$FIX/fixture.asm.jsonl" --co "$FIX/asm_labels_gfx90a.hsaco" --by line > "$WORK/asm-line.txt" 2>/dev/null
check AC-2 "--by line without DWARF shows a no-source-line row" grep -qE '\(no source line: 6 sites, see --by pc\) +15' "$WORK/asm-line.txt"

KDB_TEST="${BUILD_DIR}/external/kerneldb/kdb_offline_test"
if [ -x "$KDB_TEST" ]; then
    check AC-2 "kernelDB without a GPU: assembly kernel with labels, eager and lazy" \
        env LD_LIBRARY_PATH="${BUILD_DIR}/lib:${LD_LIBRARY_PATH:-}" "$KDB_TEST" "${REPO_ROOT}/external/kerneldb/test/asm_labels_gfx90a.hsaco"
else
    echo "SKIP [AC-2] $KDB_TEST not built"
fi

# Turn-6 items: an empty histogram, the HIP runtime's blit kernels, one name per code object.
python3 -I - "$FIX" "$WORK" <<'PY'
import json, sys
fix, work = sys.argv[1], sys.argv[2]
recs = [json.loads(l) for l in open(f"{fix}/rocjitsu.reuse_distance.jsonl")]
for r in recs:
    if r["record"] == "dispatch":
        r["sites"][0]["histogram"] = []          # a site with only cold accesses
        break
with open(f"{work}/emptyhist.jsonl", "w") as f:
    f.writelines(json.dumps(r) + "\n" for r in recs)
# A blit dispatch whose image (the assembly fixture's) is not among the --co files.
env = [json.loads(l) for l in open(f"{fix}/fixture.envelope.jsonl")]
asm = [json.loads(l) for l in open(f"{fix}/fixture.asm.jsonl")]
co = [r for r in asm if r["record"] == "code_object"][0]
co["schema"] = env[0]["schema"]
blit = {"schema": env[0]["schema"], "record": "dispatch", "dispatch_id": 7777, "kernel_name": "__amd_rocclr_fillBufferAligned",
        "kernel_symbol": "", "code_target": "gfx90a", "code_load_bias": "0x7f0000000000", "co_hash": co["hash"],
        "complete": True, "workgroups": 1, "workgroups_observed": 1,
        "sites": [{"pc": "0x7f0000001400", "executions": 2, "peak": 1, "hist": [1, 0]}]}
out = env[:-1] + [co, blit] + env[-1:]
with open(f"{work}/blit.jsonl", "w") as f:
    f.writelines(json.dumps(r) + "\n" for r in out)
PY
"$TOOL" "$WORK/emptyhist.jsonl" --co "$ECO" -t json -o "$WORK/emptyhist.json" 2>/dev/null; rc=$?
check AC-3 "an empty histogram [] is accepted" pyassert "
assert $rc == 0 and r['unattributed'] == {}, r['unattributed']
assert any(x['metrics'].get('histogram') == [] for k in r['kernels'] for x in k['sites'])" "$WORK/emptyhist.json"
"$TOOL" "$WORK/blit.jsonl" --co "$CO" -t json -o "$WORK/blit.json" 2>/dev/null; rc=$?
check AC-2 "HIP runtime blit kernels are labelled, with their own reason" pyassert "
assert $rc == 0
c = [c for c in r['code_objects'] if c['status'] == 'no_match'][0]
assert 'runtime blit' in c['label'], c
assert r['unattributed']['runtime_blit_kernel']['sites'] == 1, r['unattributed']
assert 'no_matching_code_object' not in r['unattributed'], r['unattributed']" "$WORK/blit.json"
check AC-2 "one name per code object across views" pyassert '
c = [c for c in r["code_objects"] if c["referenced"]][0]
assert c["files"] == [r["kernels"][0]["code_object"]], (c, r["kernels"][0]["code_object"])
assert not any("byte-identical" in n for n in r["notes"]), r["notes"]' "$WORK/pc_profile.json"

python3 -I - "$FIX/fixture.asm.jsonl" "$WORK/bias0.jsonl" <<'PY'
import json, sys
recs = [json.loads(l) for l in open(sys.argv[1])]
for r in recs:
    if r["record"] == "dispatch":
        r["code_load_bias"] = "0x0"   # image at address 0: PCs are ELF addresses (inverted hybrid)
        for s in r["sites"]:
            s["pc"] = hex(int(s["pc"], 16) - 0x7f0000000000)
with open(sys.argv[2], "w") as f:
    f.writelines(json.dumps(r) + "\n" for r in recs)
PY
"$TOOL" "$WORK/bias0.jsonl" --co "$FIX/asm_labels_gfx90a.hsaco" -t json -o "$WORK/bias0.json" 2>/dev/null; rc=$?
check AC-2 "code_load_bias 0 with a co_hash is a valid identity (image at address 0)" pyassert "
assert $rc == 0 and r['unattributed'] == {}, r['unattributed']
assert {x['pc'] for x in r['kernels'][0]['sites']} >= {'0x1400', '0x1414'}" "$WORK/bias0.json"

# Review findings (ft_sim-import): PCs kernelDB's basic blocks do not hold,
# code objects without DWARF, late records before their dispatch, hostile ELF.
python3 -I - "$L2" "$WORK/branch.jsonl" <<'PY'
import json, sys
recs = [json.loads(l) for l in open(sys.argv[1])]
for r in recs:
    if r["record"] == "dispatch" and r["kernel_name"].startswith("strided_copy"):
        bias = int(r["code_load_bias"], 16)
        # s_cbranch_execz and s_endpgm of strided_copy in fixture_gfx90a.hsaco
        r["rows"] += [{"pc": hex(bias + 0x1e2c), "kind": "branch", "hits": 1, "misses": 0, "bypasses": 0,
                       "evictions": 0, "touched_lines": 0, "missed_lines": 0},
                      {"pc": hex(bias + 0x1ef8), "kind": "end", "hits": 1, "misses": 0, "bypasses": 0,
                       "evictions": 0, "touched_lines": 0, "missed_lines": 0}]
with open(sys.argv[2], "w") as f:
    for r in recs:
        f.write(json.dumps(r) + "\n")
PY
"$TOOL" "$WORK/branch.jsonl" --co "$CO" -t json -o "$WORK/branch.json" 2>/dev/null
check AC-2 "branches and operand-less instructions are attributed" pyassert '
s = {x["pc"]: x for k in r["kernels"] for x in k["sites"]}
assert s["0x1e2c"]["isa"] == "s_cbranch_execz" and s["0x1e2c"]["line"] > 0, s["0x1e2c"]
assert s["0x1ef8"]["isa"] == "s_endpgm", s["0x1ef8"]
assert r["unattributed"] == {}, r["unattributed"]' "$WORK/branch.json"

OBJCOPY="${ROCM_PATH:-/opt/rocm}/llvm/bin/llvm-objcopy"
if [ -x "$OBJCOPY" ]; then
    "$OBJCOPY" --strip-debug "$CO" "$WORK/nodebug.hsaco"
    "$TOOL" "$L2" --co "$WORK/nodebug.hsaco" -t json -o "$WORK/nodebug.json" 2>/dev/null; rc=$?
    check AC-2 "code object without DWARF: every PC attributed by instruction, no source" pyassert "
assert $rc == 0
sites = [x for k in r['kernels'] for x in k['sites']]
assert sites and all(x['attribution'] == 'ok' and x['isa'] and 'line' not in x for x in sites), sites[:3]
assert all(k['lines'] == [] for k in r['kernels'])" "$WORK/nodebug.json"
else
    echo "SKIP [AC-2] $OBJCOPY not found; no-DWARF check not run"
fi

python3 -I - "$L2" "$WORK/late.jsonl" <<'PY'
import copy, json, sys
out = []
for line in open(sys.argv[1]):
    r = json.loads(line)
    if r["record"] == "dispatch" and r["kernel_name"].startswith("scale"):
        late = copy.deepcopy(r); late["record"] = "late"; late["kernel_name"] = "from-late"
        late["rows"] = [max(late["rows"], key=lambda x: x["misses"])]; late["pairs"] = []
        out.append(late)
    out.append(r)
with open(sys.argv[2], "w") as f:
    for r in out:
        f.write(json.dumps(r) + "\n")
PY
"$TOOL" "$WORK/late.jsonl" --co "$CO" -t json -o "$WORK/late.json" 2>/dev/null; rc=$?
check AC-2 "a late record before its dispatch is merged into it" pyassert "
assert $rc == 0
k = {k['kernel'].split('(')[0]: k for k in r['kernels']}
assert 'from-late' not in k and k['scale']['totals']['misses'] == 4096, k.keys()" "$WORK/late.json"

python3 -I - "$CO" "$WORK/hostile.hsaco" <<'PY'
import struct, sys
b = bytearray(open(sys.argv[1], "rb").read())
struct.pack_into("<Q", b, 0x20, 0xFFFFFFFFFFFFFFF8)   # e_phoff
open(sys.argv[2], "wb").write(b)
PY
"$TOOL" "$L2" --co "$WORK/hostile.hsaco" > /dev/null 2> "$WORK/hostile.err"; rc=$?
check AC-2 "hostile program-header offset: clean error, no crash" bash -c "[ $rc -eq 1 ] && grep -q 'truncated program header' '$WORK/hostile.err'"

# --omniprobe-json: per-line comparison with Omniprobe's cache_lines_used.
# fixture.omniprobe-ma.json is real MemoryAnalysis output of fixture_app.cpp on an MI210.
OPJ="$FIX/fixture.omniprobe-ma.json"
"$TOOL" "$L2" --co "$CO" --omniprobe-json "$OPJ" -t json -o "$WORK/cmp.json" 2>/dev/null; rc=$?
check AC-9 "comparison: lines_used and reuse_captured per line" pyassert "
assert $rc == 0
k = {k['kernel'].split('(')[0]: k for k in r['kernels']}
l10 = [l for l in k['strided_copy']['lines'] if l['line'] == 10][0]['omniprobe']
assert l10['lines_used'] == 67584 and l10['excess_cache_lines'] == 63488, l10
assert abs(l10['reuse_captured'] - (1 - 4096 / 67584)) < 1e-12, l10
l17 = [l for l in k['scale']['lines'] if l['line'] == 17][0]['omniprobe']
assert l17['lines_used'] == 4096 and l17['reuse_captured'] == 0.5, l17
assert k['scale']['omniprobe']['dispatches'] == 1
assert r['omniprobe']['kernels_without_simulator_data'] == [], r['omniprobe']
hdr = [l for l in k['strided_copy']['lines'] if l['line'] != 10]
assert all(l['omniprobe'] is None for l in hdr), hdr" "$WORK/cmp.json"
"$TOOL" "$L2" --co "$CO" --omniprobe-json "$OPJ" --by line > "$WORK/cmp.txt" 2>/dev/null
check AC-9 "comparison columns in the --by line text view" \
    grep -qE 'fixture_app.cpp:10 +4096 .* 67584 +0\.939 ' "$WORK/cmp.txt"
"$TOOL" "$ENV" --co "$CO" --omniprobe-json "$OPJ" > /dev/null 2> "$WORK/cmp-env.err"; rc=$?
check AC-9 "comparison needs a misses metric" bash -c "[ $rc -eq 1 ] && grep -q 'has no misses metric' '$WORK/cmp-env.err'"

# omniprobe --simulator rocjitsu (ft_sim-import AC-10): refusals and config generation without a
# simulator; then, when ROCJITSU (the launcher) or ROCJITSU_ROOT (a build) is set, one real run.
check AC-10 "simulator front end: config, command, refusals (no simulator needed)" \
    env BUILD_DIR="$BUILD_DIR" python3 -I "${SCRIPT_DIR}/test_simulator.py"
if [ -n "${ROCJITSU:-}${ROCJITSU_ROOT:-}" ] && "${ROCM_PATH:-/opt/rocm}/bin/hipcc" -O2 -g --offload-arch=gfx90a \
        "$FIX/fixture_app.cpp" -o "$WORK/fixture_app" > "$WORK/hipcc.log" 2>&1; then
    (cd "$WORK" && ROCR_VISIBLE_DEVICES=2,3 "${OMNIPROBE_ROOT}/bin/omniprobe" --simulator rocjitsu \
        --sim-plugins l2-miss,pc-profile --sim-output-dir "$WORK/sim" -t json -o "$WORK/sim.json" \
        -- ./fixture_app > "$WORK/sim.log" 2>&1); rc=$?
    check AC-10 "end to end: omniprobe --simulator rocjitsu, l2-miss and pc-profile on fixture_app" pyassert "
assert $rc == 0, open('$WORK/sim.log').read()[-2000:]
runs = {x['plugin']: x for x in r['runs']}
assert set(runs) == {'l2-miss', 'pc-profile'} and all(x['returncode'] == 0 for x in r['runs'])
k = {k['kernel'].split('(')[0]: k for k in runs['l2-miss']['report']['kernels']}
l10 = [l for l in k['strided_copy']['lines'] if l['line'] == 10][0]
assert l10['metrics']['misses'] == 4096, l10
p = {k['kernel'].split('(')[0]: k for k in runs['pc-profile']['report']['kernels']}
assert p['strided_copy']['totals']['branch_not_taken'] == 1024, p['strided_copy']['totals']
assert runs['pc-profile']['report']['unattributed'].keys() <= {'runtime_blit_kernel', 'no_code_identity'}" "$WORK/sim.json"
else
    echo "SKIP [AC-10] end-to-end simulator run: set ROCJITSU or ROCJITSU_ROOT (and have hipcc)"
fi

# Hybrid dispatch end to end (needs a GPU, rocjitsu, and a rocBLAS SGEMM driver taking
# "s M N K reps beta" and printing "hash=..."): SIM_HYBRID_GEMM=/path/to/gemm, SIM_HYBRID_KERNEL=<symbol>,
# SIM_HYBRID_CO=<the TensileLibrary .co holding it>.
if [ -n "${SIM_HYBRID_GEMM:-}" ] && [ -n "${SIM_HYBRID_KERNEL:-}" ] && [ -n "${SIM_HYBRID_CO:-}" ] \
        && [ -n "${ROCJITSU:-}${ROCJITSU_ROOT:-}" ]; then
    native=$("$SIM_HYBRID_GEMM" s 1024 1024 1024 1 0 2>&1 | grep -o 'hash=[0-9a-f]*')
    (cd "$WORK" && "${OMNIPROBE_ROOT}/bin/omniprobe" --simulator rocjitsu --sim-plugins pc-profile \
        --sim-hybrid 4 --sim-hybrid-kernel "$SIM_HYBRID_KERNEL" --sim-co "$SIM_HYBRID_CO" --sim-output-dir "$WORK/hyb" \
        -t json -o "$WORK/hyb.json" -- "$SIM_HYBRID_GEMM" s 1024 1024 1024 1 0 > "$WORK/hyb.log" 2>&1); rc=$?
    check AC-10 "hybrid: SGEMM 1024^3 beta=0, K=4 simulated workgroups, output equals native" pyassert "
assert $rc == 0, open('$WORK/hyb.log').read()[-1500:]
assert '$native' and '$native' in open('$WORK/hyb/pc-profile/simulator.log').read(), '$native'
k = [k for k in r['runs'][0]['report']['kernels'] if k['kernel'] == '${SIM_HYBRID_KERNEL}'][0]
assert k['workgroups_observed'] == 4 and k['workgroups'] > 4, k['workgroups']
assert all(s['attribution'] == 'ok' for s in k['sites'])" "$WORK/hyb.json"
else
    echo "SKIP [AC-10] hybrid end-to-end: set SIM_HYBRID_GEMM, SIM_HYBRID_KERNEL, SIM_HYBRID_CO and ROCJITSU (needs a GPU)"
fi

if command -v strace > /dev/null 2>&1; then
    strace -f -qq -e trace=openat,open -o "$WORK/strace.txt" "$TOOL" "$L2" --co "$CO" > /dev/null 2>&1
    check AC-4 "no /dev/kfd or /dev/dri opened" bash -c "! grep -qE '/dev/(kfd|dri)' '$WORK/strace.txt' && grep -q fixture_gfx90a '$WORK/strace.txt'"
else
    echo "SKIP [AC-4] strace not available; /dev/kfd check not run"
fi

check AC-5 "Python API: Omniprobe.import_simulation() on the fixtures" \
    env BUILD_DIR="$BUILD_DIR" python3 -I "${SCRIPT_DIR}/test_sim_import_api.py"

echo ""
echo "Tests run: $TESTS_RUN, passed: $TESTS_PASSED, failed: $TESTS_FAILED"
[ "$TESTS_FAILED" -eq 0 ]
