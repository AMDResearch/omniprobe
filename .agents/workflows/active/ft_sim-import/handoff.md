# Handoff

**Location**: `.agents/workflows/active/ft_sim-import/handoff.md`

## Current Status

Importer, tests, Python API and docs implemented, reviewed and committed; acceptance passes
(2 WEAK text-presence checks). Gates 1/2 on Pennant sedovflat done; results in artifacts.md.

## Last Verified

kerneldb agent-free constructor: GPU-free probe on Pennant, 0 /dev/kfd opens (2026-12-08).

## Next Exact Step

Record gate results; then move the packet to done/ after review, or extend the registry as
rocjitsu's envelope-1 plugins (pc_profile, reuse_distance, memory_behavior.v2) land.

## Active Risks / Blockers

- rocjitsu's l2-miss writes code_target "unknown" (gfx90a); the importer falls back to ELF e_flags.
- Open low-severity review items: temp dir survives a crash; per-file kernelDB index uses the
  first target seen.

## Required Reads Before Resuming

- dossier.md
- docs/simulator-results-envelope.md

## Proposed Spec Changes

## Scope Amendments
