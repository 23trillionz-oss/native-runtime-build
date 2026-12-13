#!/usr/bin/env python3
"""Write final sampled allocation evidence and a complete output manifest."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys

MAX_SCRATCH = 905969664
MAX_OUTPUT = 134217728
RESERVE = 33554432
TOTAL = 1073741824
MAX_GAP = 500000000


def tree(root: Path, *, reject_symlinks: bool) -> tuple[int, int, int]:
    dev = root.stat().st_dev
    root_stat = os.stat(root, follow_symlinks=False)
    logical, allocated = root_stat.st_size, root_stat.st_blocks * 512
    for base, dirs, files in os.walk(root, followlinks=False):
        here = Path(base)
        for name in dirs + files:
            path = here / name
            item = os.stat(path, follow_symlinks=False)
            if item.st_dev != dev or not (stat.S_ISDIR(item.st_mode) or stat.S_ISREG(item.st_mode) or stat.S_ISLNK(item.st_mode)):
                raise RuntimeError(f"unexpected device or non-regular storage entry: {path}")
            if reject_symlinks and stat.S_ISLNK(item.st_mode):
                raise RuntimeError(f"symlink forbidden in output tree: {path}")
            logical += item.st_size
            allocated += item.st_blocks * 512
    return logical, allocated, dev


def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write_manifest(root: Path) -> None:
    rows = []
    for base, dirs, files in os.walk(root, followlinks=False):
        here = Path(base)
        for name in dirs:
            if (here / name).is_symlink():
                raise RuntimeError("symlink forbidden in output tree")
        for name in files:
            path = here / name
            if path.is_symlink() or not path.is_file():
                raise RuntimeError(f"non-regular output file: {path}")
            if path == root / "SHA256SUMS":
                continue
            rows.append(f"{hash_file(path)}  {path.relative_to(root).as_posix()}\n")
    (root / "SHA256SUMS").write_text("".join(sorted(rows, key=lambda row: row.split("  ", 1)[1])), encoding="ascii")


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: finalize-build-accounting.py scratch-root output-root")
    scratch, output = (Path(x).resolve(strict=True) for x in sys.argv[1:])
    if scratch == output or scratch.stat().st_dev != output.stat().st_dev:
        raise SystemExit("scratch and output must be separate directories on one measured filesystem")
    receipt_path = output / "receipts/resource-accounting.json"
    if receipt_path.exists() or receipt_path.is_symlink():
        raise SystemExit("refusing to replace resource-accounting receipt")
    peaks = []
    for path in sorted((output / "receipts").glob("peak-*.json")):
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"unsafe resource receipt: {path}")
        value = json.loads(path.read_text())
        if value.get("result") != "PASS_WITHIN_SAMPLED_BOUNDS" or value.get("exit_code") != 0:
            raise RuntimeError(f"failed resource guard receipt: {path.name}")
        gap = int(value.get("maximum_sample_gap_ns", MAX_GAP + 1))
        if gap > MAX_GAP:
            raise RuntimeError(f"resource sample gap exceeds 500 ms: {path.name} {gap}")
        peaks.append({"file": path.name, "samples": value.get("samples"), "maximum_sample_gap_ns": gap})
    if not peaks:
        raise RuntimeError("no stage resource receipts exist")
    initial = {
        "schema": "v11-final-build-resource-accounting-v1",
        "result": "PENDING",
        "measurement_scope": "RUNNER_TEMP build scratch and output trees only; excludes runner image, checkout, apt-installed system packages and other container-root allocations",
        "enforcement": "userspace samples plus final allocated-block accounting; NOT kernel quota and NOT a hard limit on unmeasured host/container allocations",
        "scratch_logical_bytes": "0" * 20,
        "scratch_allocated_bytes": "0" * 20,
        "output_logical_bytes": "0" * 20,
        "output_allocated_bytes": "0" * 20,
        "free_bytes_after": "0" * 20,
        "max_scratch_allocated_bytes": MAX_SCRATCH,
        "max_output_allocated_bytes": MAX_OUTPUT,
        "reserve_bytes": RESERVE,
        "combined_cap_bytes": TOTAL,
        "maximum_monitored_gap_ns": max(x["maximum_sample_gap_ns"] for x in peaks),
        "resource_receipts": peaks,
        "kernel_enforcement": "NOT_PROVIDED",
    }
    fd = os.open(receipt_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    os.close(fd)
    for attempt in range(5):
        sl, sa, _ = tree(scratch, reject_symlinks=False)
        ol, oa, _ = tree(output, reject_symlinks=True)
        free = shutil.disk_usage(scratch).free
        if sa > MAX_SCRATCH or oa > MAX_OUTPUT or sa + oa + RESERVE > TOTAL or free < RESERVE:
            raise RuntimeError(f"allocation ceiling/reserve exceeded: scratch={sa} output={oa} free={free}")
        if initial["maximum_monitored_gap_ns"] > MAX_GAP:
            raise RuntimeError("maximum monitored sampling gap exceeded 500 ms")
        initial.update({
            "scratch_logical_bytes": f"{sl:020d}",
            "scratch_allocated_bytes": f"{sa:020d}",
            "output_logical_bytes": f"{ol:020d}",
            "output_allocated_bytes": f"{oa:020d}",
            "free_bytes_after": f"{free:020d}",
            "result": "PASS_FINAL_ACCOUNTING",
        })
        receipt_path.write_text(json.dumps(initial, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        write_manifest(output)
        sl2, sa2, _ = tree(scratch, reject_symlinks=False)
        ol2, oa2, _ = tree(output, reject_symlinks=True)
        free2 = shutil.disk_usage(scratch).free
        if (sl, sa, ol, oa, free) == (sl2, sa2, ol2, oa2, free2):
            print(json.dumps({"result": initial["result"], "scratch_allocated_bytes": sa2, "output_allocated_bytes": oa2, "free_bytes_after": free2, "maximum_monitored_gap_ns": initial["maximum_monitored_gap_ns"]}, sort_keys=True))
            return 0
    raise RuntimeError("final allocation receipt did not reach a stable checksum/accounting fixed point")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"V11_FINAL_ACCOUNTING=FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
