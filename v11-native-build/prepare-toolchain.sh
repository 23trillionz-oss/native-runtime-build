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
# The minimal pinned image lacks CA certificates. Bootstrap HTTPS trust from
# the exact already-verified public certifi wheel, not from unsigned packages,
# live archive fallback, or disabled TLS validation. The byte range below is
# the raw DEFLATE member for certifi/cacert.pem in this specific wheel.
CA_WHEEL="$ROOT/wheelhouse/certifi-2026.10.23-py3-none-any.whl"
[[ -f "$CA_WHEEL" && ! -L "$CA_WHEEL" ]] || { echo 'BLOCKED: pinned CA wheel missing or unsafe' >&2; exit 26; }
printf '%s  %s\n' 'e9b54de76e530bb6cf0ccd036787103acb58fd42ba930ea8bf948ddbaa2f61d1' "$CA_WHEEL" | sha256sum -c -
[[ "$(wc -c <"$CA_WHEEL")" -eq 135082 ]] || exit 26
KEYRING=/usr/share/keyrings/ubuntu-archive-keyring.gpg
[[ -f "$KEYRING" && -s "$KEYRING" ]] || { echo 'BLOCKED: pinned image Ubuntu archive keyring absent' >&2; exit 26; }
APT_ROOT="$(mktemp -d /etc/apt/v11-snapshot.XXXXXXXX)"
chmod 0755 "$APT_ROOT"
CA_FILE="$APT_ROOT/cacert.pem"
# Wrap the pinned ZIP deflate stream in a gzip header and its original CRC32/size.
# gzip checks the trailer; the full wheel and extracted PEM also have SHA-256 pins.
{
  printf '\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03'
  dd if="$CA_WHEEL" iflag=skip_bytes,count_bytes skip=376 count=129912 status=none
  printf '\x17\x1c\xd2\xd2\x57\x99\x03\x00'
} | gzip -dc >"$CA_FILE"
printf '%s  %s\n' '2ef52ad56b4803e264045c915e55c236cbfa045b84b81efefc218a19eb44bd2b' "$CA_FILE" | sha256sum -c -
[[ "$(wc -c <"$CA_FILE")" -eq 235863 ]] || exit 26
chmod 0644 "$CA_FILE"
# Explicit snapshot-only sources and a fresh lists directory prevent fallback
# to the live archive or cached indexes. Retain TLS AND Ubuntu archive signatures.
APT_SOURCE="$APT_ROOT/pinned.sources"
cat >"$APT_SOURCE" <<EOF
Types: deb
URIs: https://snapshot.ubuntu.com/ubuntu/$SNAPSHOT
Suites: noble noble-updates noble-backports noble-security
Components: main restricted universe multiverse
Architectures: amd64
Signed-By: $KEYRING
Snapshot: no
EOF
chmod 0644 "$APT_SOURCE"
mkdir -m 0755 "$APT_ROOT/lists"
APT_OPTS=(
  -o "Dir::Etc::sourcelist=$APT_SOURCE"
  -o 'Dir::Etc::sourceparts=-'
  -o "Dir::State::lists=$APT_ROOT/lists/"
  -o "Acquire::https::CAInfo=$CA_FILE"
  -o 'Acquire::https::Verify-Peer=true'
  -o 'Acquire::https::Verify-Host=true'
  -o 'Acquire::AllowInsecureRepositories=false'
  -o 'Acquire::AllowDowngradeToInsecureRepositories=false'
  -o 'APT::Get::AllowUnauthenticated=false'
  -o 'APT::Update::Error-Mode=any'
  -o 'Acquire::Retries=0'
)
apt-get "${APT_OPTS[@]}" update
DEBIAN_FRONTEND=noninteractive apt-get "${APT_OPTS[@]}" install -y --no-install-recommends \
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
