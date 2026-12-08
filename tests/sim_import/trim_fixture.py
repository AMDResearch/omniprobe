#!/usr/bin/env python3
"""Trim a raw l2-miss JSONL to the fixture kernels (see regen-fixtures.sh)."""
import json
import sys

KERNELS = ("strided_copy", "scale")

src, dst = sys.argv[1], sys.argv[2]
records = [json.loads(line) for line in open(src) if line.strip()]
keep_hashes = set()
dispatches = []
no_identity = None
for r in records:
    if r["record"] in ("dispatch", "late"):
        if r.get("co_hash") and r["kernel_name"].startswith(KERNELS):
            keep_hashes.add(r["co_hash"])
            dispatches.append(r)
        elif not r.get("co_hash") and no_identity is None:
            no_identity = r
out = []
for r in records:
    if r["record"] == "l2" or (r["record"] == "code_object" and r["hash"] in keep_hashes):
        out.append(r)
out += dispatches
if no_identity is not None:
    no_identity["rows"] = no_identity.get("rows", [])[:3]
    no_identity["pairs"] = []
    out.append(no_identity)
out += [r for r in records if r["record"] == "summary"]
with open(dst, "w") as f:
    for r in out:
        f.write(json.dumps(r, separators=(",", ":")) + "\n")
