#!/usr/bin/env python3
"""Fail closed unless the public repository contains only the generic handoff."""
import hashlib
import os
import stat
from pathlib import Path

BUILD_DIR = Path(__file__).resolve().parent
REPOSITORY = BUILD_DIR.parent
EXPECTED = {
    "SHA256SUMS",
    ".github/workflows/build-native-runtime.yml",
    "v11-native-build/README.md",
    "v11-native-build/build-runtime.sh",
    "v11-native-build/install-test-deps.sh",
    "v11-native-build/native-dependency-audit.py",
    "v11-native-build/prepare-toolchain.sh",
    "v11-native-build/requirements-stage12-test.lock",
    "v11-native-build/resource-guard-run.py",
    "v11-native-build/sources.lock.json",
    "v11-native-build/sqlite-smoke.py",
    "v11-native-build/toolchain.lock",
    "v11-native-build/verify-inputs.py",
    "v11-native-build/verify-public-repository.py",
    "v11-native-build/verify-public-repository.sh",
    "v11-native-build/verify-build-output.py",
    "v11-native-build/finalize-build-accounting.py",
    "v11-native-build/wheelhouse/SHA256SUMS",
    "v11-native-build/wheelhouse/anyio-4.15.1-py3-none-any.whl",
    "v11-native-build/wheelhouse/certifi-2026.10.23-py3-none-any.whl",
    "v11-native-build/wheelhouse/h11-0.16.0-py3-none-any.whl",
    "v11-native-build/wheelhouse/httpcore-1.0.9-py3-none-any.whl",
    "v11-native-build/wheelhouse/httpx-0.28.1-py3-none-any.whl",
    "v11-native-build/wheelhouse/idna-3.20-py3-none-any.whl",
    "v11-native-build/wheelhouse/iniconfig-2.3.1-py3-none-any.whl",
    "v11-native-build/wheelhouse/packaging-26.4-py3-none-any.whl",
    "v11-native-build/wheelhouse/pluggy-1.7.0-py3-none-any.whl",
    "v11-native-build/wheelhouse/protobuf-5.29.6-cp38-abi3-manylinux2014_x86_64.whl",
    "v11-native-build/wheelhouse/pygments-2.21.0-py3-none-any.whl",
    "v11-native-build/wheelhouse/pytest-9.1.1-py3-none-any.whl",
    "v11-native-build/wheelhouse/typing_extensions-4.16.0-py3-none-any.whl",
    "v11-native-build/wheelhouse/websockets-15.0.1-py3-none-any.whl",
}


EXPECTED_DIRS = {
    ".github",
    ".github/workflows",
    "v11-native-build",
    "v11-native-build/wheelhouse",
}
actual_files: set[str] = set()
actual_dirs: set[str] = set()
git_metadata = REPOSITORY / ".git"
if git_metadata.exists() or git_metadata.is_symlink():
    metadata = os.stat(git_metadata, follow_symlinks=False)
    if not stat.S_ISDIR(metadata.st_mode):
        raise SystemExit("BLOCKED: .git metadata is not a real directory")
for base, dirs, files in os.walk(REPOSITORY, topdown=True, followlinks=False):
    current = Path(base)
    if current == REPOSITORY and ".git" in dirs:
        dirs.remove(".git")
    if current == REPOSITORY and ".git" in files:
        files.remove(".git")
    for name in list(dirs):
        path = current / name
        rel = path.relative_to(REPOSITORY).as_posix()
        if path.is_symlink():
            actual_files.add(rel)
            dirs.remove(name)
        else:
            actual_dirs.add(rel)
    for name in files:
        actual_files.add((current / name).relative_to(REPOSITORY).as_posix())
if actual_files != EXPECTED or actual_dirs != EXPECTED_DIRS:
    print("unexpected files:", sorted(actual_files - EXPECTED))
    print("missing files:", sorted(EXPECTED - actual_files))
    print("unexpected directories:", sorted(actual_dirs - EXPECTED_DIRS))
    print("missing directories:", sorted(EXPECTED_DIRS - actual_dirs))
    raise SystemExit("BLOCKED: filesystem does not match exact public build package")
build_script = REPOSITORY / "v11-native-build/build-runtime.sh"
try:
    before = os.stat(build_script, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode) or not 4096 <= before.st_size <= 1_048_576:
        raise SystemExit("BLOCKED: native build implementation must be a bounded regular file of at least 4096 bytes")
    fd = os.open(build_script, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        opened = os.fstat(fd)
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino) or opened.st_size != before.st_size:
            raise SystemExit("BLOCKED: build implementation identity changed during open")
        chunks = []
        remaining = 1_048_577
        while remaining:
            block = os.read(fd, min(65536, remaining))
            if not block:
                break
            chunks.append(block)
            remaining -= len(block)
        build_bytes = b"".join(chunks)
        after = os.fstat(fd)
        current = os.stat(build_script, follow_symlinks=False)
        identity = lambda item: (item.st_dev, item.st_ino, item.st_mode, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if identity(opened) != identity(after) or identity(after) != identity(current):
            raise SystemExit("BLOCKED: build implementation changed while read")
        if len(build_bytes) != opened.st_size:
            raise SystemExit("BLOCKED: build implementation read was incomplete or exceeded its bound")
    finally:
        os.close(fd)
except OSError as exc:
    raise SystemExit(f"BLOCKED: cannot safely read native build implementation: {type(exc).__name__}: {exc}") from exc
for marker in (b"sqlite-configure", b"python-configure", b"native-dependency-audit.py",
               b"verify-build-output.py", b"v11-linux-native-runtime.tar.gz",
               b"V11_NATIVE_BUILD=PASS_COMPLETE_GENERIC_RUNTIME_BUILD"):
    if marker not in build_bytes:
        raise SystemExit(f"BLOCKED: native build implementation lacks required operation marker: {marker.decode()}")
def inspect_regular_nofollow(path: Path, *, capture: bool = False) -> tuple[str, bytes | None]:
    """Hash a regular file without following a final-component symlink.

    Bind the pathname to the opened descriptor and verify it stayed the same
    object and metadata while it was read. This is a pre-install integrity
    gate, not a defense against a privileged concurrent writer changing the
    parent directory tree.
    """
    before = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode):
        raise SystemExit(f"BLOCKED: expected regular non-symlink file: {path}")
    if capture and before.st_size > 65536:
        raise SystemExit(f"BLOCKED: manifest exceeds 64 KiB bound: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise SystemExit(f"BLOCKED: file identity changed during open: {path}")
        digest = hashlib.sha256()
        chunks: list[bytes] | None = [] if capture else None
        while True:
            block = os.read(fd, 1 << 20)
            if not block:
                break
            digest.update(block)
            if chunks is not None:
                chunks.append(block)
        after_fd = os.fstat(fd)
        after_path = os.stat(path, follow_symlinks=False)
        identity = lambda item: (item.st_dev, item.st_ino, item.st_mode, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if identity(opened) != identity(after_fd) or identity(after_fd) != identity(after_path):
            raise SystemExit(f"BLOCKED: file changed during verification: {path}")
        return digest.hexdigest(), (b"".join(chunks) if chunks is not None else None)
    finally:
        os.close(fd)


manifest = REPOSITORY / "SHA256SUMS"
expected_rows = []
for rel in sorted(EXPECTED - {"SHA256SUMS"}):
    path = REPOSITORY / rel
    try:
        digest, _ = inspect_regular_nofollow(path)
    except FileNotFoundError as exc:
        raise SystemExit(f"BLOCKED: expected public input missing: {rel}") from exc
    expected_rows.append(f"{digest}  {rel}\n")
try:
    _, manifest_bytes = inspect_regular_nofollow(manifest, capture=True)
    assert manifest_bytes is not None
    manifest_contents = manifest_bytes.decode("ascii")
except (FileNotFoundError, UnicodeDecodeError) as exc:
    raise SystemExit("BLOCKED: public-repository manifest missing or malformed") from exc
if manifest_contents != "".join(expected_rows):
    raise SystemExit("BLOCKED: public-repository SHA256SUMS mismatch")
print(f"PUBLIC_REPOSITORY_ALLOWLIST=PASS files={len(actual_files)} directories={len(actual_dirs)}")
