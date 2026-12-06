#!/usr/bin/env python3
# bayo3-ps5-recomp — Offline Kraken decoder worker for bayonetta3_shaders.py using libooz_kraken.so.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stdio framing worker: reads <QQ (in_len, out_size) + data, writes <q (out_size) + decompressed."""

from __future__ import annotations

import ctypes
import os
import struct
import sys
from pathlib import Path

LIB_ENV = os.environ.get("BAYO3_KRAKEN_LIB", "")
DEFAULT_LIB = Path(__file__).resolve().parent.parent / "build" / "kraken" / "libooz_kraken.so"


def load_lib() -> ctypes.CDLL:
    lib_path = Path(LIB_ENV) if LIB_ENV else DEFAULT_LIB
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
        src_buf = ctypes.create_string_buffer(data, in_len)
        dst_buf = ctypes.create_string_buffer(out_size + 64)
        res = lib.OodleLZ_Decompress(
            src_buf, in_len, dst_buf, out_size,
            0, 0, 0, None, 0, None, None, None, 0, 0,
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
