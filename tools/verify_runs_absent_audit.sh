#!/usr/bin/env bash
# Verify that the committed audit honestly fails when machine-local runs/ evidence is absent.

set -u

readonly EXIT_EXPECTED_STALE=1
readonly EXIT_UNEXPECTED_SUCCESS=20
readonly EXIT_UNEXPECTED_FAILURE=21
readonly EXIT_COPY_CONTAINS_RUNS=22
readonly EXIT_IMPORT_MISMATCH=23
readonly EXIT_SETUP_FAILURE=24

readonly SCRIPT_PATH="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/$(basename "${BASH_SOURCE[0]}")"
readonly REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
readonly PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
readonly MUTATION="${INVEST_ML_RUNS_ABSENT_MUTATION:-none}"

probe_root=""

cleanup() {
    # EXIT traps run after the main command has chosen its result. Preserve that
    # result even if cleanup itself fails, which is the ENG-011 regression guard.
    local saved_status=$?
    trap - EXIT
    if [[ -n "$probe_root" ]]; then
        case "$probe_root" in
            /tmp/invest-ml-r1a3a-probe.*)
                rm -rf -- "$probe_root" ||
                    printf 'WARN: cleanup failed for %s\n' "$probe_root" >&2
                ;;
            *)
                printf 'WARN: refusing cleanup outside the probe prefix: %s\n' "$probe_root" >&2
                ;;
        esac
    fi
    exit "$saved_status"
}

trap cleanup EXIT

usage() {
    printf 'Usage: %s [--self-test]\n' "$SCRIPT_PATH" >&2
}

run_mutation_self_test() {
    local name=$1
    local expected_status=$2
    local output
    local actual_status

    if output="$(INVEST_ML_RUNS_ABSENT_MUTATION="$name" "$SCRIPT_PATH" 2>&1)"; then
        actual_status=0
    else
        actual_status=$?
    fi
    printf 'mutation=%s exit=%s\n' "$name" "$actual_status"
    if [[ "$actual_status" -ne "$expected_status" ]]; then
        printf 'FAIL: mutation %s expected exit %s\n%s\n' \
            "$name" "$expected_status" "$output" >&2
        return "$EXIT_UNEXPECTED_FAILURE"
    fi
}

self_test() {
    run_mutation_self_test checker_success "$EXIT_UNEXPECTED_SUCCESS" || return $?
    run_mutation_self_test copy_contains_runs "$EXIT_COPY_CONTAINS_RUNS" || return $?
    printf 'OK: probe mutation self-test passed\n'
}

validate_checker_output() {
    "$PYTHON_BIN" -c '
import json
import sys

lines = [line for line in sys.stdin.read().splitlines() if line.startswith("{")]
if not lines:
    raise SystemExit(1)
payload = json.loads(lines[-1])
expected = (
    payload.get("artifact_valid") is False
    and payload.get("reason") == "artifact_stale"
    and payload.get("status") == "unverifiable"
    and payload.get("ok") is False
    and payload.get("failed_checks") == ["scan_files.current"]
)
raise SystemExit(0 if expected else 1)
'
}

run_probe() {
    local checker_output
    local check_exit

    if [[ ! -x "$PYTHON_BIN" ]] || ! command -v rsync >/dev/null 2>&1; then
        printf 'FAIL: probe requires %s and rsync\n' "$PYTHON_BIN" >&2
        return "$EXIT_SETUP_FAILURE"
    fi

    probe_root="$(mktemp -d /tmp/invest-ml-r1a3a-probe.XXXXXX)" ||
        return "$EXIT_SETUP_FAILURE"
    if ! rsync -a \
        --exclude runs \
        --exclude .git \
        --exclude .venv \
        --exclude '*.egg-info' \
        "$REPO_ROOT/" "$probe_root/"; then
        printf 'FAIL: worktree copy failed\n' >&2
        return "$EXIT_SETUP_FAILURE"
    fi

    if [[ "$MUTATION" == copy_contains_runs ]]; then
        mkdir -p "$probe_root/runs"
    fi
    if [[ -e "$probe_root/runs" ]]; then
        printf 'FAIL: copy still has runs/\n' >&2
        return "$EXIT_COPY_CONTAINS_RUNS"
    fi
    printf 'OK: no runs/ in copy\n'

    if ! (
        cd "$probe_root" || exit "$EXIT_SETUP_FAILURE"
        PYTHONPATH="$probe_root" "$PYTHON_BIN" -c '
from pathlib import Path
import sys
import invest_ml

actual = Path(invest_ml.__file__).resolve()
expected_root = Path(sys.argv[1]).resolve()
inside_copy = actual.is_relative_to(expected_root)
display = f"<probe-root>/{actual.relative_to(expected_root)}" if inside_copy else str(actual)
print(f"import_from: {display}")
raise SystemExit(0 if inside_copy else 1)
' "$probe_root"
    ); then
        printf 'FAIL: invest_ml import did not resolve inside the copy\n' >&2
        return "$EXIT_IMPORT_MISMATCH"
    fi

    if [[ "$MUTATION" == checker_success ]]; then
        checker_output='{"artifact_valid": true, "face_statuses": {}, "failed_checks": [], "ok": false, "reason": "ok", "status": "unverifiable"}'
        check_exit=0
    elif checker_output="$(
        cd "$probe_root" || exit "$EXIT_SETUP_FAILURE"
        PYTHONPATH="$probe_root" "$PYTHON_BIN" \
            -m invest_ml.train.freeze_t3_holdout_2024_audit --check \
            --expected-holdout 2024-04-01 2026-07-27 \
            --repo-root "$probe_root" \
            --artifact "$probe_root/invest_ml/train/t3_holdout_2024_audit.json" \
            2>&1
    )"; then
        check_exit=0
    else
        check_exit=$?
    fi

    printf '%s\n' "$checker_output"
    printf 'check_exit=%s\n' "$check_exit"

    if [[ "$check_exit" -eq 0 ]]; then
        printf 'FAIL: runs-absent checker unexpectedly succeeded\n' >&2
        return "$EXIT_UNEXPECTED_SUCCESS"
    fi
    if [[ "$check_exit" -ne "$EXIT_EXPECTED_STALE" ]] ||
        ! printf '%s\n' "$checker_output" | validate_checker_output; then
        printf 'FAIL: checker failure was not the expected artifact_stale result\n' >&2
        return "$EXIT_UNEXPECTED_FAILURE"
    fi

    printf 'OK: expected artifact_stale reproduced\n'
    return "$EXIT_EXPECTED_STALE"
}

case "${1:-}" in
    "")
        run_probe
        ;;
    --self-test)
        self_test
        ;;
    *)
        usage
        exit "$EXIT_SETUP_FAILURE"
        ;;
esac
