#!/usr/bin/env python3
"""Sample bounded build workspaces and terminate an over-budget command."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import time


def root_identity(st: os.stat_result) -> tuple[int, int]:
    if not stat.S_ISDIR(st.st_mode):
        raise RuntimeError("measurement root is not a real directory")
    return st.st_dev, st.st_ino


def tree_usage(root: Path, expected: os.stat_result, *, live: bool) -> tuple[int, int, int]:
    """Measure observed entries, not an atomic snapshot of a changing tree.

    A child name may vanish after enumeration during a live compiler step.
    Count that race explicitly; do not suppress missing roots, permission/I/O
    errors, identity changes, filesystem crossings or any post-exit failure.
    Directory descriptors prevent following a replacement symlink on descent.
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    identity = root_identity(expected)
    missing = 0

    def vanished() -> None:
        nonlocal missing
        if not live:
            raise RuntimeError("entry disappeared during strict final measurement")
        missing += 1

    def walk(fd: int, depth: int, directory: Path) -> tuple[int, int]:
        if depth > 128:
            raise RuntimeError("measurement directory depth exceeds 128")
        logical = allocated = 0
        with os.scandir(fd) as entries:
            for item in entries:
                try:
                    st = item.stat(follow_symlinks=False)
                except FileNotFoundError:
                    vanished()
                    continue
                if st.st_dev != identity[0]:
                    raise RuntimeError(f"unexpected filesystem crossing below {root}")
                if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                    raise RuntimeError(f"unexpected non-regular storage entry: {directory / item.name} mode={stat.filemode(st.st_mode)}")
                logical += st.st_size
                allocated += st.st_blocks * 512
                if stat.S_ISDIR(st.st_mode):
                    try:
                        child = os.open(item.name, flags, dir_fd=fd)
                    except FileNotFoundError:
                        vanished()
                        continue
                    try:
                        if root_identity(os.fstat(child)) != (st.st_dev, st.st_ino):
                            raise RuntimeError(f"directory identity changed below {root}")
                        sl, sa = walk(child, depth + 1, directory / item.name)
                        logical += sl
                        allocated += sa
                    finally:
                        os.close(child)
        return logical, allocated

    fd = os.open(root, flags)
    try:
        st = os.fstat(fd)
        if root_identity(st) != identity:
            raise RuntimeError(f"measurement root identity changed: {root}")
        logical, allocated = walk(fd, 0, root)
        if root_identity(os.stat(root, follow_symlinks=False)) != identity:
            raise RuntimeError(f"measurement root identity changed: {root}")
        return logical + st.st_size, allocated + st.st_blocks * 512, missing
    finally:
        os.close(fd)


def terminate_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scratch", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--stage", required=True)
    ap.add_argument("--max-scratch", type=int, default=905969664)
    ap.add_argument("--max-output", type=int, default=134217728)
    ap.add_argument("--reserve", type=int, default=33554432)
    ap.add_argument("--interval-ms", type=int, default=100)
    ap.add_argument("--max-gap-ms", type=int, default=500)
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not cmd or a.interval_ms < 20 or a.interval_ms > 1000 or a.max_gap_ms < 20 or a.max_gap_ms > 500:
        ap.error("command after --, interval-ms 20..1000 and max-gap-ms 20..500 required")
    scratch = a.scratch.resolve(strict=True)
    output = a.output.resolve(strict=True)
    scratch_stat = os.stat(scratch, follow_symlinks=False)
    output_stat = os.stat(output, follow_symlinks=False)
    if not os.path.isdir(scratch) or not os.path.isdir(output) or scratch == output or scratch in output.parents or output in scratch.parents:
        raise SystemExit("BLOCKED: distinct pre-existing scratch/output directories required")
    if scratch_stat.st_dev != output_stat.st_dev:
        raise SystemExit("BLOCKED: scratch and output must share the measured filesystem")
    if not (output / "receipts").is_dir():
        raise SystemExit("BLOCKED: output/receipts directory must exist")
    if not a.stage.isascii() or not all(c.isalnum() or c in "-_" for c in a.stage):
        raise SystemExit("BLOCKED: unsafe stage label")
    receipt_path = output / "receipts" / f"peak-{a.stage}.json"
    if receipt_path.exists() or receipt_path.is_symlink():
        raise SystemExit("BLOCKED: refusing to replace an existing peak receipt")

    proc = subprocess.Popen(cmd, start_new_session=True)
    samples = 0
    peak_s_l = peak_s_a = peak_o_l = peak_o_a = 0
    max_gap_ns = 0
    live_s_missing = live_o_missing = 0
    previous = time.monotonic_ns()
    breach: str | None = None
    while proc.poll() is None:
        now = time.monotonic_ns()
        max_gap_ns = max(max_gap_ns, now - previous)
        previous = now
        if max_gap_ns > a.max_gap_ms * 1_000_000:
            breach = f"monitor sampling gap {max_gap_ns} ns > {a.max_gap_ms} ms"
        try:
            s_l, s_a, s_missing = tree_usage(scratch, scratch_stat, live=True)
            live_s_missing += s_missing
            o_l, o_a, o_missing = tree_usage(output, output_stat, live=True)
            live_o_missing += o_missing
            free = shutil.disk_usage(scratch).free
            if root_identity(os.stat(scratch, follow_symlinks=False)) != root_identity(scratch_stat):
                raise RuntimeError("scratch identity changed during monitored step")
            if root_identity(os.stat(output, follow_symlinks=False)) != root_identity(output_stat):
                raise RuntimeError("output identity changed during monitored step")
            samples += 1
            peak_s_l, peak_s_a = max(peak_s_l, s_l), max(peak_s_a, s_a)
            peak_o_l, peak_o_a = max(peak_o_l, o_l), max(peak_o_a, o_a)
            if s_a > a.max_scratch:
                breach = f"scratch allocated bytes {s_a} > {a.max_scratch}"
            elif o_a > a.max_output:
                breach = f"output allocated bytes {o_a} > {a.max_output}"
            elif s_a + o_a + a.reserve > 1073741824:
                breach = "combined scratch/output/reserve exceeds 1 GiB"
            elif free < a.reserve:
                breach = f"filesystem free bytes {free} < reserve {a.reserve}"
        except (OSError, RuntimeError) as exc:
            breach = f"measurement failure: {type(exc).__name__}: {exc}"
        if breach:
            terminate_group(proc)
            break
        time.sleep(a.interval_ms / 1000)

    rc = proc.wait()
    # Capture post-exit allocation as well as periodic samples; a command may
    # finish between two polls after creating its final files.
    try:
        s_l, s_a, _ = tree_usage(scratch, scratch_stat, live=False)
        o_l, o_a, _ = tree_usage(output, output_stat, live=False)
        if root_identity(os.stat(scratch, follow_symlinks=False)) != root_identity(scratch_stat) or root_identity(os.stat(output, follow_symlinks=False)) != root_identity(output_stat):
            raise RuntimeError("measurement root identity changed during final scan")
        free = shutil.disk_usage(scratch).free
        samples += 1
        now = time.monotonic_ns()
        max_gap_ns = max(max_gap_ns, now - previous)
        if max_gap_ns > a.max_gap_ms * 1_000_000:
            breach = breach or f"final monitor sampling gap {max_gap_ns} ns > {a.max_gap_ms} ms"
        peak_s_l, peak_s_a = max(peak_s_l, s_l), max(peak_s_a, s_a)
        peak_o_l, peak_o_a = max(peak_o_l, o_l), max(peak_o_a, o_a)
        if s_a > a.max_scratch:
            breach = breach or f"final scratch allocated bytes {s_a} > {a.max_scratch}"
        elif o_a > a.max_output:
            breach = breach or f"final output allocated bytes {o_a} > {a.max_output}"
        elif s_a + o_a + a.reserve > 1073741824:
            breach = breach or "final combined scratch/output/reserve exceeds 1 GiB"
        elif free < a.reserve:
            breach = breach or f"final filesystem free bytes {free} < reserve {a.reserve}"
    except (OSError, RuntimeError) as exc:
        breach = breach or f"final measurement failure: {type(exc).__name__}: {exc}"
    receipt = {
        "schema": "v11-build-resource-guard-v1",
        "stage": a.stage,
        "command": cmd,
        "result": "PASS_WITHIN_SAMPLED_BOUNDS" if breach is None and rc == 0 else "FAIL_CLOSED",
        "exit_code": rc,
        "breach": breach,
        "sample_interval_ms": a.interval_ms,
        "max_sample_gap_ms": a.max_gap_ms,
        "samples": samples,
        "live_scratch_disappeared_entries": live_s_missing,
        "live_output_disappeared_entries": live_o_missing,
        "measurement_policy": "non-atomic live scans with counted vanished children; strict post-exit scan; root and opened-directory identity checks",
        "maximum_sample_gap_ns": max_gap_ns,
        "peak_scratch_logical_bytes": peak_s_l,
        "peak_scratch_allocated_bytes": peak_s_a,
        "peak_output_logical_bytes": peak_o_l,
        "peak_output_allocated_bytes": peak_o_a,
        "max_scratch_allocated_bytes": a.max_scratch,
        "max_output_allocated_bytes": a.max_output,
        "free_space_reserve_bytes": a.reserve,
        "enforcement": "userspace sample-and-terminate; NOT kernel quota or proof against sub-interval transient peaks",
    }
    receipt_path.write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    # Keep guarded child stdout machine-readable (e.g. sqlite-smoke.json).
    # Workflow logs still capture stderr and the complete receipt file.
    print(json.dumps(receipt, sort_keys=True), file=sys.stderr)
    return rc if breach is None else 70


if __name__ == "__main__":
    raise SystemExit(main())
