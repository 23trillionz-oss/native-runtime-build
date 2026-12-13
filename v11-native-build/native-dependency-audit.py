#!/usr/bin/env python3
"""Bind every resolved runtime ELF dependency to file, package and digest."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def run(args: list[str], env: dict[str, str] | None = None) -> str:
    p = subprocess.run(args, check=True, capture_output=True, text=True, env=env)
    return p.stdout + p.stderr


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def owner(path: Path, runtime: Path) -> dict[str, str]:
    if path.is_relative_to(runtime):
        return {"package": "v11-private-runtime", "version": "build-output"}
    result = subprocess.run(["dpkg-query", "-S", str(path)], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"no Debian package owner for native dependency: {path}")
    candidate = result.stdout.splitlines()[0].split(": ", 1)[0]
    detail = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Version}\t${Architecture}", candidate], text=True
    ).strip().split("\t")
    return {"package": candidate, "version": detail[0], "architecture": detail[1] if len(detail) > 1 else "UNKNOWN"}


def soname(path: Path) -> str:
    text = run(["readelf", "-d", str(path)])
    m = re.search(r"\(SONAME\).*\[(.*?)\]", text)
    return m.group(1) if m else path.name


def main() -> int:
    root = Path(sys.argv[1]).resolve(strict=True)
    output = Path(sys.argv[2])
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = str(root / "lib") + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    elf_files = []
    for p in root.rglob("*"):
        if not p.is_file() or not (p.name == "python3.14" or ".so" in p.name):
            continue
        if subprocess.run(["readelf", "-h", str(p)], capture_output=True).returncode == 0:
            elf_files.append(p)
    rows: list[dict[str, object]] = []
    for requester in sorted(elf_files):
        text = run(["ldd", str(requester)], env=env)
        for line in text.splitlines():
            if "not found" in line:
                raise RuntimeError(f"unresolved dependency for {requester}: {line}")
            if "linux-vdso" in line:
                continue
            m = re.match(r"\s*(\S+)\s+=>\s+(\S+)\s+\(0x[0-9a-fA-F]+\)", line)
            if m:
                requested_name, resolved = m.groups()
            else:
                direct = re.match(r"\s*(/\S+)\s+\(0x[0-9a-fA-F]+\)", line)
                if not direct:
                    continue
                requested_name, resolved = Path(direct.group(1)).name, direct.group(1)
            path = Path(resolved).resolve(strict=True)
            if not path.is_file():
                raise RuntimeError(f"resolved library is not a regular file: {path}")
            rows.append({
                "requester": requester.relative_to(root).as_posix(),
                "requested_name": requested_name,
                "soname": soname(path),
                "resolved_path": str(path),
                **owner(path, root),
                "sha256": sha256(path),
            })
    rows.sort(key=lambda x: (str(x["requester"]), str(x["requested_name"]), str(x["resolved_path"])))
    if not rows:
        raise RuntimeError("no dynamic ELF dependencies resolved; unexpected empty native manifest")
    output.write_text(json.dumps({"schema": "v11-native-dependency-manifest-v1", "target": "Ubuntu 24.04 x86_64", "count": len(rows), "dependencies": rows}, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"native_dependency_manifest": "PASS", "elf_files": len(elf_files), "dependency_entries": len(rows)}))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"NATIVE_DEPENDENCY_AUDIT=FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
