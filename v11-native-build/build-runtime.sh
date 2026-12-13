#!/usr/bin/env bash
set -euo pipefail
umask 022
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)"
[[ -f "$ROOT/build-runtime.sh" && ! -L "$ROOT/build-runtime.sh" && -s "$ROOT/build-runtime.sh" ]] || { echo 'BLOCKED: complete nonempty build-runtime.sh required' >&2; exit 29; }
for required in 'sqlite-configure' 'python-configure' 'native-dependency-audit.py' 'verify-build-output.py' 'v11-linux-native-runtime.tar.gz' 'V11_NATIVE_BUILD=PASS_COMPLETE_GENERIC_RUNTIME_BUILD'; do
  grep -Fq "$required" "$ROOT/build-runtime.sh" || { echo "BLOCKED: build implementation missing required operation marker: $required" >&2; exit 29; }
done
(( $# <= 1 )) || { echo 'usage: build-runtime.sh [--offline|--fetch]' >&2; exit 2; }
MODE="${1:---offline}"
[[ "$MODE" == --offline || "$MODE" == --fetch ]] || exit 2
[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || { echo 'BLOCKED: native Linux x86_64 required; no ARM64 or cross-build substitution' >&2; exit 30; }
grep -qx 'ID=ubuntu' /etc/os-release && grep -qx 'VERSION_ID="24.04"' /etc/os-release || { echo 'BLOCKED: Ubuntu 24.04 LTS required' >&2; exit 31; }
[[ "$(getconf GNU_LIBC_VERSION)" == 'glibc 2.39' ]] || { echo 'BLOCKED: Ubuntu 24.04 glibc 2.39 required' >&2; exit 32; }
for c in cc make pkg-config tar xz sha256sum readelf ldd python3 du df curl tee awk dpkg-query; do command -v "$c" >/dev/null || { echo "BLOCKED: missing $c" >&2; exit 33; }; done
python3 "$ROOT/verify-inputs.py" --wheels-only
RUNNER_TEMP="${RUNNER_TEMP:-}"
[[ -n "$RUNNER_TEMP" && -d "$RUNNER_TEMP" && ! -L "$RUNNER_TEMP" ]] || { echo 'BLOCKED: an existing non-symlink RUNNER_TEMP is required' >&2; exit 34; }
RUNNER_TEMP="$(cd "$RUNNER_TEMP" && pwd -P)"
OUT="${V11_OUTPUT_DIR:-$RUNNER_TEMP/v11-native-output}"
[[ "$OUT" == "$RUNNER_TEMP/v11-native-output" ]] || { echo 'BLOCKED: output must remain inside the fixed RUNNER_TEMP destination' >&2; exit 34; }
[[ ! -e "$OUT" && ! -L "$OUT" ]] || { echo "BLOCKED: output path exists: $OUT" >&2; exit 34; }
BUILD="$(mktemp -d "$RUNNER_TEMP/v11-native-build.XXXXXXXX")"
MARKER="$BUILD/.v11-owned-build-root"; printf '%s\n' "$ROOT" >"$MARKER"
mkdir -m 0700 "$OUT"; OUT="$(cd "$OUT" && pwd -P)"
mkdir -m 0700 "$OUT/receipts"
mkdir -m 0700 "$BUILD/tmp"
export TMPDIR="$BUILD/tmp" TEMP="$BUILD/tmp" TMP="$BUILD/tmp" LC_ALL=C TZ=UTC PYTHONHASHSEED=0 SOURCE_DATE_EPOCH=1797033600
SCRATCH_CAP=905969664; ARTIFACT_CAP=134217728; RESERVE=33554432
check_budget() {
  local s o f
  s=$(du -sk "$BUILD" | awk '{print $1*1024}'); o=$(du -sk "$OUT" | awk '{print $1*1024}'); f=$(df -Pk "$BUILD" | awk 'NR==2 {print $4*1024}')
  ((s<=SCRATCH_CAP && o<=ARTIFACT_CAP && s+o+RESERVE<=1073741824 && f>=RESERVE)) || { echo "BLOCKED: bounded allocation failed scratch=$s output=$o free=$f" >&2; return 40; }
}
run_guarded() {
  local stage="$1"; shift
  python3 "$ROOT/resource-guard-run.py" --scratch "$BUILD" --output "$OUT" --stage "$stage" --max-gap-ms 500 -- \
    "$@" || return $?
  check_budget
}
cleanup() {
  local rc=$?
  trap - EXIT
  if ((rc==0)); then
    case "$BUILD" in "$RUNNER_TEMP"/v11-native-build.*) [[ -f "$MARKER" && "$(cat "$MARKER")" == "$ROOT" ]] && rm -rf -- "$BUILD" || { echo 'cleanup identity mismatch; preserving scratch' >&2; exit 90; } ;; *) echo 'unsafe cleanup path; preserving scratch' >&2; exit 91 ;; esac
  else echo "Build failure evidence retained: $BUILD" >&2; fi
  exit "$rc"
}
trap cleanup EXIT
exec > >(tee -a "$BUILD/build.log") 2>&1
check_budget
SRC="$BUILD/sources"; mkdir -m 0700 "$SRC"
if [[ "$MODE" == --fetch ]]; then
  run_guarded python-source-fetch curl --fail --location --silent --show-error --max-time 180 --retry 0 https://www.python.org/ftp/python/3.14.7/Python-3.14.7.tar.xz -o "$SRC/Python-3.14.7.tar.xz"
  run_guarded sqlite-source-fetch curl --fail --location --silent --show-error --max-time 180 --retry 0 https://www.sqlite.org/2026/sqlite-autoconf-3530400.tar.gz -o "$SRC/sqlite-autoconf-3530400.tar.gz"
else run_guarded source-copy cp "$ROOT/sources/Python-3.14.7.tar.xz" "$ROOT/sources/sqlite-autoconf-3530400.tar.gz" "$SRC/"; fi
printf '%s  %s\n' '3b48dac8fb59f62eaa67ac83c1eb12bda1b7a08406dd286e252c11a66be27f81' "$SRC/Python-3.14.7.tar.xz" | sha256sum -c -
python3 - "$SRC/sqlite-autoconf-3530400.tar.gz" <<'PY'
import hashlib,sys
h=hashlib.sha3_256()
with open(sys.argv[1],'rb') as f:
    for b in iter(lambda:f.read(1<<20),b''): h.update(b)
assert h.hexdigest()=='454e45f61c6bd75b7420e7190732dea03ce6639c63ada47bbc592f67fc340338', 'SQLite SHA3-256 mismatch'
print('SQLite SHA3-256 PASS',h.hexdigest())
PY
xz -t "$SRC/Python-3.14.7.tar.xz"; tar -tzf "$SRC/sqlite-autoconf-3530400.tar.gz" >/dev/null; check_budget
mkdir -m 0700 "$BUILD/py-src" "$BUILD/sql-src" "$BUILD/sql-build" "$BUILD/stage"
run_guarded python-source-extract tar -xJf "$SRC/Python-3.14.7.tar.xz" --no-same-owner --no-same-permissions -C "$BUILD/py-src" --strip-components=1
run_guarded sqlite-source-extract tar -xzf "$SRC/sqlite-autoconf-3530400.tar.gz" --no-same-owner --no-same-permissions -C "$BUILD/sql-src" --strip-components=1
SQL_PREFIX="$BUILD/stage/usr/local"; mkdir -p "$SQL_PREFIX"; cd "$BUILD/sql-build"
run_guarded sqlite-configure env CFLAGS='-O2 -g0 -fPIC -march=x86-64 -mtune=generic -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_RTREE -DSQLITE_ENABLE_SESSION -DSQLITE_ENABLE_PREUPDATE_HOOK' "$BUILD/sql-src/configure" --prefix=/usr/local --disable-shared --enable-static
run_guarded sqlite-make make -j2
run_guarded sqlite-install make DESTDIR="$BUILD/stage" install
cd "$BUILD/py-src"
# Link the staged, PIC static SQLite explicitly, including its transitive
# static dependencies. The installed .pc file describes /usr/local, not
# DESTDIR; pkg-config's default non-static flags omit Libs.private.
[[ -f "$SQL_PREFIX/lib/libsqlite3.a" && -f "$SQL_PREFIX/include/sqlite3.h" ]] || { echo 'BLOCKED: staged SQLite inputs absent' >&2; exit 37; }
run_guarded python-configure env CPPFLAGS="-I$SQL_PREFIX/include" LDFLAGS="-L$SQL_PREFIX/lib" LIBSQLITE3_CFLAGS="-I$SQL_PREFIX/include" LIBSQLITE3_LIBS="$SQL_PREFIX/lib/libsqlite3.a -lm -lz -ldl -pthread" CFLAGS='-O2 -g0 -march=x86-64 -mtune=generic' ./configure --prefix=/usr/local --enable-shared --with-ensurepip=install --with-system-expat
grep -qx 'MODULE__SQLITE3_STATE=yes' Makefile || { echo 'BLOCKED: CPython configure did not enable _sqlite3' >&2; exit 37; }
run_guarded python-make make -j2
# Verify actual Python/SQLite behavior before spending time installing it.
run_guarded python-built-sqlite-smoke env LD_LIBRARY_PATH="$BUILD/py-src" PYTHONDONTWRITEBYTECODE=1 ./python "$ROOT/sqlite-smoke.py"
# CPython 3.14 compileall -j0 uses a forkserver with temporary Unix sockets.
# Serial bytecode generation avoids those IPC entries without relaxing the
# storage monitor's rejection of unexpected special files.
run_guarded python-install make altinstall COMPILEALL_OPTS=-j1 DESTDIR="$BUILD/stage"
RUNTIME="$BUILD/runtime"; mkdir -m 0755 -p "$RUNTIME/root/usr" "$RUNTIME/bin" "$RUNTIME/wheelhouse"
# Same-filesystem rename of the owned staged tree avoids keeping an unnecessary
# second full installed runtime during packaging and verification.
[[ ! -e "$RUNTIME/root/usr/local" && ! -L "$RUNTIME/root/usr/local" ]] || exit 38
run_guarded runtime-move mv -T -- "$BUILD/stage/usr/local" "$RUNTIME/root/usr/local"
run_guarded wheelhouse-copy cp "$ROOT/wheelhouse/"*.whl "$RUNTIME/wheelhouse/"
cp "$ROOT/wheelhouse/SHA256SUMS" "$RUNTIME/wheelhouse/SHA256SUMS"
cp "$ROOT/requirements-stage12-test.lock" "$ROOT/sources.lock.json" "$ROOT/sqlite-smoke.py" "$ROOT/install-test-deps.sh" "$ROOT/verify-inputs.py" "$RUNTIME/"
cat >"$RUNTIME/bin/v11-python" <<'WRAPPER'
#!/usr/bin/env bash
set -euo pipefail
HERE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)"
ROOT="$(cd "$HERE/../root" && pwd -P)"
export PYTHONHOME="$ROOT/usr/local"
export LD_LIBRARY_PATH="$ROOT/usr/local/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$ROOT/usr/local/bin/python3.14" "$@"
WRAPPER
chmod 0555 "$RUNTIME/bin/v11-python"; PY="$RUNTIME/bin/v11-python"
PYTHONDONTWRITEBYTECODE=1 "$PY" -c 'import sys,sqlite3; assert sys.version_info[:3]==(3,14,7); assert sqlite3.sqlite_version=="3.53.4"; print(sys.version,sqlite3.sqlite_version)' >"$BUILD/version.txt"
run_guarded sqlite-behavior-test env TMPDIR="$BUILD/tmp" TEMP="$BUILD/tmp" TMP="$BUILD/tmp" PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/sqlite-smoke.py" >"$BUILD/sqlite-smoke.json"
# Repository scripts are mode 100644. Invoke the shell helper through Bash.
# Preserve the original failure status and expose a bounded diagnostic tail.
if run_guarded locked-dependency-install env TMPDIR="$BUILD/tmp" TEMP="$BUILD/tmp" TMP="$BUILD/tmp" PIP_CACHE_DIR="$BUILD/pip-cache" PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 bash "$ROOT/install-test-deps.sh" "$PY" "$BUILD/test-deps" >"$BUILD/test-dependencies.log" 2>&1; then
  tail -c 32768 "$BUILD/test-dependencies.log"
else
  rc=$?
  echo "BLOCKED: locked-dependency-install exit=$rc" >&2
  tail -c 32768 "$BUILD/test-dependencies.log" >&2
  exit "$rc"
fi
run_guarded locked-dependency-import-test env TMPDIR="$BUILD/tmp" TEMP="$BUILD/tmp" TMP="$BUILD/tmp" PYTHONPATH="$BUILD/test-deps" PYTHONDONTWRITEBYTECODE=1 "$PY" -c 'import pytest,google.protobuf,httpx,websockets; print("imports PASS",pytest.__version__,google.protobuf.__version__,httpx.__version__,websockets.__version__)' >"$BUILD/dependency-imports.txt"
run_guarded native-dependency-audit python3 "$ROOT/native-dependency-audit.py" "$RUNTIME/root/usr/local" "$BUILD/native-dependencies.json"
mkdir -p "$OUT/receipts"; cp "$BUILD/version.txt" "$OUT/receipts/"; cp "$BUILD/sqlite-smoke.json" "$OUT/receipts/"; cp "$BUILD/dependency-imports.txt" "$OUT/receipts/"; cp "$BUILD/test-dependencies.log" "$OUT/receipts/"; cp "$BUILD/native-dependencies.json" "$OUT/receipts/"; cp "$BUILD/build.log" "$OUT/receipts/"
RECEIPT_DIR="${V11_TOOLCHAIN_RECEIPT_DIR:-${RUNNER_TEMP:-/tmp}/v11-toolchain-receipt}"
[[ -d "$RECEIPT_DIR" ]] || { echo 'BLOCKED: pinned toolchain installation receipt absent' >&2; exit 36; }
mkdir -m 0700 "$OUT/receipts/toolchain"; cp -a "$RECEIPT_DIR/." "$OUT/receipts/toolchain/"
python3 - "$OUT" "$ROOT/sources.lock.json" <<'PY' >"$OUT/build-receipt.json"
import hashlib,json,platform,subprocess,sys
out,lock=sys.argv[1:]
def first(*a): return subprocess.check_output(a,text=True).splitlines()[0]
pkgs=subprocess.check_output(['dpkg-query','-W','-f=${Package}\\t${Version}\\t${Architecture}\\n'],text=True).splitlines()
print(json.dumps({"schema":"v11-linux-native-runtime-build-receipt-v1","target":json.load(open(lock))['target'],"arch":platform.machine(),"glibc":first('getconf','GNU_LIBC_VERSION'),"toolchain":{"gcc":first('gcc','--version'),"make":first('make','--version'),"ld":first('ld','--version'),"pkg_config":first('pkg-config','--version')},"installed_package_inventory_sha256":hashlib.sha256(('\n'.join(pkgs)+'\n').encode()).hexdigest(),"source_lock_sha256":hashlib.sha256(open(lock,'rb').read()).hexdigest(),"sqlite_smoke":"PASS","linux_locked_dependency_imports":"PASS","contains_v11_source":False,"product_runner_acceptance":False,"git_provenance":False},sort_keys=True,indent=2))
PY
(cd "$RUNTIME" && find . -type f -print0 | sort -z | xargs -0 sha256sum >"$BUILD/runtime-files.sha256"); cp "$BUILD/runtime-files.sha256" "$RUNTIME/SHA256SUMS"
# Write the archive directly into the bounded, monitored output tree.
# Do not keep a second compressed copy in scratch during extraction tests.
run_guarded runtime-package tar -C "$BUILD" --sort=name --mtime='@0' --owner=0 --group=0 --numeric-owner -czf "$OUT/v11-linux-native-runtime.tar.gz" runtime
python3 - "$OUT" <<'PY'
import hashlib,json,sys
from pathlib import Path
out=Path(sys.argv[1]); archive=out/'v11-linux-native-runtime.tar.gz'
def h(p):
 x=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1<<20),b''): x.update(b)
 return x.hexdigest()
p=out/'build-receipt.json'; r=json.loads(p.read_text())
r.update({"runtime_archive":"v11-linux-native-runtime.tar.gz","runtime_archive_sha256":h(archive),"sqlite_behavior_sha256":h(out/'receipts/sqlite-smoke.json'),"native_dependency_manifest_sha256":h(out/'receipts/native-dependencies.json'),"sqlite_smoke":"PASS","packaged_runtime_smoke":"PENDING","product_runner_acceptance":False})
p.write_text(json.dumps(r,sort_keys=True,indent=2)+'\n')
PY
# Outer manifest keys must match canonical relative names in verify_manifest.
(cd "$OUT" && find . -type f ! -path './SHA256SUMS' -printf '%P\0' | sort -z | xargs -0 sha256sum >SHA256SUMS)
run_guarded packaged-runtime-validation python3 "$ROOT/verify-build-output.py" --phase run --output "$OUT" --extract "$BUILD/verified-runtime" --dependency-target "$BUILD/test-deps"
cp "$BUILD/build.log" "$OUT/receipts/build.log"
python3 - "$OUT" <<'PY'
import hashlib,json,os,sys
from pathlib import Path
out=Path(sys.argv[1])
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1<<20),b''): h.update(block)
    return h.hexdigest()
smoke=out/'receipts/packaged-runtime-smoke.json'
imports=out/'receipts/packaged-dependency-imports.txt'
receipt=out/'build-receipt.json'
r=json.loads(receipt.read_text())
r.update({"packaged_runtime_smoke":"PASS","packaged_runtime_smoke_sha256":digest(smoke),"packaged_dependency_imports_sha256":digest(imports)})
fd=os.open(receipt,os.O_WRONLY|os.O_TRUNC|getattr(os,'O_NOFOLLOW',0))
with os.fdopen(fd,'w',encoding='utf-8') as f:
    f.write(json.dumps(r,sort_keys=True,indent=2)+'\n'); f.flush(); os.fsync(f.fileno())
PY
python3 "$ROOT/finalize-build-accounting.py" "$BUILD" "$OUT"
python3 "$ROOT/verify-build-output.py" --phase final --output "$OUT"
echo 'V11_NATIVE_BUILD=PASS_COMPLETE_GENERIC_RUNTIME_BUILD'
