#!/usr/bin/env bash
# Builds a Release notchi with the benchmark launch mode compiled in (NOTCHI_BENCH),
# under its own bundle identifier so it never shares defaults or keychain items with an
# installed copy, ad-hoc signed, and copies it to <out-dir>/<variant>/notchi.app.
#
# Usage: scripts/perf/build-bench.sh <variant-name> <out-dir>
set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "Usage: $0 <variant-name> <out-dir>" >&2
    exit 1
fi

variant="$1"
out_dir="$2"
repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
derived_data="${out_dir}/DerivedData"
log_dir="${out_dir}/logs"
mkdir -p "$derived_data" "$log_dir" "${out_dir}/${variant}"

log="${log_dir}/build-${variant}.log"
echo "Building ${variant} (log: ${log})"

xcodebuild build \
    -project "${repo_root}/notchi/notchi.xcodeproj" \
    -scheme notchi \
    -configuration Release \
    -destination "platform=macOS" \
    -derivedDataPath "$derived_data" \
    SWIFT_ACTIVE_COMPILATION_CONDITIONS="NOTCHI_BENCH" \
    PRODUCT_BUNDLE_IDENTIFIER="com.ruban.notchi.bench" \
    CODE_SIGN_IDENTITY="-" \
    CODE_SIGN_STYLE=Manual \
    DEVELOPMENT_TEAM="" \
    ENABLE_HARDENED_RUNTIME=NO \
    >"$log" 2>&1 || { tail -40 "$log" >&2; exit 1; }

app="${derived_data}/Build/Products/Release/notchi.app"
# Each variant gets a fresh folder name; ditto copies the bundle without deleting anything.
ditto "$app" "${out_dir}/${variant}/notchi.app"
git -C "$repo_root" rev-parse --short HEAD >"${out_dir}/${variant}/commit.txt"
git -C "$repo_root" diff --stat >>"${out_dir}/${variant}/commit.txt"
echo "Built ${out_dir}/${variant}/notchi.app"
