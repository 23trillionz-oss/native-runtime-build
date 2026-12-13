#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import re
import sys
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCES = ROOT / "sources"
WHEELS = ROOT / "wheelhouse"
EXPECTED = {
    "Python-3.14.7.tar.xz": ("sha256", "3b48dac8fb59f62eaa67ac83c1eb12bda1b7a08406dd286e252c11a66be27f81", 24053924),
    "Python-3.14.7.tar.xz.sigstore": ("sha256", "6f41efc358b146b5548dbfc0414e9247441f8524fb6ef59f1c4ca946ffc70701", 7101),
    "sqlite-autoconf-3530400.tar.gz": ("sha3_256", "454e45f61c6bd75b7420e7190732dea03ce6639c63ada47bbc592f67fc340338", 3283177),
}
EXPECTED_WHEELS = {
    "anyio-4.15.1-py3-none-any.whl": "6152fdbbf9a77fdec97731721bebf7c4c44f7c29b424b0065826173efc7ed101",
    "certifi-2026.10.23-py3-none-any.whl": "e9b54de76e530bb6cf0ccd036787103acb58fd42ba930ea8bf948ddbaa2f61d1",
    "h11-0.16.0-py3-none-any.whl": "63cf8bbe7522de3bf65932fda1d9c2772064ffb3dae62d55932da54b31cb6c86",
    "httpcore-1.0.9-py3-none-any.whl": "2d400746a40668fc9dec9810239072b40b4484b640a8c38fd654a024c7a1bf55",
    "httpx-0.28.1-py3-none-any.whl": "d909fcccc110f8c7faf814ca82a9a4d816bc5a6dbfea25d6591d6985b8ba59ad",
    "idna-3.20-py3-none-any.whl": "ab7ae7122974553370f0bdb919e1a960b2cd1bc1ef0276416d896db81c14582c",
    "iniconfig-2.3.1-py3-none-any.whl": "9121e2c1fdb355232495be3194c8dfe87ccc2d5dee45947b78e68f499790d7a7",
    "packaging-26.4-py3-none-any.whl": "81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2",
    "pluggy-1.7.0-py3-none-any.whl": "7dd7b0d8832ba3cb632c306926ded123429211b83641b35dc5c41ad2d34f9bec",
    "protobuf-5.29.6-cp38-abi3-manylinux2014_x86_64.whl": "e3387f44798ac1106af0233c04fb8abf543772ff241169946f698b3a9a3d3ab9",
    "pygments-2.21.0-py3-none-any.whl": "2363c69b61c4a97c838da3b130dcd6468f4848992b21a82f2a63ec34377137d9",
    "pytest-9.1.1-py3-none-any.whl": "37a86b45efb9a47a61a36449063e8e18d0cab3161329fc099eb21783169c4f0c",
    "typing_extensions-4.16.0-py3-none-any.whl": "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8",
    "websockets-15.0.1-py3-none-any.whl": "f7a866fbc1e97b5c617ee4116daaa09b722101d4a3c170c787450ba409f9736f",
}


def digest(path: Path, algorithm: str) -> str:
    h = hashlib.new(algorithm)
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheels-only", action="store_true")
    args = parser.parse_args()
    if not args.wheels_only:
        for name, (algorithm, expected, size) in EXPECTED.items():
            p = SOURCES / name
            if not p.is_file() or p.is_symlink() or p.stat().st_size != size:
                raise SystemExit(f"input size/type mismatch: {name}")
            actual = digest(p, algorithm)
            if actual != expected:
                raise SystemExit(f"input digest mismatch: {name}: {actual}")
    actual_wheels = {p.name for p in WHEELS.glob("*.whl") if p.is_file() and not p.is_symlink()}
    if actual_wheels != set(EXPECTED_WHEELS):
        raise SystemExit("wheelhouse inventory differs from the exact Linux lock")
    for name, expected in EXPECTED_WHEELS.items():
        actual = digest(WHEELS / name, "sha256")
        if actual != expected:
            raise SystemExit(f"wheel digest mismatch: {name}: {actual}")
    lock = (ROOT / "requirements-stage12-test.lock").read_text(encoding="utf-8")
    for name, expected in EXPECTED_WHEELS.items():
        package = name.split("-")[0].lower()
        normalized_package = package.replace("_", "-")
        version = name.split("-")[1]
        normalized_lock = lock.lower().replace("_", "-")
        if f"{normalized_package}=={version}" not in normalized_lock:
            raise SystemExit(f"wheel lacks exact lock binding: {name}")
        if f"--hash=sha256:{expected}" not in lock.replace("\\\n", " "):
            raise SystemExit(f"wheel hash absent from exact lock: {name}")
    if any("macosx" in p.name or "universal2" in p.name for p in WHEELS.glob("*.whl")):
        raise SystemExit("non-Linux protobuf wheel present")
    manifest = WHEELS / "SHA256SUMS"
    expected_manifest = "".join(f"{EXPECTED_WHEELS[name]}  {name}\n" for name in sorted(EXPECTED_WHEELS))
    if not manifest.is_file() or manifest.is_symlink() or manifest.read_text(encoding="ascii") != expected_manifest:
        raise SystemExit("wheelhouse SHA256SUMS does not exactly bind the expected Linux wheel inventory")
    print(json.dumps({"source_inputs": 0 if args.wheels_only else len(EXPECTED), "linux_locked_wheels": len(EXPECTED_WHEELS),
                      "protobuf_wheel": "cp38-abi3-manylinux2014_x86_64", "result": "PASS_INPUT_HASHES"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
