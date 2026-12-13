#!/usr/bin/env bash
set -euo pipefail
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)"
SNAPSHOT="20261212T000000Z"
EXPECTED_IMAGE="sha256:b7521181b30c566b297c6b60a0a59124213353c05552c67c76285ffef2866486"
# This environment-variable comparison is defense in depth, not container attestation.
# The pinned image is enforced by build-native-runtime.yml; invoke this mutating
# bootstrap only through that reviewed workflow, never as a local proof of image identity.
[[ "${GITHUB_ACTIONS:-}" == true && "${GITHUB_JOB:-}" == build && -f /.dockerenv ]] || { echo 'BLOCKED: apt mutation is allowed only inside the Actions disposable container job' >&2; exit 19; }
BUILD_SCRIPT="$ROOT/build-runtime.sh"
[[ -f "$BUILD_SCRIPT" && ! -L "$BUILD_SCRIPT" && -s "$BUILD_SCRIPT" ]] || { echo 'BLOCKED: complete nonempty build-runtime.sh required before apt' >&2; exit 19; }
for required in 'sqlite-configure' 'python-configure' 'native-dependency-audit.py' 'verify-build-output.py' 'v11-linux-native-runtime.tar.gz' 'V11_NATIVE_BUILD=PASS_COMPLETE_GENERIC_RUNTIME_BUILD'; do
  grep -Fq "$required" "$BUILD_SCRIPT" || { echo "BLOCKED: build implementation missing $required before apt" >&2; exit 19; }
done
[[ "${V11_BUILD_IMAGE_DIGEST:-}" == "$EXPECTED_IMAGE" ]] || { echo 'BLOCKED: expected pinned Ubuntu image identity missing' >&2; exit 19; }
[[ "$(id -u)" == 0 ]] || { echo 'BLOCKED: root is required only in the disposable pinned build container' >&2; exit 20; }
[[ "$(uname -m)" == x86_64 ]] || { echo 'BLOCKED: expected x86_64 build container' >&2; exit 21; }
grep -qx 'ID=ubuntu' /etc/os-release || { echo 'BLOCKED: expected Ubuntu build container' >&2; exit 22; }
grep -qx 'VERSION_ID="24.04"' /etc/os-release || { echo 'BLOCKED: expected Ubuntu 24.04' >&2; exit 23; }
RUNNER_TEMP="${RUNNER_TEMP:-}"
[[ -n "$RUNNER_TEMP" && -d "$RUNNER_TEMP" && ! -L "$RUNNER_TEMP" ]] || { echo 'BLOCKED: RUNNER_TEMP absent, not a directory, or a symlink' >&2; exit 24; }
RUNNER_TEMP="$(cd "$RUNNER_TEMP" && pwd -P)"
RECEIPT_DIR="${V11_TOOLCHAIN_RECEIPT_DIR:-$RUNNER_TEMP/v11-toolchain-receipt}"
[[ "$RECEIPT_DIR" == "$RUNNER_TEMP/v11-toolchain-receipt" && ! -e "$RECEIPT_DIR" && ! -L "$RECEIPT_DIR" ]] || { echo 'BLOCKED: unsafe or pre-existing toolchain receipt path' >&2; exit 25; }
APT_SNAPSHOT_FILE=/etc/apt/apt.conf.d/90-v11-pinned-snapshot
[[ ! -e "$APT_SNAPSHOT_FILE" && ! -L "$APT_SNAPSHOT_FILE" ]] || { echo 'BLOCKED: pinned snapshot config path already exists' >&2; exit 26; }
printf 'APT::Snapshot "%s";\n' "$SNAPSHOT" >/etc/apt/apt.conf.d/90-v11-pinned-snapshot
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  build-essential pkg-config ca-certificates curl xz-utils tar gzip \
  zlib1g-dev libssl-dev libbz2-dev libreadline-dev libncursesw5-dev \
  libffi-dev liblzma-dev libgdbm-dev libgdbm-compat-dev uuid-dev \
  libexpat1-dev libzstd-dev python3 gawk
mkdir -m 0700 "$RECEIPT_DIR"
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | LC_ALL=C sort >"$RECEIPT_DIR/installed-packages.tsv"
getconf GNU_LIBC_VERSION >"$RECEIPT_DIR/glibc.txt"
gcc --version | head -n 1 >"$RECEIPT_DIR/gcc.txt"
ld --version | head -n 1 >"$RECEIPT_DIR/linker.txt"
pkg-config --version >"$RECEIPT_DIR/pkg-config.txt"
printf '%s\n' "$SNAPSHOT" >"$RECEIPT_DIR/apt-snapshot.txt"
