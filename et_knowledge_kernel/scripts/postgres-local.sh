#!/usr/bin/env bash
# Ubuntu WSL, no system package installation or service registration.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
base="$root/.local/postgres"
if [[ -n ${ET_KERNEL_MANAGED_TRIAL:-} ]]; then
    export ET_KERNEL_TRIAL_ID="$ET_KERNEL_MANAGED_TRIAL"
    if [[ ${ET_KERNEL_PG_INSTANCE:-local} == local ]]; then export ET_KERNEL_PG_INSTANCE=stage1; fi
fi
if [[ ${1:-} == test ]]; then
    shift
    exec bash scripts/postgres-test-volume.sh "$@"
fi
if [[ ${1:-} == run && ${ET_KERNEL_PG_INSTANCE:-local} == local ]]; then
    # Existing standalone test commands also acquire their own disk.
    for arg in "${@:2}"; do
        case "$arg" in
            */test-postgres.py|*/short-contribution-case.py|*/source-rank-case.py)
                shift; exec bash scripts/postgres-test-volume.sh "$@" ;;
        esac
    done
fi
case "${ET_KERNEL_PG_INSTANCE:-local}" in
    local) state="$base"; export PGPORT=55432 ;;
    stage1) state="$root/.local/pg-stage1"; export PGPORT=55433 ;;
    intake) state="$root/.local/pg-intake"; export PGPORT=55434 ;;
    *) echo "Unknown project PostgreSQL instance" >&2; exit 2 ;;
esac
if [[ ${ET_KERNEL_PG_INSTANCE:-local} != local && -n ${ET_KERNEL_TRIAL_ID:-} ]]; then
    [[ $ET_KERNEL_TRIAL_ID =~ ^[0-9a-f]{8}$ ]] || { echo "Invalid local test namespace" >&2; exit 2; }
    state="$root/.local/r/$ET_KERNEL_TRIAL_ID/$ET_KERNEL_PG_INSTANCE"
fi
volume="$state/volume"
image="$state/cluster.ext4"
export TMPDIR="$root/.local/tmp" PSQL_HISTORY=/dev/null
export PGHOST="$volume/socket" PGUSER="$(id -un)" PGDATABASE="${ET_KERNEL_DATABASE:-et_kernel}"
export PGDATA="$volume/cluster/data" PGCONNECT_TIMEOUT=5 PGAPPNAME=et-kernel
export ET_KERNEL_PG_STATE="$state"
bin="$base/dist/usr/lib/postgresql/18/bin"
share="$base/dist/usr/share/postgresql/18"
export LD_LIBRARY_PATH="$base/dist/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
mkdir -p "$state" "$base" "$TMPDIR"
install_packages() {
    mkdir -p "$base/packages" "$base/dist"
    local folder file digest url
    while read -r folder file digest; do
        url="https://archive.ubuntu.com/ubuntu/pool/main/$folder/$file"
        if [[ ! -f "$base/packages/$file" ]]; then
            curl.exe -q -fLsS --retry 2 "$url" -o "$(wslpath -w "$base/packages/$file.part")"
            mv "$base/packages/$file.part" "$base/packages/$file"
        fi
        echo "$digest  $base/packages/$file" | sha256sum -c - >&2
        dpkg-deb --fsys-tarfile "$base/packages/$file" | tar -xf - -C "$base/dist" --exclude='./usr/lib/postgresql/18/lib/bitcode'
    done <<'PACKAGES'
p/postgresql-18 postgresql-18_18.6-0ubuntu0.26.04.1_amd64.deb 0536716204dee9152dee758c252936ba41c93b7330395f8abb0c5b86558aa658
p/postgresql-18 postgresql-client-18_18.6-0ubuntu0.26.04.1_amd64.deb c46d1ace8f7d84a9648c63b566fff799b7ee3281db46ef6e7b99baf0fd7bd2e4
libu/liburing liburing2_2.14-1_amd64.deb c0f1ed55d2eaa6e5d1224513b787c71348c6ab983e9c4178a417a7ffac3a8a00
PACKAGES
    touch "$base/dist/.installed-18.6"
}
mount_volume() {
    # DrvFS cannot retain the owner-only mode required by PGDATA. The ext4 backing
    # file and mountpoint both live in this checkout. Never reformat an existing image.
    mkdir -p "$volume"
    if ! mountpoint -q "$volume"; then
        if [[ ! -e "$image" ]]; then
            local stage
            stage=$(mktemp "$state/new-volume.XXXXXXXX")
            truncate -s 1G "$stage"
            mkfs.ext4 -q -F -m 0 -L et_kernel "$stage"
            mv -T "$stage" "$image"
        fi
        wsl.exe -d "$WSL_DISTRO_NAME" -u root -- mount -o loop,nodev,nosuid,noexec "$image" "$volume"
    fi
    mountpoint -q "$volume" || { echo "Project data volume is not mounted" >&2; return 1; }
    if [[ ! -d "$PGHOST" ]]; then
        wsl.exe -d "$WSL_DISTRO_NAME" -u root -- install -d -m 700 -o "$(id -u)" -g "$(id -g)" "$PGHOST" "$volume/cluster"
    fi
}
start_cluster() {
    mount_volume
    if [[ ! -s "$PGDATA/PG_VERSION" ]]; then
        "$bin/initdb" -L "$share" -D "$PGDATA" --encoding=UTF8 --locale=C --auth-local=peer --auth-host=reject \
            -c listen_addresses= -c "unix_socket_directories=$PGHOST" -c unix_socket_permissions=0700 \
            -c "port=$PGPORT" -c jit=off -c dynamic_shared_memory_type=mmap >&2
    fi
    if ! "$bin/pg_ctl" status >/dev/null; then
        local output="$volume/cluster/postgres.log"
        if [[ -f "$output" && $(stat -c %s "$output") -ge 1048576 ]]; then
            mv -fT "$output" "$output.previous"
        fi
        "$bin/pg_ctl" -w -l "$output" -o "-c max_wal_size=128MB -c min_wal_size=32MB -c logging_collector=on -c log_filename=postgresql-%H.log -c log_rotation_age=1h -c log_rotation_size=0 -c log_truncate_on_rotation=on" start >&2
    fi
    if [[ $("$bin/psql" -XAt -d postgres -c "SELECT 1 FROM pg_database WHERE datname='et_kernel'") != 1 ]]; then
        "$bin/createdb" et_kernel
    fi
}
if [[ -z ${ET_KERNEL_SVD_DIR:-} && $PGDATABASE =~ ^[A-Za-z0-9_-]+$ ]]; then
    export ET_KERNEL_SVD_DIR="$root/.local/svd/$PGDATABASE"
    if [[ "$state" != "$base" ]]; then export ET_KERNEL_SVD_DIR="$state/svd/$PGDATABASE"; fi
fi
case "${1:-status}" in
    register-svd) shift; ET_KERNEL_REGISTRY_PSQL="$bin/psql" exec python3 scripts/register-svd.py "$@" ;;
    install|start)
        exec 9>"$state/control.lock"; flock -x 9
        if [[ ! -f "$base/dist/.installed-18.6" ]]; then
            (flock -x 8; [[ -f "$base/dist/.installed-18.6" ]] || install_packages) 8>"$base/install.lock"
        fi
        start_cluster 8>&- 9>&-
        ;;
    stop|restart)
        exec 9>"$state/control.lock"; flock -x 9; mount_volume
        if "$bin/pg_ctl" status >/dev/null; then "$bin/pg_ctl" -w -m fast stop; fi
        if [[ $1 == restart ]]; then start_cluster 8>&- 9>&-; fi
        ;;
    status) "$bin/pg_ctl" status ;;
    space)
        mountpoint -q "$volume" || { echo "Database volume is offline" >&2; exit 1; }
        exec python3 -B scripts/postgres-space.py "$bin/psql" "$volume"
        ;;
    psql) shift; exec "$bin/psql" -X --set=ON_ERROR_STOP=1 "$@" ;;
    agent)
        [[ $# == 3 ]] || { echo 'usage: agent TAXONOMY.json CONTRIBUTOR' >&2; exit 2; }
        if [[ -z ${ET_KERNEL_AUTO_POLICY+x} && $PGDATABASE =~ ^[A-Za-z0-9_-]+$ && -f "$state/policies/$PGDATABASE.json" ]]; then
            export ET_KERNEL_AUTO_POLICY="$state/policies/$PGDATABASE.json"
        fi
        exec bash scripts/cargo-local.sh run --quiet --release --locked -p kernel-cli --features postgres -- "$2" --postgres "$3"
        ;;
    run) shift; exec "$@" ;;
    *) echo "usage: $0 {install|start|stop|restart|status|space|psql|register-svd|agent|run|test}" >&2; exit 2 ;;
esac
