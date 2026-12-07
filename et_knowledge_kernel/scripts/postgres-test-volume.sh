#!/usr/bin/env bash
# Run a whole test, including its readers and restarts, on one disposable project disk.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
(( $# > 0 )) || { echo "Supply a test command" >&2; exit 2; }
pg=(bash scripts/postgres-local.sh)
if [[ -n ${ET_KERNEL_MANAGED_TRIAL:-} ]]; then
    [[ ${ET_KERNEL_TRIAL_ID:-} == "$ET_KERNEL_MANAGED_TRIAL" && ${ET_KERNEL_PG_INSTANCE:-} != local ]]
    exec "${pg[@]}" run "$@"
fi
mkdir -p "$root/.local/r" "$root/.local/tests/storage"
release_scope() {
    local scope=$1 id=$2 instance state vol img device
    [[ "$scope" == "$root/.local/r/$id" && $(realpath "$scope") == "$scope" && $id =~ ^[a-f0-9]{8}$ ]] || exit 1
    [[ -f "$scope/.disposable" && $(cat "$scope/.disposable") == "$id" ]] || exit 1
    for instance in stage1 intake; do
        state="$scope/$instance"
        [[ -d "$state" ]] || continue
        vol="$state/volume"
        img="$state/cluster.ext4"
        if mountpoint -q "$vol"; then
            device=$(findmnt -n -o SOURCE --target "$vol")
            [[ $(wsl.exe -d "$WSL_DISTRO_NAME" -u root -- losetup --list --noheadings --raw --output BACK-FILE "$device") == "$img" ]] || exit 1
            if ET_KERNEL_MANAGED_TRIAL="$id" ET_KERNEL_PG_INSTANCE="$instance" "${pg[@]}" status >/dev/null 2>&1; then
                ET_KERNEL_MANAGED_TRIAL="$id" ET_KERNEL_PG_INSTANCE="$instance" "${pg[@]}" stop >&2
            fi
            wsl.exe -d "$WSL_DISTRO_NAME" -u root -- umount "$vol"
        fi
    done
    # Refuse to traverse a surviving mount or a replaced run directory.
    if findmnt -rn -o TARGET | awk -v p="$scope" '$0==p || index($0,p"/")==1 {found=1} END {exit !found}'; then exit 1; fi
    rm -rf --one-file-system -- "$scope"
    [[ ! -e "$scope" ]]
}
# Only disks created by this runner have both markers. A live test owns the lock.
for marker in "$root"/.local/r/*/.disposable; do
    [[ -f "$marker" ]] || continue
    stale=${marker%/*}
    (
        exec 8<"$stale/.owner.lock" || exit 0
        flock -n 8 || exit 0
        [[ -f "$marker" ]] || exit 0
        release_scope "$stale" "${stale##*/}"
    )
done
id=$(python3 -c 'import secrets; print(secrets.token_hex(4))')
scope="$root/.local/r/$id"
mkdir -- "$scope"
exec 8>"$scope/.owner.lock"
flock -x 8
printf '%s\n' "$id" > "$scope/.disposable"
export ET_KERNEL_MANAGED_TRIAL="$id" ET_KERNEL_TRIAL_ID="$id" ET_KERNEL_PG_INSTANCE=stage1
export WSLENV="${WSLENV:+$WSLENV:}ET_KERNEL_PG_INSTANCE:ET_KERNEL_TRIAL_ID:ET_KERNEL_MANAGED_TRIAL"
unset ET_KERNEL_DATABASE ET_KERNEL_SVD_DIR ET_KERNEL_AUTO_POLICY PGDATABASE PGHOST PGPORT PGDATA
report="$root/.local/tests/storage/latest.json"
echo "PostgreSQL test volume $id" >&2
cleanup() {
    local status=$?
    trap - EXIT HUP INT TERM
    set -e
    release_scope "$scope" "$id"
    python3 - "$report" "$id" "$status" <<'PY'
import json, sys
from pathlib import Path
report, trial, status = sys.argv[1:]
temp = Path(report).with_suffix("."+trial+".tmp")
temp.write_text(json.dumps(dict(trial=trial, command_status=int(status), remaining_image_bytes=0))+"\n")
temp.replace(report)
PY
    exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
"${pg[@]}" start
"${pg[@]}" run "$@"
