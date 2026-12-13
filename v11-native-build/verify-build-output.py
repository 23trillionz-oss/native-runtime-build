#!/usr/bin/env python3
"""Fail closed unless a complete, hashed native runtime artifact was built."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tarfile

ARCHIVE_NAME = "v11-linux-native-runtime.tar.gz"
MAX_ARCHIVE = 134217728
MAX_UNPACKED = 536870912
MAX_RUNTIME_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_SCRATCH = 905969664
MAX_OUTPUT = 134217728
RESERVE = 33554432
TOTAL_CAP = 1073741824
MAX_GAP_NS = 500000000


def fail(message: str) -> None:
    raise RuntimeError(message)


def sha256_file(path: Path) -> str:
    st = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode):
        fail(f"expected regular file: {path}")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
            fail(f"file identity changed at open: {path}")
        h = hashlib.sha256()
        while block := os.read(fd, 1024 * 1024):
            h.update(block)
        after = os.fstat(fd)
        current = os.stat(path, follow_symlinks=False)
        key = lambda x: (x.st_dev, x.st_ino, x.st_mode, x.st_size, x.st_mtime_ns, x.st_ctime_ns)
        if key(opened) != key(after) or key(after) != key(current):
            fail(f"file changed during hash: {path}")
        return h.hexdigest()
    finally:
        os.close(fd)


def tree_files(root: Path) -> set[str]:
    found: set[str] = set()
    if not root.is_dir() or root.is_symlink():
        fail(f"output root missing or unsafe: {root}")
    for base, dirs, files in os.walk(root, topdown=True, followlinks=False):
        current = Path(base)
        for name in list(dirs):
            p = current / name
            if p.is_symlink():
                fail(f"symlink directory in output: {p}")
            if not p.is_dir():
                fail(f"unexpected directory entry: {p}")
        for name in files:
            p = current / name
            st = os.stat(p, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode):
                fail(f"non-regular output file: {p}")
            found.add(p.relative_to(root).as_posix())
    return found


def verify_manifest(root: Path) -> dict[str, str]:
    manifest = root / "SHA256SUMS"
    if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 65536:
        fail("output SHA256SUMS missing, unsafe, or oversized")
    rows: dict[str, str] = {}
    for line in manifest.read_text(encoding="ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            fail("malformed output checksum row")
        digest, rel = match.groups()
        p = PurePosixPath(rel)
        if p.is_absolute() or ".." in p.parts or rel in rows:
            fail(f"unsafe or duplicate output checksum path: {rel}")
        rows[rel] = digest
    actual = tree_files(root) - {"SHA256SUMS"}
    if set(rows) != actual:
        fail(f"output manifest inventory mismatch; missing={sorted(actual-set(rows))}; extra={sorted(set(rows)-actual)}")
    for rel, expected in rows.items():
        if sha256_file(root / rel) != expected:
            fail(f"output checksum mismatch: {rel}")
    return rows


def read_tar_manifest(tf: tarfile.TarFile, members: dict[str, tarfile.TarInfo]) -> None:
    regular = {name for name, m in members.items() if m.isfile()}
    manifest_name = "runtime/SHA256SUMS"
    if manifest_name not in regular:
        fail("runtime archive lacks runtime/SHA256SUMS")
    stream = tf.extractfile(members[manifest_name])
    if stream is None:
        fail("cannot read runtime inner manifest")
    raw = stream.read(MAX_RUNTIME_MANIFEST_BYTES + 1)
    if len(raw) > MAX_RUNTIME_MANIFEST_BYTES:
        fail("runtime inner manifest exceeds 4 MiB")
    rows: dict[str, str] = {}
    for line in raw.decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            fail("malformed runtime inner manifest row")
        digest, raw_name = match.groups()
        name = raw_name.removeprefix("./")
        p = PurePosixPath(name)
        if p.is_absolute() or ".." in p.parts or name in rows:
            fail(f"unsafe or duplicate runtime inner path: {name}")
        rows[name] = digest
    expected = {name.removeprefix("runtime/") for name in regular if name != manifest_name}
    if set(rows) != expected:
        fail(f"runtime inner manifest inventory mismatch; missing={sorted(expected-set(rows))}; extra={sorted(set(rows)-expected)}")
    for rel, digest in rows.items():
        member = members["runtime/" + rel]
        body = tf.extractfile(member)
        if body is None:
            fail(f"cannot read runtime payload: {rel}")
        h = hashlib.sha256()
        for block in iter(lambda: body.read(1024 * 1024), b""):
            h.update(block)
        if h.hexdigest() != digest:
            fail(f"runtime inner hash mismatch: {rel}")


def inspect_runtime_archive(path: Path) -> tuple[dict[str, tarfile.TarInfo], int]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0 or path.stat().st_size > MAX_ARCHIVE:
        fail("runtime archive missing, empty, or over the 128 MiB artifact bound")
    members: dict[str, tarfile.TarInfo] = {}
    total = 0
    try:
        tf = tarfile.open(path, "r:gz")
    except (OSError, tarfile.TarError) as exc:
        fail(f"runtime archive unreadable: {exc}")
    with tf:
        for m in tf.getmembers():
            name = m.name.rstrip("/")
            p = PurePosixPath(name)
            if not name or p.is_absolute() or ".." in p.parts or p.parts[0] != "runtime":
                fail(f"unsafe archive member path: {m.name}")
            if name in members:
                fail(f"duplicate archive member: {name}")
            if not (m.isdir() or m.isfile() or m.issym()):
                fail(f"unsupported archive member type: {name}")
            if m.isfile():
                total += m.size
                if total > MAX_UNPACKED:
                    fail("runtime archive expanded size exceeds 512 MiB bound")
            if m.issym():
                if not m.linkname or PurePosixPath(m.linkname).is_absolute():
                    fail(f"unsafe absolute/empty symlink target: {name}")
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), m.linkname))
                if resolved != "runtime" and not resolved.startswith("runtime/"):
                    fail(f"archive symlink escapes runtime root: {name} -> {m.linkname}")
            members[name] = m
        required = {
            "runtime",
            "runtime/bin/v11-python",
            "runtime/root/usr/local/bin/python3.14",
            "runtime/sqlite-smoke.py",
            "runtime/verify-inputs.py",
            "runtime/requirements-stage12-test.lock",
            "runtime/sources.lock.json",
            "runtime/wheelhouse/SHA256SUMS",
            "runtime/SHA256SUMS",
        }
        missing = required - set(members)
        if missing:
            fail(f"runtime archive lacks required paths: {sorted(missing)}")
        wrapper = members["runtime/bin/v11-python"]
        if not wrapper.isfile() or wrapper.mode & 0o111 == 0:
            fail("runtime wrapper missing or not executable in archive")
        python = members["runtime/root/usr/local/bin/python3.14"]
        if not python.isfile() or python.mode & 0o111 == 0:
            fail("CPython binary missing or not executable in archive")
        if not any(re.fullmatch(r"runtime/root/usr/local/lib/python3\.14/lib-dynload/_sqlite3[^/]*\.so", n) for n in members):
            fail("built _sqlite3 native extension absent from runtime archive")
        wheels = [n for n, m in members.items() if m.isfile() and n.startswith("runtime/wheelhouse/") and n.endswith(".whl")]
        if len(wheels) != 14:
            fail(f"expected exactly 14 locked wheels in runtime, found {len(wheels)}")
        read_tar_manifest(tf, members)
        return members, total


def safe_extract(tf_path: Path, members: dict[str, tarfile.TarInfo], dest: Path) -> Path:
    if dest.exists() or dest.is_symlink():
        fail(f"refusing existing runtime verification destination: {dest}")
    dest.mkdir(parents=True, mode=0o700)
    dirs = [name for name, m in members.items() if m.isdir()]
    for name in sorted(dirs, key=lambda x: (len(PurePosixPath(x).parts), x)):
        path = dest.joinpath(*PurePosixPath(name).parts)
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.is_symlink() or not path.is_dir():
            fail(f"unsafe extraction directory: {name}")
    links: list[tuple[str, str]] = []
    with tarfile.open(tf_path, "r:gz") as tf:
        by_name = {m.name.rstrip("/"): m for m in tf.getmembers()}
        for name, m in members.items():
            path = dest.joinpath(*PurePosixPath(name).parts)
            if m.isdir():
                continue
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if m.issym():
                links.append((name, m.linkname))
                continue
            if not m.isfile():
                fail(f"unsupported member during extraction: {name}")
            source = tf.extractfile(by_name[name])
            if source is None:
                fail(f"cannot stream archived file: {name}")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(source, out, length=1024 * 1024)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(path, m.mode & 0o755)
        for name, target in links:
            path = dest.joinpath(*PurePosixPath(name).parts)
            os.symlink(target, path)
    return dest / "runtime"


def write_new(path: Path, data: bytes) -> None:
    if path.exists() or path.is_symlink():
        fail(f"refusing to overwrite build receipt: {path.name}")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def run_phase(output: Path, extract: Path, deps: Path) -> None:
    rows = verify_manifest(output)
    archive = output / ARCHIVE_NAME
    members, unpacked = inspect_runtime_archive(archive)
    runtime = safe_extract(archive, members, extract)
    wrapper = runtime / "bin/v11-python"
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env.get("TMPDIR"):
        env["TMP"] = env["TEMP"] = env["TMPDIR"]
    version_code = (
        "import sqlite3,sys; "
        "assert sys.version_info[:3]==(3,14,7),sys.version; "
        "assert sqlite3.sqlite_version=='3.53.4',sqlite3.sqlite_version; "
        "print({'python':sys.version.split()[0],'sqlite':sqlite3.sqlite_version})"
    )
    version = subprocess.check_output([str(wrapper), "-c", version_code], env=env, text=True).strip()
    smoke_out = subprocess.check_output([str(wrapper), str(runtime / "sqlite-smoke.py")], env=env, text=True).strip()
    wheel_validation = subprocess.check_output([str(wrapper), str(runtime / "verify-inputs.py"), "--wheels-only"], env=env, text=True).strip()
    import_env = env.copy()
    import_env["PYTHONPATH"] = str(deps)
    imports = subprocess.check_output([
        str(wrapper), "-c",
        "import google.protobuf,httpx,pytest,websockets; "
        "print({'protobuf':google.protobuf.__version__,'httpx':httpx.__version__,'pytest':pytest.__version__,'websockets':websockets.__version__})",
    ], env=import_env, text=True).strip()
    results = {
        "schema": "v11-packaged-runtime-smoke-v1",
        "result": "PASS_PACKAGED_RUNTIME",
        "python_sqlite": json.loads(version.replace("'", '"')) if version.startswith("{") else version,
        "sqlite_behavior": json.loads(smoke_out),
        "wheel_validation": json.loads(wheel_validation),
        "unpacked_runtime_regular_bytes": unpacked,
    }
    write_new(output / "receipts/packaged-runtime-smoke.json", (json.dumps(results, sort_keys=True, indent=2) + "\n").encode())
    write_new(output / "receipts/packaged-dependency-imports.txt", ("PASS_PACKAGED_LOCKED_IMPORTS\n" + imports + "\n").encode())


def final_phase(output: Path) -> None:
    rows = verify_manifest(output)
    required = {
        ARCHIVE_NAME,
        "build-receipt.json",
        "receipts/sqlite-smoke.json",
        "receipts/packaged-runtime-smoke.json",
        "receipts/packaged-dependency-imports.txt",
        "receipts/native-dependencies.json",
        "receipts/resource-accounting.json",
    }
    if required - set(rows):
        fail(f"missing mandatory build outputs: {sorted(required-set(rows))}")
    archive = output / ARCHIVE_NAME
    inspect_runtime_archive(archive)
    sqlite_receipt = json.loads((output / "receipts/sqlite-smoke.json").read_text())
    packaged = json.loads((output / "receipts/packaged-runtime-smoke.json").read_text())
    if sqlite_receipt.get("python_sqlite_version") != "3.53.4" or any(sqlite_receipt.get(k) != "PASS" for k in ("wal", "foreign_keys", "checkpoint", "reopen", "integrity")):
        fail("source-runtime SQLite behavioral receipt incomplete or failed")
    if packaged.get("result") != "PASS_PACKAGED_RUNTIME" or packaged.get("sqlite_behavior", {}).get("integrity") != "PASS":
        fail("packaged-runtime smoke receipt missing/failed")
    if packaged.get("wheel_validation", {}).get("linux_locked_wheels") != 14:
        fail("packaged runtime did not revalidate all locked wheels")
    if "PASS_PACKAGED_LOCKED_IMPORTS" not in (output / "receipts/packaged-dependency-imports.txt").read_text():
        fail("packaged dependency imports were not recorded")
    native = json.loads((output / "receipts/native-dependencies.json").read_text())
    if native.get("schema") != "v11-native-dependency-manifest-v1" or not native.get("dependencies") or native.get("count", 0) != len(native["dependencies"]):
        fail("native dependency manifest missing or empty")
    receipt = json.loads((output / "build-receipt.json").read_text())
    if receipt.get("runtime_archive_sha256") != sha256_file(archive) or receipt.get("sqlite_smoke") != "PASS" or receipt.get("packaged_runtime_smoke") != "PASS":
        fail("build receipt does not bind the completed runtime artifact and behavioral tests")
    if receipt.get("packaged_runtime_smoke_sha256") != sha256_file(output / "receipts/packaged-runtime-smoke.json"):
        fail("build receipt does not bind the packaged-runtime smoke receipt")
    if receipt.get("packaged_dependency_imports_sha256") != sha256_file(output / "receipts/packaged-dependency-imports.txt"):
        fail("build receipt does not bind the packaged dependency-import receipt")
    accounting = json.loads((output / "receipts/resource-accounting.json").read_text())
    if accounting.get("result") != "PASS_FINAL_ACCOUNTING" or accounting.get("kernel_enforcement") != "NOT_PROVIDED":
        fail("final resource-accounting receipt missing or falsely states enforcement")
    s = int(accounting["scratch_allocated_bytes"])
    o = int(accounting["output_allocated_bytes"])
    free = int(accounting["free_bytes_after"])
    if s > MAX_SCRATCH or o > MAX_OUTPUT or s + o + RESERVE > TOTAL_CAP or free < RESERVE:
        fail("final physical accounting exceeds package cap or residual reserve")
    peak_files = [p for p in (output / "receipts").glob("peak-*.json") if p.is_file() and not p.is_symlink()]
    if not peak_files:
        fail("resource sampling receipts are absent")
    for path in peak_files:
        peak = json.loads(path.read_text())
        if peak.get("result") != "PASS_WITHIN_SAMPLED_BOUNDS" or peak.get("exit_code") != 0 or peak.get("maximum_sample_gap_ns", MAX_GAP_NS + 1) > MAX_GAP_NS:
            fail(f"resource monitoring failed or exceeded 500 ms sampling gap: {path.name}")
    print(json.dumps({"result": "PASS_COMPLETE_GENERIC_RUNTIME_BUILD", "archive_sha256": receipt["runtime_archive_sha256"], "resource_receipts": len(peak_files), "artifact_bytes": archive.stat().st_size}, sort_keys=True))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=("run", "final"), required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--extract", type=Path)
    ap.add_argument("--dependency-target", type=Path)
    args = ap.parse_args()
    output = args.output.resolve(strict=True)
    if args.phase == "run":
        if args.extract is None or args.dependency_target is None:
            ap.error("--extract and --dependency-target are required for run phase")
        run_phase(output, args.extract, args.dependency_target.resolve(strict=True))
    else:
        final_phase(output)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"V11_BUILD_OUTPUT_VERIFY=FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
