#!/usr/bin/env bash
#
# acceptance.sh — ft_structured-run-status
#
#   bash .agents/workflows/<state>/ft_structured-run-status/acceptance.sh
#
# AC-1..AC-8 are named checks in tests/test_run_status.sh; AC-9 is the Python
# API suite (unit tests + end to end); AC-11 is text presence. AC-10 (each check
# fails on fb26461; the broader suites pass) is recorded in run-log.md, not re-run.
# Needs a GPU and an architecture-matched build (BUILD_DIR, default build/).

set -u -o pipefail

AC_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || AC_ROOT=""
[ -z "$AC_ROOT" ] && AC_ROOT="$PWD"
AC_LIB="${AMP_AC_LIB:-$AC_ROOT/.agents/hooks/acceptance-lib.sh}"
if [ ! -f "$AC_LIB" ]; then
  echo "FAIL  SETUP    acceptance library not found at $AC_LIB" >&2
  exit 1
fi
# shellcheck source=/dev/null
source "$AC_LIB"

AC_WORKFLOW_ID="ft_structured-run-status"
AC_PACKET_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AC_DOSSIER_PATH="$AC_PACKET_DIR/dossier.md"

TEST_OUT="$(mktemp)"; API_OUT="$(mktemp)"
trap 'rm -f "$TEST_OUT" "$API_OUT"' EXIT
bash "$AC_REPO_ROOT/tests/test_run_status.sh" 2>&1 | sed 's/\x1b\[[0-9;]*m//g' >"$TEST_OUT"
bash "$AC_REPO_ROOT/tests/test_python_api_e2e.sh" 2>&1 | sed 's/\x1b\[[0-9;]*m//g' >"$API_OUT"

ac_group() {   # ac_group <AC> <what it shows>
  local n f
  n=$(grep -c "\] $1:" "$TEST_OUT")
  f=$(grep -A1 "\] $1:" "$TEST_OUT" | grep -c "FAIL")
  if [ "$n" -gt 0 ] && [ "$f" -eq 0 ]; then
    ac_pass "$1" "$2 ($n checks)"
  else
    ac_fail "$1" "$f of $n checks failed (or none ran); see tests/test_output/run_status/"
  fi
}
ac_group "AC-1" "no OMNIPROBE_STATUS_FILE: no file, behaviour unchanged"
ac_group "AC-2" "normal run: launcher, interceptor_loaded, interceptor_end"
ac_group "AC-3" "kernelDB failure: kerneldb_failed with objdump_exists"
ac_group "AC-4" "interceptor not loaded: launcher record only"
ac_group "AC-5" "-k matching nothing: kernel_filter fields"
ac_group "AC-6" "bad -d: launcher_error dispatch_spec / dispatch_spec_error"
ac_group "AC-7" "PythonHandler and analyzer errors: launcher_error / handler_error"
ac_group "AC-8" "several processes append intact records"

if grep -q "PASS - .*run_status\|PASS - normal run" "$API_OUT" && ! grep -q "FAIL" "$API_OUT"; then
  ac_pass "AC-9" "Python API suite: unit tests and end-to-end checks pass"
else
  ac_fail "AC-9" "Python API suite failed; see tests/test_output/python_api_e2e/"
fi

if grep -q "absence of a record type" "$AC_REPO_ROOT/docs/run-status.md" 2>/dev/null \
   && grep -q "run-status.md" "$AC_REPO_ROOT/docs/usage.md"; then
  ac_weak "AC-11" "docs/run-status.md documents the format and versioning rule (text presence only)"
else
  ac_fail "AC-11" "docs/run-status.md missing or not linked from docs/usage.md"
fi

ac_check_write_scope "$AC_DOSSIER_PATH" "SCOPE"
ac_finish
