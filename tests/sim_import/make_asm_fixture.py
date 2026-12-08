#!/usr/bin/env python3
"""Envelope-1 fixture for asm_labels_gfx90a.hsaco (see regen-fixtures.sh).

Builds the loaded image (PT_LOAD segments at p_vaddr) and its FNV-1a hash as
rocjitsu does, and one dispatch with sites at the kernel's instructions,
including those after local labels and at the kernel address that objdump
names after a local alias.
"""
import base64, json, struct, sys

hsaco, out = sys.argv[1], sys.argv[2]
b = open(hsaco, "rb").read()
phoff, = struct.unpack_from("<Q", b, 0x20)
phentsize, phnum = struct.unpack_from("<HH", b, 0x36)
end = 0
segs = []
for i in range(phnum):
    p_type, p_flags, p_offset, p_vaddr, _, p_filesz, p_memsz, _ = struct.unpack_from("<IIQQQQQQ", b, phoff + i * phentsize)
    if p_type == 1:
        segs.append((p_offset, p_vaddr, p_filesz))
        end = max(end, p_vaddr + p_memsz)
image = bytearray(end)
for off, va, sz in segs:
    image[va:va + sz] = b[off:off + sz]
h = 0xcbf29ce484222325
for c in image:
    h = ((h ^ c) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
co_hash = f"{h:016x}"
bias = 0x7f0000000000
schema = "rocjitsu.fixture_asm.v1"
recs = [
    {"schema": schema, "record": "plugin", "plugin": "fixture_asm", "envelope": 1, "rank_by": "executions",
     "metrics": {"executions": {"agg": "sum", "unit": "wave instructions", "desc": "synthetic"}}},
    {"schema": schema, "record": "code_object", "hash": co_hash, "size": len(image),
     "bytes": base64.b64encode(bytes(image)).decode()},
    {"schema": schema, "record": "dispatch", "dispatch_id": 1, "kernel_name": "asm_kernel", "kernel_symbol": "asm_kernel",
     "code_target": "gfx90a", "code_load_bias": hex(bias), "co_hash": co_hash, "complete": True,
     "workgroups": 1, "workgroups_observed": 1,
     "sites": [{"pc": hex(bias + a), "executions": n} for a, n in
               ((0x1400, 1), (0x1404, 4), (0x1408, 4), (0x140c, 4), (0x1410, 1), (0x1414, 1))]},
    {"schema": schema, "record": "summary", "dispatch_records": 1},
]
with open(out, "w") as f:
    for r in recs:
        f.write(json.dumps(r, separators=(",", ":")) + "\n")
