#!/usr/bin/env python3
# bayo3-ps5-recomp — End-to-End Bayonetta 3 (v1.2.0) -> PS5 FSELF / .ffpkg Builder.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lift Bayonetta 3 NSOs to C++20, cross-compile with ps5-kit clang++, sign FSELF, and optionally pack .ffpkg."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_ROOT = PROJECT_ROOT / "third_party" / "upstream"
DEFAULT_PS5_SDK = PROJECT_ROOT / "third_party" / "ps5-sdk"

# Non-mutating PS5 runtime.h override staged into <work_root>/ps5_stage_inc/nx/runtime.h
# Injects PS5 FW 13.59 <=16 GiB W3 VA map without modifying third_party/upstream/ in place (Golden Rule §1.1).
PS5_RUNTIME_VA_PATCH_MARKER = "#if defined(__APPLE__)"
PS5_RUNTIME_VA_PATCH_BLOCK = """#if defined(__PROSPERO__)
#include "bayo3_ps5_va.h"
constexpr uint64_t kHeapBase = BAYO3_PS5_HEAP_BASE;
constexpr uint64_t kAliasBase = BAYO3_PS5_ALIAS_BASE;
constexpr uint64_t kAliasSize = BAYO3_PS5_ALIAS_SIZE;
constexpr uint64_t kStackBase = BAYO3_PS5_STACK_BASE;
constexpr uint64_t kKernelBase = BAYO3_PS5_KERNEL_BASE;
constexpr uint64_t kThunkBase = BAYO3_PS5_THUNK_BASE;
#elif defined(__APPLE__)"""


def resolve_ps5_sdk(cli_sdk: Path | None = None) -> Path:
    candidates = [
        cli_sdk,
        Path(os.environ["BAYO3_PS5_SDK_SRC"]) if os.environ.get("BAYO3_PS5_SDK_SRC") else None,
        DEFAULT_PS5_SDK,
        Path.home() / "ps5-kit",
    ]
    for cand in candidates:
        if cand and (cand / "tools" / "bin" / "clang").exists() and (cand / "kit" / "kit.json").is_file():
            return cand.resolve()
    raise FileNotFoundError(
        "PS5 Homebrew SDK (ps5-kit) not found. Configure third_party/ps5-sdk or BAYO3_PS5_SDK_SRC."
    )


def stage_ps5_headers(work_root: Path) -> Path:
    """Create isolated Vulkan + PS5-patched runtime.h headers under *work_root* without mutating upstream."""
    inc_root = work_root / "ps5_stage_inc"
    nx_dir = inc_root / "nx"
    nx_dir.mkdir(parents=True, exist_ok=True)

    # Symlink /usr/include/vulkan and /usr/include/vk_video (never expose host /usr/include to x86_64-sie-ps5!)
    for name in ("vulkan", "vk_video"):
        sys_dir = Path("/usr/include") / name
        if sys_dir.is_dir():
            dst_dir = inc_root / name
            if dst_dir.is_symlink():
                dst_dir.unlink()
            if not dst_dir.exists():
                dst_dir.symlink_to(sys_dir)

    upstream_rt = UPSTREAM_ROOT / "runtime" / "include" / "nx" / "runtime.h"
    src_text = upstream_rt.read_text(encoding="utf-8")
    if PS5_RUNTIME_VA_PATCH_MARKER not in src_text:
        raise RuntimeError(f"Expected VA layout marker not found in {upstream_rt}")
    patched = src_text.replace(PS5_RUNTIME_VA_PATCH_MARKER, PS5_RUNTIME_VA_PATCH_BLOCK, 1)
    (nx_dir / "runtime.h").write_text(patched, encoding="utf-8")
    return inc_root


def build_cxx_flags(sdk_root: Path, stage_inc: Path, *, opt: str = "-Os") -> list[str]:
    return [
        str(sdk_root / "tools" / "bin" / "clang"),
        "-x", "c++",
        "-std=c++20",
        "-target", "x86_64-sie-ps5",
        "-fvisibility-nodllstorageclass=default",
        "-isysroot", str(sdk_root / "kit" / "sdk"),
        "-I", str(sdk_root / "kit" / "sdk" / "target" / "include" / "c++" / "v1"),
        "-I", str(sdk_root / "kit" / "sdk" / "target" / "include"),
        "-I", str(stage_inc),
        "-I", str(PROJECT_ROOT / "ps5"),
        "-I", str(PROJECT_ROOT / "ps5" / "include"),
        "-I", str(UPSTREAM_ROOT / "runtime" / "include"),
        "-I", str(UPSTREAM_ROOT / "runtime" / "src"),
        "-D__PROSPERO__",
        "-DNX_BAYONETTA3=1",
        "-DNX_BASE=0x0000002400000000ULL",
        "-DPORT_SLUG=\"bayo3\"",
        "-DPORT_DATA_SLUG=\"bayo3-ps5\"",
        "-DPORT_TITLE_ID=\"PPSA99204\"",
        "-DNDEBUG",
        "-fno-exceptions",
        "-fno-asynchronous-unwind-tables",
        "-fno-unwind-tables",
        opt,
    ]


def clean_env_for_upstream() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONSAFEPATH", None)
    prev = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{UPSTREAM_ROOT}{os.pathsep}{prev}" if prev else str(UPSTREAM_ROOT)
    return env


def verify_ps5_cpp_bridge(sdk_root: Path, work_root: Path) -> list[Path]:
    """Cross-compile all 4 PS5 C++20 bridge units to prove toolchain & header readiness."""
    stage_inc = stage_ps5_headers(work_root)
    obj_dir = work_root / "ps5_bridge_obj"
    obj_dir.mkdir(parents=True, exist_ok=True)
    sources = [
        PROJECT_ROOT / "ps5" / "platform_ps5.cpp",
        PROJECT_ROOT / "ps5" / "vk_wsi_ps5.cpp",
        PROJECT_ROOT / "ps5" / "memguard_ps5.cpp",
        PROJECT_ROOT / "ps5" / "movie_ps5.cpp",
    ]
    built: list[Path] = []
    base_cmd = build_cxx_flags(sdk_root, stage_inc, opt="-O2")
    for src in sources:
        obj = obj_dir / f"{src.stem}.o"
        cmd = base_cmd + ["-c", str(src), "-o", str(obj)]
        subprocess.run(cmd, check=True)
        built.append(obj)
    return built


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build Bayonetta 3 PS5 (PPSA99204) FSELF from decrypted v1.2.0 dump.")
    ap.add_argument("--game-dir", type=Path, help="Path to decrypted Bayonetta 3 v1.2.0 dump (exefs/ + romfs/)")
    ap.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "out" / "PPSA99204", help="Output PS5 title directory")
    ap.add_argument("--sdk-src", type=Path, help="Path to ps5-kit SDK root")
    ap.add_argument("--check-toolchain", action="store_true", help="Verify PS5 C++20 cross-compilation of ps5/*.cpp bridge only")
    ap.add_argument("--smoke", action="store_true", help="Build Phase 0 Smoke FSELF (PPSA99204)")
    args = ap.parse_args(argv)

    if args.smoke:
        return subprocess.call([sys.executable, str(PROJECT_ROOT / "scripts" / "build_smoke_ps5.py")])

    sdk = resolve_ps5_sdk(args.sdk_src)
    out_dir = args.out_dir.expanduser().resolve()
    work_root = out_dir / ".work"
    work_root.mkdir(parents=True, exist_ok=True)

    objs = verify_ps5_cpp_bridge(sdk, work_root)
    print(f"[bayo3-ps5] Verified PS5 C++20 bridge ({len(objs)} objects compiled for x86_64-sie-ps5)")
    if args.check_toolchain:
        shutil.rmtree(work_root, ignore_errors=True)
        return 0

    if not args.game_dir:
        print("ERROR: --game-dir is required for full Bayonetta 3 codegen & build (or pass --smoke / --check-toolchain).", file=sys.stderr)
        return 2

    # Step 1: Preflight audit of decrypted v1.2.0 dump
    audit_rc = subprocess.call(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "bayo3_preflight_audit.py"), str(args.game_dir)]
    )
    if audit_rc != 0:
        return audit_rc

    # Step 2: Run upstream AArch64 -> C++20 lifter into isolated <work_root>/gen (zero $HOME clutter)
    prep_script = UPSTREAM_ROOT / "tools" / "prepare_bayonetta3.py"
    gen_root = work_root / "bayo3_gen"
    prep_cmd = [
        sys.executable,
        str(prep_script),
        "--dump", str(args.game_dir.expanduser().resolve()),
        "--out", str(gen_root),
    ]
    print(f"[bayo3-ps5] Running AArch64->C++20 static lifter: {' '.join(prep_cmd)}")
    rc = subprocess.call(prep_cmd, env=clean_env_for_upstream())
    if rc != 0:
        return rc

    print(f"[bayo3-ps5] Codegen complete in {gen_root}; PS5 bridge objects ready in {work_root / 'ps5_bridge_obj'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
