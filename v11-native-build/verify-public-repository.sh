#!/usr/bin/env bash
set -euo pipefail
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)"
shopt -s dotglob nullglob
EXPECTED_FILES=(
  './.github/workflows/build-native-runtime.yml'
  './SHA256SUMS'
  './v11-native-build/README.md'
  './v11-native-build/build-runtime.sh'
  './v11-native-build/install-test-deps.sh'
  './v11-native-build/native-dependency-audit.py'
  './v11-native-build/prepare-toolchain.sh'
  './v11-native-build/requirements-stage12-test.lock'
  './v11-native-build/resource-guard-run.py'
  './v11-native-build/sources.lock.json'
  './v11-native-build/sqlite-smoke.py'
  './v11-native-build/toolchain.lock'
  './v11-native-build/verify-inputs.py'
  './v11-native-build/verify-public-repository.py'
  './v11-native-build/verify-public-repository.sh'
  './v11-native-build/verify-build-output.py'
  './v11-native-build/finalize-build-accounting.py'
  './v11-native-build/wheelhouse/SHA256SUMS'
  './v11-native-build/wheelhouse/anyio-4.15.1-py3-none-any.whl'
  './v11-native-build/wheelhouse/certifi-2026.10.23-py3-none-any.whl'
  './v11-native-build/wheelhouse/h11-0.16.0-py3-none-any.whl'
  './v11-native-build/wheelhouse/httpcore-1.0.9-py3-none-any.whl'
  './v11-native-build/wheelhouse/httpx-0.28.1-py3-none-any.whl'
  './v11-native-build/wheelhouse/idna-3.20-py3-none-any.whl'
  './v11-native-build/wheelhouse/iniconfig-2.3.1-py3-none-any.whl'
  './v11-native-build/wheelhouse/packaging-26.4-py3-none-any.whl'
  './v11-native-build/wheelhouse/pluggy-1.7.0-py3-none-any.whl'
  './v11-native-build/wheelhouse/protobuf-5.29.6-cp38-abi3-manylinux2014_x86_64.whl'
  './v11-native-build/wheelhouse/pygments-2.21.0-py3-none-any.whl'
  './v11-native-build/wheelhouse/pytest-9.1.1-py3-none-any.whl'
  './v11-native-build/wheelhouse/typing_extensions-4.16.0-py3-none-any.whl'
  './v11-native-build/wheelhouse/websockets-15.0.1-py3-none-any.whl'
)
EXPECTED_DIRS=(
  './.github'
  './.github/workflows'
  './v11-native-build'
  './v11-native-build/wheelhouse'
)
ACTUAL_FILES=()
ACTUAL_DIRS=()
ACTUAL_LINKS=()
scan_dir() {
  local directory="$1" path rel
  [[ -d "$directory" && ! -L "$directory" ]] || { echo "BLOCKED: expected directory missing or unsafe: $directory" >&2; return 1; }
  for path in "$directory"/*; do
    [[ -e "$path" || -L "$path" ]] || continue
    # The walk runs after `cd "$ROOT"`, so `path` is already relative.
    rel="$path"
    if [[ -L "$path" ]]; then
      ACTUAL_LINKS+=("$rel")
    elif [[ -d "$path" ]]; then
      ACTUAL_DIRS+=("$rel")
    else
      ACTUAL_FILES+=("$rel")
    fi
  done
}
cd "$ROOT"
# The repository's .git metadata is not part of the checked-out build payload.
if [[ -e ./.git || -L ./.git ]]; then
  [[ -d ./.git && ! -L ./.git ]] || { echo 'BLOCKED: .git metadata is not a real directory' >&2; exit 46; }
fi
for entry in ./*; do
  [[ -e "$entry" || -L "$entry" ]] || continue
  [[ "$entry" == './.git' ]] && continue
  if [[ -L "$entry" ]]; then ACTUAL_LINKS+=("$entry")
  elif [[ -d "$entry" ]]; then ACTUAL_DIRS+=("$entry")
  else ACTUAL_FILES+=("$entry")
  fi
done
scan_dir './.github'
scan_dir './.github/workflows'
scan_dir './v11-native-build'
scan_dir './v11-native-build/wheelhouse'
if ((${#ACTUAL_LINKS[@]})); then printf 'BLOCKED: symlink paths present: %s\n' "${ACTUAL_LINKS[*]}" >&2; exit 40; fi
if ! cmp -s <(printf '%s\0' "${EXPECTED_FILES[@]}" | LC_ALL=C sort -z) <(printf '%s\0' "${ACTUAL_FILES[@]}" | LC_ALL=C sort -z); then
  echo 'BLOCKED: filesystem file paths differ from exact public allowlist' >&2
  exit 41
fi
if ! cmp -s <(printf '%s\0' "${EXPECTED_DIRS[@]}" | LC_ALL=C sort -z) <(printf '%s\0' "${ACTUAL_DIRS[@]}" | LC_ALL=C sort -z); then
  echo 'BLOCKED: filesystem directory paths differ from exact public allowlist' >&2
  exit 42
fi
for rel in "${EXPECTED_DIRS[@]}"; do
  [[ -d "$rel" && ! -L "$rel" ]] || { echo "BLOCKED: expected real directory missing or unsafe: $rel" >&2; exit 44; }
done
for rel in "${EXPECTED_FILES[@]}"; do
  [[ -f "$rel" && ! -L "$rel" ]] || { echo "BLOCKED: expected regular file missing or unsafe: $rel" >&2; exit 45; }
done
BUILD_SCRIPT='./v11-native-build/build-runtime.sh'
[[ -s "$BUILD_SCRIPT" && "$(wc -c <"$BUILD_SCRIPT")" -ge 4096 ]] || { echo 'BLOCKED: native build implementation is empty or implausibly short' >&2; exit 46; }
for required in 'sqlite-configure' 'python-configure' 'native-dependency-audit.py' 'verify-build-output.py' 'v11-linux-native-runtime.tar.gz' 'V11_NATIVE_BUILD=PASS_COMPLETE_GENERIC_RUNTIME_BUILD'; do
  grep -Fq "$required" "$BUILD_SCRIPT" || { echo "BLOCKED: native build implementation lacks required operation marker: $required" >&2; exit 46; }
done
EXPECTED_MANIFEST="$(for rel in "${EXPECTED_FILES[@]}"; do [[ "$rel" == './SHA256SUMS' ]] && continue; sha256sum "${rel#./}"; done | LC_ALL=C sort -k2)"
ACTUAL_MANIFEST="$(LC_ALL=C sort -k2 SHA256SUMS)"
[[ "$ACTUAL_MANIFEST" == "$EXPECTED_MANIFEST" ]] || { echo 'BLOCKED: SHA256SUMS inventory differs from exact allowlist' >&2; exit 43; }
sha256sum -c SHA256SUMS
echo "PUBLIC_REPOSITORY_FILESYSTEM_GATE=PASS exact_files=${#ACTUAL_FILES[@]} exact_directories=${#ACTUAL_DIRS[@]}"
