#!/usr/bin/env bash
# Verify that committed evidence keeps the audit valid when machine-local runs/ is absent.

set -u

readonly EXIT_EXPECTED_STALE=1
readonly EXIT_EXPECTED_COMMITTED_EVIDENCE=2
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
    local saved_status=$?
    trap - EXIT
    if [[ -n "$probe_root" ]]; then
        case "$probe_root" in
            /tmp/invest-ml-r1a3a-probe.*)
                rm -rf -- "$probe_root" || printf 'WARN: cleanup failed for %s\n' "$probe_root" >&2
                ;;
            *) printf 'WARN: refusing cleanup outside probe prefix: %s\n' "$probe_root" >&2 ;;
        esac
    fi
    exit "$saved_status"
}
trap cleanup EXIT

usage() { printf 'Usage: %s [--self-test]\n' "$SCRIPT_PATH" >&2; }

run_mutation_self_test() {
    local name=$1 expected_status=$2 output actual_status
    if output="$(INVEST_ML_RUNS_ABSENT_MUTATION="$name" "$SCRIPT_PATH" 2>&1)"; then
        actual_status=0
    else
        actual_status=$?
    fi
    printf 'mutation=%s exit=%s\n' "$name" "$actual_status"
    if [[ "$actual_status" -ne "$expected_status" ]]; then
        printf 'FAIL: mutation %s expected exit %s\n%s\n' "$name" "$expected_status" "$output" >&2
        return "$EXIT_UNEXPECTED_FAILURE"
    fi
}

self_test() {
    run_mutation_self_test checker_stale "$EXIT_EXPECTED_STALE" || return $?
    run_mutation_self_test copy_contains_runs "$EXIT_COPY_CONTAINS_RUNS" || return $?
    run_mutation_self_test export_missing "$EXIT_UNEXPECTED_FAILURE" || return $?
    run_mutation_self_test export_tampered "$EXIT_UNEXPECTED_FAILURE" || return $?
    run_mutation_self_test t1_copy_drift "$EXIT_UNEXPECTED_FAILURE" || return $?
    run_mutation_self_test stale_generation_present "$EXIT_EXPECTED_COMMITTED_EVIDENCE" || return $?
    printf 'OK: probe mutation self-test passed\n'
}

validate_checker_output() {
    "$PYTHON_BIN" -c '
import json, sys
lines=[line for line in sys.stdin.read().splitlines() if line.startswith("{")]
if not lines: raise SystemExit(1)
p=json.loads(lines[-1])
faces=p.get("face_statuses", {})
ok=(p.get("artifact_valid") is True and p.get("reason")=="audit_not_clean"
    and p.get("status")=="violation" and p.get("ok") is False
    and faces.get("notes")=="violation"
    and faces.get("code_windows")=="violation"
    and p.get("failed_checks")==[])
raise SystemExit(0 if ok else 1)
'
}

mutate_copy() {
    case "$MUTATION" in
        export_missing)
            rm -- "$probe_root/invest_ml/train/t3_run_evidence_export.json"
            ;;
        export_tampered)
            "$PYTHON_BIN" -c '
import json, pathlib, sys
p=pathlib.Path(sys.argv[1]); d=json.loads(p.read_text(encoding="utf-8"))
d["logical_sources"][0]["sha256"]="0"*64
p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
' "$probe_root/invest_ml/train/t3_run_evidence_export.json"
            ;;
        t1_copy_drift)
            local copy_path
            copy_path="$($PYTHON_BIN -c '
import json, pathlib, sys
d=json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
r=next(x for x in d["logical_sources"] if x["storage"]=="copy")
print(pathlib.Path("evidence/run_evidence")/d["generation_id"]/r["path"])
' "$probe_root/invest_ml/train/t3_run_evidence_export.json")"
            printf '\nprobe drift\n' >> "$probe_root/$copy_path"
            ;;
        stale_generation_present)
            mkdir -p "$probe_root/evidence/run_evidence/0000000000000000"
            ;;
    esac
}

run_probe() {
    local checker_output check_exit
    if [[ ! -x "$PYTHON_BIN" ]] || ! command -v rsync >/dev/null 2>&1; then
        printf 'FAIL: probe requires %s and rsync\n' "$PYTHON_BIN" >&2
        return "$EXIT_SETUP_FAILURE"
    fi
    probe_root="$(mktemp -d /tmp/invest-ml-r1a3a-probe.XXXXXX)" || return "$EXIT_SETUP_FAILURE"
    if ! rsync -a --exclude '/runs' --exclude .git --exclude .venv --exclude '*.egg-info' \
        "$REPO_ROOT/" "$probe_root/"; then
        printf 'FAIL: worktree copy failed\n' >&2
        return "$EXIT_SETUP_FAILURE"
    fi
    [[ "$MUTATION" == copy_contains_runs ]] && mkdir -p "$probe_root/runs"
    if [[ -e "$probe_root/runs" ]]; then
        printf 'FAIL: copy still has runs/\n' >&2
        return "$EXIT_COPY_CONTAINS_RUNS"
    fi
    printf 'OK: no runs/ in copy\n'
    mutate_copy

    if ! (cd "$probe_root" && PYTHONPATH="$probe_root" "$PYTHON_BIN" -c '
from pathlib import Path
import sys, invest_ml
actual=Path(invest_ml.__file__).resolve(); expected=Path(sys.argv[1]).resolve()
inside=actual.is_relative_to(expected)
print(f"import_from: <probe-root>/{actual.relative_to(expected)}" if inside else str(actual))
raise SystemExit(0 if inside else 1)
' "$probe_root"); then
        printf 'FAIL: invest_ml import did not resolve inside the copy\n' >&2
        return "$EXIT_IMPORT_MISMATCH"
    fi

    if [[ "$MUTATION" == checker_stale ]]; then
        checker_output='{"artifact_valid": false, "face_statuses": {}, "failed_checks": ["scan_files.current"], "ok": false, "reason": "artifact_stale", "status": "unverifiable"}'
        check_exit="$EXIT_EXPECTED_STALE"
    elif checker_output="$(cd "$probe_root" && PYTHONPATH="$probe_root" "$PYTHON_BIN" \
        -m invest_ml.train.freeze_t3_holdout_2024_audit --check \
        --expected-holdout 2024-04-01 2026-07-27 --repo-root "$probe_root" \
        --artifact "$probe_root/invest_ml/train/t3_holdout_2024_audit.json" 2>&1)"; then
        check_exit=0
    else
        check_exit=$?
    fi
    printf '%s\ncheck_exit=%s\n' "$checker_output" "$check_exit"
    if [[ "$check_exit" -ne 0 ]] || ! printf '%s\n' "$checker_output" | validate_checker_output; then
        if [[ "$check_exit" -eq "$EXIT_EXPECTED_STALE" &&
            "$checker_output" == *'"reason": "artifact_stale"'* ]]; then
            printf 'FAIL: artifact_stale is a committed-evidence regression\n' >&2
            return "$EXIT_EXPECTED_STALE"
        fi
        printf 'FAIL: checker did not validate committed run evidence\n' >&2
        return "$EXIT_UNEXPECTED_FAILURE"
    fi
    printf 'OK: committed evidence validated without runs/\n'
    return "$EXIT_EXPECTED_COMMITTED_EVIDENCE"
}

case "${1:-}" in
    "") run_probe ;;
    --self-test) self_test ;;
    *) usage; exit "$EXIT_SETUP_FAILURE" ;;
esac
