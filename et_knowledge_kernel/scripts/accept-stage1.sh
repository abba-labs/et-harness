#!/usr/bin/env bash
# Run in Ubuntu WSL from the Windows project drive.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
if [[ -z ${ET_KERNEL_TRIAL_ID:-} ]]; then
    exec bash scripts/postgres-local.sh test bash scripts/accept-stage1.sh "$@"
fi
svd=$(realpath -- "${1:?supply the ET6801 SVD file path}")
[[ -r "$svd" ]]
mkdir -p .local/tests
exec 9>.local/tests/stage1-run.lock
flock -n 9 || { echo "Another stage-one acceptance run is active" >&2; exit 1; }
run=$(mktemp -d "$root/.local/tests/stage1-$(date -u +%Y%m%d-%H%M%SZ)-XXXXXX")
echo "Evidence: $run"
mkdir "$run/raw"
export ET_KERNEL_PG_INSTANCE=stage1 ET_KERNEL_TEST_TRACE="$run/raw"
unset ET_KERNEL_DATABASE ET_KERNEL_AUTO_POLICY ET_KERNEL_SVD_DIR
pg() { bash scripts/postgres-local.sh "$@"; }
primary_state() {
    if ET_KERNEL_MANAGED_TRIAL= ET_KERNEL_PG_INSTANCE=local pg status >/dev/null 2>&1; then
        ET_KERNEL_MANAGED_TRIAL= ET_KERNEL_PG_INSTANCE=local pg psql -d postgres -Atc "select json_build_array(pg_postmaster_start_time(),current_setting('port'),current_setting('data_directory'))"
    else
        echo offline
    fi
}
primary_state > "$run/primary-before.txt"
{
    uname -a
    python3 --version
    python.exe --version
    bash scripts/cargo-local.sh --version
    find crates scripts -type f \( -name '*.rs' -o -name '*.toml' -o -name '*.sql' -o -name '*.py' -o -name '*.sh' \) -print0 |
        sort -z | xargs -0 sha256sum
    sha256sum Cargo.toml Cargo.lock examples/taxonomy.json examples/session.jsonl "$svd"
} > "$run/environment.txt"
bash scripts/cargo-local.sh test --workspace --locked --features postgres 2>&1 | tee "$run/rust-tests.txt"
bash scripts/cargo-local.sh build --release --locked --features postgres -p kernel-cli 2>&1 | tee "$run/build.txt"
sha256sum .local/target/release/kernel-cli >> "$run/environment.txt"
pg start
test_state="$root/.local/pg-stage1"
if [[ -n ${ET_KERNEL_TRIAL_ID:-} ]]; then test_state="$root/.local/r/$ET_KERNEL_TRIAL_ID/stage1"; fi
[[ $(pg psql -d postgres -Atc 'SHOW data_directory') == "$test_state/volume/cluster/data" ]]
[[ $(pg psql -d postgres -Atc 'SHOW port') == 55433 ]]
pg psql -d postgres -Atc "SELECT json_build_object('port',current_setting('port'),'data',current_setting('data_directory'),'fsync',current_setting('fsync'),'synchronous_commit',current_setting('synchronous_commit'),'server',version())" > "$run/postgres.json"
pg run python3 -u -B scripts/test-postgres.py --restart-local | tee "$run/benchmark.log"
benchmark=$(sed -n 's/^PASS //p' "$run/benchmark.log" | tail -1)
[[ -f "$benchmark" ]]
db=$(basename "$(dirname "$benchmark")")
WSLENV="${WSLENV:+$WSLENV:}ET_KERNEL_PG_INSTANCE:ET_KERNEL_TEST_TRACE/p" python.exe -B scripts/test-postgres.py --windows-client "$db" | tee "$run/windows.log"
pg run python3 -u -B scripts/stage1-real.py "$svd" "$run" | tee "$run/real.log"
primary_state > "$run/primary-after.txt"
cmp "$run/primary-before.txt" "$run/primary-after.txt"
python3 - "$benchmark" "$run" <<'PY'
import json, sys
from pathlib import Path
benchmark, run = map(Path, sys.argv[1:])
report = json.loads(benchmark.read_text())
real = json.loads((run/"real-summary.json").read_text())
groups = dict(report["query_benchmark"], windows=report["windows_client"]["read_timing"])
reads = {f"{group}/{op}": metrics[op]["client_ms"]["p95"]
         for group,metrics in groups.items() for op in ("context","lookup","inspect")}
reads.update({op:real["metrics"][op]["client_ms"]["p95"] for op in ("current","get_contribution")})
result = dict(benchmark=str(benchmark), hot_read_p95_ms=reads, limit_ms=50,
              passed=all(value < 50 for value in reads.values()))
(run/"acceptance.json").write_text(json.dumps(result,indent=2)+"\n")
if not result["passed"]:
    raise SystemExit("Hot read latency exceeded the target; see acceptance.json")
PY
echo "PASS $run/acceptance.json"
