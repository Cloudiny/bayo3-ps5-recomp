#!/usr/bin/env python3
# bayo3-ps5-recomp — Offline Bayonetta 3 Maxwell -> SPIR-V & shader-cache.pack pipeline.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Extract, translate, validate, and pack Bayonetta 3 shaders offline before PS5 deployment."""

from __future__ import annotations

import argparse
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_ROOT = PROJECT_ROOT / "third_party" / "upstream"
UPSTREAM_SHADER_TOOL = UPSTREAM_ROOT / "tools" / "bayonetta3_shaders.py"
PACK_SCRIPT = PROJECT_ROOT / "scripts" / "pack_shader_cache.py"

SPIRV_MAGIC = 0x07230203
OP_FUNCTION = 54
OP_FUNCTION_END = 56


def validate_spirv_bytes(data: bytes) -> tuple[bool, str]:
    """Validate SPIR-V header, 4-byte word boundaries, and balanced OpFunction..OpFunctionEnd (Golden Rule §13.A.5)."""
    if len(data) < 20 or (len(data) % 4) != 0:
        return False, f"invalid length {len(data)} (must be >=20 and 4-byte aligned)"
    magic = struct.unpack_from("<I", data, 0)[0]
    if magic != SPIRV_MAGIC:
        return False, f"bad SPIR-V magic 0x{magic:08x}"
    words = len(data) // 4
    idx = 5
    in_fn = False
    fn_count = 0
    while idx < words:
        hdr = struct.unpack_from("<I", data, idx * 4)[0]
        wc = hdr >> 16
        op = hdr & 0xFFFF
        if wc == 0 or idx + wc > words:
            return False, f"truncated instruction at word {idx} (wc={wc}, total={words})"
        if op == OP_FUNCTION:
            if in_fn:
                return False, f"nested OpFunction at word {idx}"
            in_fn = True
            fn_count += 1
        elif op == OP_FUNCTION_END:
            if not in_fn:
                return False, f"unmatched OpFunctionEnd at word {idx}"
            in_fn = False
        idx += wc
    if in_fn:
        return False, "unterminated OpFunction (missing OpFunctionEnd)"
    if fn_count == 0:
        return False, "no OpFunction found in SPIR-V module"
    return True, f"ok ({words} words, {fn_count} functions)"


def clean_subprocess_env(extra_pythonpath: Path) -> dict[str, str]:
    """Pop PYTHONSAFEPATH (AppImage trap, Golden Rule §1.3) and prepend explicit PYTHONPATH."""
    env = dict(os.environ)
    env.pop("PYTHONSAFEPATH", None)
    prev = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{extra_pythonpath}{os.pathsep}{prev}" if prev else str(extra_pythonpath)
    return env


def validate_spirv_dir(spv_dir: Path) -> tuple[int, list[str]]:
    checked = 0
    failures: list[str] = []
    for spv in sorted(spv_dir.rglob("*.spv")):
        ok, msg = validate_spirv_bytes(spv.read_bytes())
        checked += 1
        if not ok:
            failures.append(f"{spv.name}: {msg}")
    return checked, failures


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Prepare and pack offline Bayonetta 3 SPIR-V shaders for PS5.")
    ap.add_argument("--romfs", type=Path, help="Path to decrypted Bayonetta 3 v1.2.0 romfs/ directory")
    ap.add_argument("--spv-dir", type=Path, help="Existing translated SPIR-V directory to validate & pack")
    ap.add_argument("--out-pack", type=Path, required=True, help="Output path for indexed shader-cache.pack")
    ap.add_argument("--kraken-worker", type=Path, help="Optional Kraken/Ryujinx worker for fresh Maxwell->SPIR-V translation")
    ap.add_argument("--dry-run", action="store_true", help="Verify tool paths and print planned steps without executing")
    args = ap.parse_args(argv)

    if not UPSTREAM_SHADER_TOOL.is_file():
        print(f"ERROR: Missing vendored shader tool: {UPSTREAM_SHADER_TOOL}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"[bayo3-shaders] dry-run ok: upstream_tool={UPSTREAM_SHADER_TOOL}")
        print(f"[bayo3-shaders] out_pack={args.out_pack}")
        return 0

    spv_dir = args.spv_dir
    if spv_dir is None:
        if args.romfs is None:
            print("ERROR: Provide either --spv-dir or --romfs", file=sys.stderr)
            return 2
        if not (args.romfs / "root_000.pkz").is_file():
            print(f"ERROR: Missing root_000.pkz inside {args.romfs}", file=sys.stderr)
            return 2
        with tempfile.TemporaryDirectory(dir=args.out_pack.parent) as td:
            cmd = [
                sys.executable,
                str(UPSTREAM_SHADER_TOOL),
                "--romfs",
                str(args.romfs),
                "--out",
                td,
            ]
            if args.kraken_worker:
                cmd += ["--worker", str(args.kraken_worker)]
            rc = subprocess.call(cmd, env=clean_subprocess_env(UPSTREAM_ROOT / "tools"))
            if rc != 0:
                return rc
            checked, failures = validate_spirv_dir(Path(td))
            if failures:
                for fail in failures[:20]:
                    print(f"SPIR-V INVALID: {fail}", file=sys.stderr)
                return 1
            print(f"[bayo3-shaders] Validated {checked} SPIR-V modules; packing -> {args.out_pack}")
            return subprocess.call(
                [sys.executable, str(PACK_SCRIPT), "--in-dir", td, "--out", str(args.out_pack)],
                env=clean_subprocess_env(PROJECT_ROOT / "scripts"),
            )

    checked, failures = validate_spirv_dir(spv_dir)
    if failures:
        for fail in failures[:20]:
            print(f"SPIR-V INVALID: {fail}", file=sys.stderr)
        return 1
    print(f"[bayo3-shaders] Validated {checked} SPIR-V modules in {spv_dir}")
    args.out_pack.parent.mkdir(parents=True, exist_ok=True)
    return subprocess.call(
        [sys.executable, str(PACK_SCRIPT), "--in-dir", str(spv_dir), "--out", str(args.out_pack)],
        env=clean_subprocess_env(PROJECT_ROOT / "scripts"),
    )


if __name__ == "__main__":
    raise SystemExit(main())
