#!/usr/bin/env bash
#
# acceptance.sh — the executable form of a workflow's acceptance criteria.
#
# Copy this file into a packet directory as `acceptance.sh`, then replace every
# TODO. One call per acceptance criterion, in the dossier's order, using the
# verdict that honestly describes what the check establishes.
#
#   bash .agents/workflows/<state>/<workflow-id>/acceptance.sh
#
# Exit 0 is the only evidence that the workflow may stop. `stop-acceptance.sh`
# runs this script as a Stop hook and refuses to let an agent finish until it
# does — so an unedited copy must fail, and this one does.
#
# The four verdicts, and how to choose:
#
#   ac_pass   The check establishes the property. Prefer this; if you can make a
#             criterion cleanly checkable by rewording it, do that instead of
#             settling for a weaker verdict.
#   ac_weak   The check is indirect — usually text presence. It can pass on
#             input that lacks the property: a grep for "target repo" matches a
#             document saying "do NOT treat the target repo as the codebase".
#             Non-gating. Never launder one of these into an ac_pass.
#   ac_judge  Not mechanically checkable at all, typically a claim about how an
#             agent behaves after reading a document. Non-gating; a human
#             decides. The dossier must mark the criterion `[judgement]` and
#             state why, and the third argument here is that reason.
#   ac_fail   The property does not hold. The only verdict that gates the exit
#             code.
#
# Expect roughly a fifth of a real dossier's criteria to land outside ac_pass.
# That ratio is a property of this kind of work, not a defect in the dossier.
#
# Environment:
#   AMP_AC_LIB        path to acceptance-lib.sh. Defaults to the installed
#                     location; override only for testing.
#   AMP_AC_VALIDATOR  see acceptance-lib.sh. Opt-in judgement engine.

set -u -o pipefail

# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------

AC_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || AC_ROOT=""
[ -z "$AC_ROOT" ] && AC_ROOT="$PWD"

AC_LIB="${AMP_AC_LIB:-$AC_ROOT/.agents/hooks/acceptance-lib.sh}"
if [ ! -f "$AC_LIB" ]; then
  echo "FAIL  SETUP    acceptance library not found at $AC_LIB" >&2
  exit 1
fi
# shellcheck source=/dev/null
source "$AC_LIB"

# ---------------------------------------------------------------------------
# Which workflow this is
# ---------------------------------------------------------------------------
#
# Both are read by the AMP_AC_VALIDATOR seam when it is enabled, and the dossier
# path is what ac_check_write_scope parses the declared write scope from.
#
# The dossier is found as a sibling of this script rather than under a hardcoded
# `active/`, because a packet's lifecycle directory changes when it is promoted
# or completed. Hardcoding the state leaves every archived packet with a script
# that reports FAIL on a dossier it can no longer find — which reads exactly like
# a real regression, and destroys the one thing an archived gate is for: being
# re-runnable later to check what "done" actually meant.

AC_WORKFLOW_ID="ft_sim-import"
AC_PACKET_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AC_DOSSIER_PATH="$AC_PACKET_DIR/dossier.md"

BUILD="${OMNIPROBE_BUILD_DIR:-$AC_REPO_ROOT/build}"
TOOL="$BUILD/tools/sim_import/omniprobe-sim-import"

if [ -x "$TOOL" ] && grep -q 'omniprobe-sim-import' "$AC_REPO_ROOT/tools/sim_import/CMakeLists.txt" 2>/dev/null \
   && grep -q 'install(.*omniprobe/bin' "$AC_REPO_ROOT/tools/sim_import/CMakeLists.txt" 2>/dev/null; then
  ac_pass "AC-1" "tool built at $TOOL and installed to omniprobe/bin"
else
  ac_fail "AC-1" "tool missing at $TOOL (set OMNIPROBE_BUILD_DIR) or no install rule"
fi

SUITE_OUT="$(OMNIPROBE_BUILD_DIR="$BUILD" bash "$AC_REPO_ROOT/tests/test_sim_import.sh" 2>&1)"; SUITE_RC=$?
for ac in AC-2 AC-3; do
  if [ $SUITE_RC -eq 0 ] && ! grep -q "^FAIL.*\[$ac\]" <<<"$SUITE_OUT" && grep -q "^PASS.*\[$ac\]" <<<"$SUITE_OUT"; then
    ac_pass "$ac" "tests/test_sim_import.sh checks for $ac pass"
  else
    ac_fail "$ac" "tests/test_sim_import.sh rc=$SUITE_RC; see its [$ac] lines"
  fi
done
if grep -q "^PASS.*\[AC-4\]" <<<"$SUITE_OUT"; then
  ac_pass "AC-4" "no /dev/kfd open under strace"
elif grep -q "^SKIP.*\[AC-4\]" <<<"$SUITE_OUT"; then
  ac_weak "AC-4" "strace unavailable; kfd check not run"
else
  ac_fail "AC-4" "kfd check failed or missing"
fi

if OMNIPROBE_BUILD_DIR="$BUILD" python3 -I -m unittest "$AC_REPO_ROOT/tests/test_sim_import_api.py" >/dev/null 2>&1 \
   || (cd "$AC_REPO_ROOT/tests" && OMNIPROBE_BUILD_DIR="$BUILD" python3 -I -m unittest test_sim_import_api >/dev/null 2>&1); then
  ac_pass "AC-5" "Python API unittest passes"
else
  ac_fail "AC-5" "Python API unittest fails"
fi

if grep -q 'test_sim_import.sh' "$AC_REPO_ROOT/tests/run_all_tests.sh"; then
  ac_weak "AC-6" "run_all_tests.sh mentions the suite (text presence only)"
else
  ac_fail "AC-6" "suite not registered in run_all_tests.sh"
fi
if [ -f "$AC_REPO_ROOT/docs/simulator-results-envelope.md" ] && [ -f "$AC_REPO_ROOT/docs/sim-import.md" ]; then
  ac_weak "AC-7" "envelope spec and usage page exist (presence only)"
else
  ac_fail "AC-7" "envelope spec or usage page missing"
fi

ac_check_write_scope "$AC_DOSSIER_PATH" "AC-8"
ac_finish
