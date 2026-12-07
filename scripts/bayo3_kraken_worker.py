#!/usr/bin/env python3
# bayo3-ps5-recomp — Offline Kraken decoder worker for bayonetta3_shaders.py using libooz_kraken.so.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stdio framing worker: reads <QQ (in_len, out_size) + data, writes <q (out_size) + decompressed."""

from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SYSTEM_PREBUILT_LIB = Path("/opt/bayo3-deps/libooz_kraken.so")
DEFAULT_BUILD_LIB = REPO_ROOT / "build" / "kraken" / "libooz_kraken.so"
NXS_KRAKEN_SCRIPT = REPO_ROOT / "tools" / "nxshader" / "nxs_kraken.py"
LOCAL_KRAKEN_CPP = REPO_ROOT / "tools" / "nxshader" / "kraken" / "kraken.cpp"


def _cache_kraken_dir() -> Path:
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg_cache) if xdg_cache else Path.home() / ".cache"
    return base / "bayo3-ps5-recomp"


def _is_writable_target(target_dir: Path) -> bool:
    try:
        if "/.mount_" in str(target_dir):
            return False
        target_dir.mkdir(parents=True, exist_ok=True)
        probe = target_dir / f".write_test_{os.getpid()}"
        probe.write_bytes(b"ok")
        probe.unlink()
        return True
    except OSError:
        return False


def resolve_kraken_lib(*, auto_build: bool = True) -> Path:
    """Locate prebuilt libooz_kraken.so or compile it into a writable location."""
    env_lib = os.environ.get("BAYO3_KRAKEN_LIB", "").strip()
    candidates: list[Path] = []
    if env_lib:
        candidates.append(Path(env_lib))
    candidates.extend(
        [
            SYSTEM_PREBUILT_LIB,
            _cache_kraken_dir() / "libooz_kraken.so",
            DEFAULT_BUILD_LIB,
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return cand

    if not auto_build:
        raise FileNotFoundError(
            "libooz_kraken.so not found in BAYO3_KRAKEN_LIB, /opt/bayo3-deps, cache, or build/kraken"
        )
    if not NXS_KRAKEN_SCRIPT.is_file():
        raise FileNotFoundError(f"Missing kraken builder script: {NXS_KRAKEN_SCRIPT}")

    build_dir = _cache_kraken_dir()
    if _is_writable_target(DEFAULT_BUILD_LIB.parent):
        build_dir = DEFAULT_BUILD_LIB.parent
    else:
        build_dir.mkdir(parents=True, exist_ok=True)

    cmd = [sys.executable, str(NXS_KRAKEN_SCRIPT), "--out", str(build_dir)]
    if LOCAL_KRAKEN_CPP.is_file():
        cmd += ["--source", str(LOCAL_KRAKEN_CPP)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    lib_out = build_dir / "libooz_kraken.so"
    if proc.returncode != 0 or not lib_out.is_file():
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        raise RuntimeError(f"Failed building libooz_kraken.so into {build_dir}: {detail}")
    return lib_out


def load_lib() -> ctypes.CDLL:
    lib_path = resolve_kraken_lib(auto_build=True)
    lib = ctypes.CDLL(str(lib_path))
    # int OodleLZ_Decompress(const uint8_t *src, size_t src_len, uint8_t *dst, size_t dst_len, ...)
    lib.OodleLZ_Decompress.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_int,
    ]
    lib.OodleLZ_Decompress.restype = ctypes.c_ssize_t
    return lib


def main() -> int:
    lib = load_lib()
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        hdr = stdin.read(16)
        if not hdr:
            return 0
        if len(hdr) != 16:
            return 1
        in_len, out_size = struct.unpack("<QQ", hdr)
        data = stdin.read(in_len)
        if len(data) != in_len:
            return 1
        # Keep +64 bytes trailing SIMD slack on both src and dst buffers.
        src_buf = ctypes.create_string_buffer(data, in_len + 64)
        dst_buf = ctypes.create_string_buffer(out_size + 64)
        res = lib.OodleLZ_Decompress(
            src_buf,
            in_len,
            dst_buf,
            out_size,
            0,
            0,
            0,
            None,
            0,
            None,
            None,
            None,
            0,
            0,
        )
        if res != out_size:
            stdout.write(struct.pack("<q", -1))
            stdout.flush()
            continue
        stdout.write(struct.pack("<q", out_size))
        stdout.write(dst_buf.raw[:out_size])
        stdout.flush()


if __name__ == "__main__":
    raise SystemExit(main())
