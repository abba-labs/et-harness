#!/usr/bin/env bash
# Run under Linux/WSL. Keep toolchain, build output, Cargo cache and temp files in this checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
project=$(pwd -P)
export TMPDIR="$project/.local/tmp" CARGO_HOME="$project/.local/cargo" CARGO_TARGET_DIR="$project/.local/target"
mkdir -p "$TMPDIR" "$CARGO_HOME" "$CARGO_TARGET_DIR"
bundle="$project/.local/toolchains/rust-1.85.1"
if [[ -d "$bundle" ]]; then
    (
        flock -x 9
        if [[ ! -x "$bundle/installed/bin/cargo" ]]; then
            python3 - "$bundle" <<'PY'
import hashlib, pathlib, sys, tomllib
p = pathlib.Path(sys.argv[1])
manifest = tomllib.loads((p / 'manifest.toml').read_text())
for pkg in ('cargo', 'rustc', 'rust-std'):
    with (p / (pkg + '.tar.xz')).open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    if digest != manifest['pkg'][pkg]['target']['x86_64-unknown-linux-gnu']['xz_hash']:
        raise SystemExit('Archive checksum mismatch: ' + pkg)
PY
            stage=$(mktemp -d "$bundle/install.XXXXXX")
            triple=x86_64-unknown-linux-gnu
            for package in rustc rust-std cargo; do
                prefix="$package-1.85.1-$triple"
                case "$package" in
                    rustc) members=("$prefix/rustc/bin" "$prefix/rustc/lib") ;;
                    rust-std) members=("$prefix/rust-std-$triple/lib") ;;
                    cargo) members=("$prefix/cargo/bin") ;;
                esac
                tar -xJf "$bundle/$package.tar.xz" --strip-components=2 -C "$stage" "${members[@]}"
            done
            "$stage/bin/rustc" --version >&2
            mv -T "$stage" "$bundle/installed"
        fi
    ) 9>"$bundle/install.lock"
    export PATH="$bundle/installed/bin:$PATH"
fi
if [[ -d "$bundle/vendor" ]]; then
    exec cargo --offline --config 'source.crates-io.replace-with="project-vendor"' \
        --config "source.project-vendor.directory=\"$bundle/vendor\"" "$@"
fi
exec cargo "$@"
