# Handoff

**Location**: `.agents/workflows/active/ft_sim-import/handoff.md`

## Current Status

Importer, Omniprobe comparison, simulator mode (`omniprobe --simulator rocjitsu`, incl. hybrid
dispatch) and docs done and committed; acceptance passes (8 PASS, 2 WEAK). Gates 0-3 recorded in
artifacts.md. Kept active (supervisor ruling) for further rocjitsu plugin changes.

## Last Verified

kerneldb agent-free constructor: GPU-free probe on Pennant, 0 /dev/kfd opens (2026-12-08).

## Next Exact Step

Re-run tests/test_sim_import.sh with ROCJITSU (and the SIM_HYBRID_* variables on a GPU node)
whenever the rocjitsu branch changes; then promote the packet to done/ when the plugin set is final.

## Active Risks / Blockers

- rocjitsu's l2-miss writes code_target "unknown" (gfx90a); the importer falls back to ELF e_flags.
- Open low-severity review items: temp dir survives a crash; per-file kernelDB index uses the
  first target seen.

## Required Reads Before Resuming

- dossier.md
- docs/simulator-results-envelope.md

## Proposed Spec Changes

## Scope Amendments

- 2026-12-09: added omniprobe/omniprobe and tests/test_simulator.py (AC-10, simulator mode in the CLI).

- 2026-12-08: added docs/rocjitsu-workflows.md (supervisor request: worked recipes U1-U5).
