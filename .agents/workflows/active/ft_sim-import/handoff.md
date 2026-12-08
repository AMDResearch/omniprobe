# Handoff

**Location**: `.agents/workflows/active/ft_sim-import/handoff.md`

## Current Status

Importer, tests, Python API and docs implemented, reviewed and committed; acceptance passes
(2 WEAK text-presence checks). Gates 1/2 on Pennant sedovflat done; results in artifacts.md.

## Last Verified

kerneldb agent-free constructor: GPU-free probe on Pennant, 0 /dev/kfd opens (2026-12-08).

## Next Exact Step

Stay active (supervisor ruling) until the rocjitsu envelope plugins settle. Next: gate 3 on the
MI210 is prepared (artifacts.md); energy needs a longer exclusive-lock window.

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
