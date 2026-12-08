#!/bin/bash
# Regenerates the committed sim_import fixtures. Needs hipcc and a rocjitsu build
# with the l2-miss plugin (L2_augmentation, f3de42881b or later); no GPU.
#   ROCJITSU=/path/to/build/tools/rocjitsu/rocjitsu RJ_CONFIG=/path/to/configs/gfx90a_mi210_kmd.json \
#     tests/sim_import/regen-fixtures.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROCM_PATH="${ROCM_PATH:-/opt/rocm}"
W="$(mktemp -d "${TMPDIR:-/tmp}/sim-import-fixture-XXXXXX")"
trap 'rm -rf "$W"' EXIT

"$ROCM_PATH/bin/hipcc" -O2 -g --offload-arch=gfx90a "$HERE/fixture_app.cpp" -o "$W/fixture_app"
# The gfx90a code object, as a raw ELF with DWARF.
"$ROCM_PATH/llvm/bin/llvm-objcopy" --dump-section .hip_fatbin="$W/fatbin" "$W/fixture_app"
"$ROCM_PATH/llvm/bin/clang-offload-bundler" --unbundle --type=o --input="$W/fatbin" \
    --targets=hipv4-amdgcn-amd-amdhsa--gfx90a --output="$HERE/fixture_gfx90a.hsaco"

python3 - "$RJ_CONFIG" "$W" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
c["plugins"] = {"l2-miss": {"out": sys.argv[2] + "/raw.jsonl"}}
c["require_all_plugins"] = True
json.dump(c, open(sys.argv[2] + "/rj.json", "w"))
PY
ROCR_VISIBLE_DEVICES=0 ROCJITSU_RUNTIME_DIR="$W/rt" "$ROCJITSU" --config "$W/rj.json" -- "$W/fixture_app"

# Keep the two kernels' dispatches and their code object (drop the runtime's
# blit kernels, whose code object is large), plus one record with no code
# identity so the unattributed path stays covered.
python3 "$HERE/trim_fixture.py" "$W/raw.jsonl" "$HERE/fixture.l2miss.jsonl"
python3 "$HERE/make_envelope_fixture.py" "$HERE/fixture.l2miss.jsonl" "$HERE/fixture.envelope.jsonl"

# fixture.omniprobe-ma.json needs a GPU (gfx90a) and an Omniprobe install ($OMNIPROBE_ROOT):
#   hipcc -O2 -g --offload-arch=gfx90a \
#     -fpass-plugin=$OMNIPROBE_ROOT/lib/plugins/libAMDGCNSubmitAddressMessages-rocm.so \
#     tests/sim_import/fixture_app.cpp -o fixture_app_op
#   omniprobe -i -a MemoryAnalysis -t json -o tests/sim_import/fixture.omniprobe-ma.json -- ./fixture_app_op

# rocjitsu.{pc_profile,reuse_distance,memory_behavior,precision}.jsonl and envelope_gfx90a.hsaco:
# fixture_app built as above, run under a rocjitsu with the envelope-1 plugins
# (rjop/hybrid-l2 3f89c95 or later) once per plugin, e.g. "plugins": {"pc-profile": {}};
# the JSONL lines on stdout, trimmed to the records of fixture_app's own code object.

# asm_labels_gfx90a.hsaco and fixture.asm.jsonl (no GPU, no simulator):
#   clang -x assembler -target amdgcn-amd-amdhsa -mcpu=gfx90a -c asm_labels.s -o asm_labels.o
#   ld.lld -shared asm_labels.o -o asm_labels_gfx90a.hsaco
#   python3 make_asm_fixture.py asm_labels_gfx90a.hsaco fixture.asm.jsonl
