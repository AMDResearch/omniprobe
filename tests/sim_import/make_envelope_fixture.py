#!/usr/bin/env python3
"""Derive a synthetic envelope-1 file from the l2-miss fixture.

The plugin name ("fixture_profile") is one the importer has no code for, so the
test exercises the generic path: the header declares the metrics and their
aggregation. Values are derived deterministically from the l2-miss rows.
"""
import json
import sys

src, dst = sys.argv[1], sys.argv[2]
schema = "rocjitsu.fixture_profile.v1"
out = [{
    "schema": schema, "record": "plugin", "plugin": "fixture_profile", "envelope": 1,
    "producer": {"tool": "make_envelope_fixture.py"},
    "rank_by": "executions",
    "metrics": {
        "executions": {"agg": "sum", "unit": "wave instructions", "desc": "hits + misses of the source row"},
        "peak": {"agg": "max", "unit": "", "desc": "dispatch_id + 1 (max over dispatches)"},
        "hist": {"agg": "sum", "unit": "sites", "desc": "two-bucket histogram", "buckets": [0, 1, 2]},
    },
}]
for line in open(src):
    r = json.loads(line)
    if r["record"] == "code_object":
        r["schema"] = schema
        out.append(r)
    elif r["record"] == "dispatch" and r.get("co_hash"):
        d = {k: r[k] for k in ("kernel_name", "kernel_symbol", "code_load_bias", "co_hash", "complete")}
        d.update({"schema": schema, "record": "dispatch", "dispatch_id": r["id"], "code_target": "gfx90a",
                  "workgroups": 256, "workgroups_observed": 256})
        d["sites"] = [{"pc": row["pc"], "kind": row["kind"],
                       "executions": row["hits"] + row["misses"], "peak": r["id"] + 1,
                       "hist": [1, 0] if row["misses"] == 0 else [0, 1], "mnemonic": "from-fixture"}
                      for row in r["rows"]]
        if r["kernel_name"].startswith("strided_copy"):
            # Not an instruction start: exercises the pc_not_an_instruction reason.
            d["sites"].append({"pc": hex(int(r["rows"][0]["pc"], 16) + 2), "kind": "probe",
                               "executions": 7, "peak": 1, "hist": [0, 0]})
        out.append(d)
# A dispatch with no code identity: reported by absolute PC, counted unattributed.
out.append({"schema": schema, "record": "dispatch", "dispatch_id": 9999, "kernel_name": "no_identity_kernel",
            "kernel_symbol": "", "code_target": "gfx90a", "code_load_bias": "0x0", "co_hash": None,
            "complete": False, "workgroups": 4, "workgroups_observed": 1,
            "sites": [{"pc": "0x7f0000001000", "executions": 3, "peak": 2, "hist": [1, 1]}]})
out.append({"schema": schema, "record": "summary", "dispatch_records": sum(1 for r in out if r["record"] == "dispatch")})
with open(dst, "w") as f:
    for r in out:
        f.write(json.dumps(r, separators=(",", ":")) + "\n")
