#!/usr/bin/env python3
# bayo3-ps5-recomp — Offline Bayonetta 3 shader extraction, Ryujinx translation & validation.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare validated Bayonetta 3 SPIR-V shaders (results.tsv + *.spv) from game dump or SPV dir."""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_ROOT = PROJECT_ROOT / "third_party" / "upstream"
SHADER_TRANSLATOR = UPSTREAM_ROOT / "tools" / "bayonetta3_shaders.py"
PACK_SCRIPT = PROJECT_ROOT / "scripts" / "pack_shader_cache.py"
DEFAULT_HARNESS = PROJECT_ROOT / "tools" / "bayo3_shader_harness" / "ShaderHarness"
DEFAULT_WORKER = PROJECT_ROOT / "scripts" / "bayo3_kraken_worker.py"

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bayo3_kraken_worker import resolve_kraken_lib  # noqa: E402
from bayo3_preflight_audit import locate_exefs_romfs  # noqa: E402


def clean_subprocess_env(
    tool_dir: Path, *, extra: dict[str, str] | None = None
) -> dict[str, str]:
    """Return subprocess environment with PYTHONSAFEPATH cleared and tool_dir on PYTHONPATH."""
    env = os.environ.copy()
    env.pop("PYTHONSAFEPATH", None)
    existing = env.get("PYTHONPATH", "")
    parts = [str(tool_dir)]
    for part in existing.split(os.pathsep):
        if part and part != str(tool_dir):
            parts.append(part)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    if extra:
        env.update(extra)
    return env


def validate_spirv_bytes(data: bytes) -> tuple[bool, str]:
    """Validate SPIR-V magic header, alignment, and instruction word-count framing."""
    if not data or len(data) < 20:
        return False, f"truncated SPIR-V ({len(data)} bytes < 20)"
    if len(data) % 4 != 0:
        return False, f"unaligned SPIR-V length ({len(data)} bytes)"
    word_count = len(data) // 4
    words = struct.unpack(f"<{word_count}I", data)
    if words[0] != 0x07230203:
        return False, f"invalid SPIR-V magic 0x{words[0]:08x}"
    idx = 5
    in_func = False
    while idx < word_count:
        word = words[idx]
        wc = word >> 16
        op = word & 0xFFFF
        if wc == 0:
            return False, f"zero-length SPIR-V opcode at word {idx}"
        if idx + wc > word_count:
            return False, f"truncated SPIR-V instruction at word {idx} (needs {wc} words)"
        if op == 54:  # OpFunction
            in_func = True
        elif op == 56:  # OpFunctionEnd
            in_func = False
        idx += wc
    if in_func:
        return False, "unterminated SPIR-V OpFunction block (missing OpFunctionEnd)"
    return True, ""


def validate_spirv_dir(
    spv_dir: Path, spirv_val: str | None = None
) -> tuple[int, list[str]]:
    """Validate all .spv files in spv_dir for header magic and spirv-val conformance."""
    if not spv_dir.is_dir():
        return 0, [f"missing directory: {spv_dir}"]

    spv_files = sorted(spv_dir.rglob("*.spv"))
    if not spv_files:
        return 0, [f"no .spv files found in {spv_dir}"]

    val_bin = spirv_val or shutil.which("spirv-val")
    failures: list[str] = []
    checked = 0
    for spv in spv_files:
        checked += 1
        try:
            data = spv.read_bytes()
        except OSError as exc:
            failures.append(f"{spv.name}: read error: {exc}")
            continue
        ok, reason = validate_spirv_bytes(data)
        if not ok:
            failures.append(f"{spv.name}: {reason}")
            continue
        if val_bin:
            proc = subprocess.run(
                [val_bin, "--target-env", "vulkan1.2", str(spv)],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
                failures.append(f"{spv.name}: {detail}")

    return checked, failures


def _prepare_case_insensitive_game_view(game_dir: Path, link_dir: Path) -> Path:
    """Create a temporary symlink view with exact ExeFS/RomFS names for upstream tools."""
    exefs_dir, romfs_dir = locate_exefs_romfs(game_dir)
    if exefs_dir is None or romfs_dir is None:
        raise FileNotFoundError(
            f"Could not locate ExeFS/main and RomFS/.pkz under {game_dir}"
        )
    link_dir.mkdir(parents=True, exist_ok=True)
    for link_name, target in (("ExeFS", exefs_dir), ("RomFS", romfs_dir)):
        dst = link_dir / link_name
        if dst.is_symlink() or dst.exists():
            dst.unlink()
        dst.symlink_to(target.resolve())
    return link_dir


def _resolve_harness(explicit: Path | None) -> Path:
    cand = (explicit or DEFAULT_HARNESS).resolve()
    if cand.suffix.lower() == ".dll" and (cand.parent / "ShaderHarness").is_file():
        cand = (cand.parent / "ShaderHarness").resolve()
    if not cand.is_file():
        raise FileNotFoundError(
            f"Missing shader harness at {cand}. "
            "Build it with: python3 scripts/build_shader_harness.py"
        )
    return cand


def _run_translator_actions(
    *,
    game_dir: Path,
    work_dir: Path,
    run_work: Path,
    harness: Path,
    kraken_worker: Path,
    dotnet_bin: str,
    spirv_val: str | None,
    jobs: int | None,
) -> int:
    tmp_dir = run_work / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    (run_work / "dotnet-home").mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    kraken_lib = resolve_kraken_lib(auto_build=True)
    extra_env = {
        "B3_WIN_ROOT": str(run_work),
        "BAYO3_KRAKEN_LIB": str(kraken_lib),
        "TMPDIR": str(tmp_dir),
        "DOTNET_CLI_HOME": str(run_work / "dotnet-home"),
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
        "DOTNET_NOLOGO": "1",
    }
    if dotnet_bin and Path(dotnet_bin).is_file():
        extra_env["DOTNET_ROOT"] = str(Path(dotnet_bin).resolve().parent)
        extra_env["DOTNET"] = str(Path(dotnet_bin).resolve())
    env = clean_subprocess_env(UPSTREAM_ROOT / "tools", extra=extra_env)

    # Override module-level TMP in bayonetta3_shaders.py before running main() so
    # read-only AppImage / install roots never fail writing to repo/private/tmp.
    shim_code = (
        "import sys\n"
        "from pathlib import Path\n"
        "import bayonetta3_shaders\n"
        "bayonetta3_shaders.TMP = Path(sys.argv[1])\n"
        "sys.argv = ['bayonetta3_shaders.py'] + sys.argv[2:]\n"
        "raise SystemExit(bayonetta3_shaders.main())\n"
    )

    common_flags = [
        "--work",
        str(work_dir),
        "--game",
        str(game_dir),
        "--decoder",
        str(kraken_worker),
        "--harness",
        str(harness),
        "--dotnet",
        dotnet_bin,
    ]
    if spirv_val:
        common_flags += ["--spirv-val", spirv_val]
    if jobs:
        common_flags += ["--parallel", str(jobs)]

    for action in ("extract", "build", "translate"):
        cmd = [sys.executable, "-c", shim_code, str(tmp_dir), action, *common_flags]
        rc = subprocess.call(cmd, env=env)
        if rc != 0:
            return rc
    return 0


def _publish_spirv_dir(src_spirv: Path, out_dir: Path) -> None:
    """Atomically publish loose results.tsv + *.spv into *out_dir* for /app0/spirv/."""
    out_dir = out_dir.resolve()
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_dir.parent / f".{out_dir.name}.staging.{os.getpid()}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    tsv = src_spirv / "results.tsv"
    if tsv.is_file():
        shutil.copy2(tsv, tmp_dir / "results.tsv")
    for spv in sorted(src_spirv.glob("*.spv")):
        shutil.copy2(spv, tmp_dir / spv.name)

    if out_dir.exists():
        shutil.rmtree(out_dir)
    os.replace(tmp_dir, out_dir)


def _pack_atomic(spv_dir: Path, out_pack: Path) -> int:
    out_pack.parent.mkdir(parents=True, exist_ok=True)
    tmp_pack = out_pack.with_name(f".{out_pack.name}.tmp.{os.getpid()}")
    if tmp_pack.exists():
        tmp_pack.unlink()
    rc = subprocess.call(
        [
            sys.executable,
            str(PACK_SCRIPT),
            "--in-dir",
            str(spv_dir),
            "--out",
            str(tmp_pack),
        ],
        env=clean_subprocess_env(PROJECT_ROOT / "scripts"),
    )
    if rc != 0:
        if tmp_pack.exists():
            tmp_pack.unlink()
        return rc
    if not tmp_pack.is_file() or tmp_pack.stat().st_size == 0:
        if tmp_pack.exists():
            tmp_pack.unlink()
        raise RuntimeError(f"pack_shader_cache produced empty file for {out_pack}")
    os.replace(tmp_pack, out_pack)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-dir", type=Path, help="Decrypted Bayonetta 3 dump directory")
    parser.add_argument("--spv-dir", type=Path, help="Pre-extracted SPIR-V directory")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output loose SPIR-V directory (results.tsv + *.spv for /app0/spirv/)",
    )
    parser.add_argument(
        "--out-pack",
        type=Path,
        default=None,
        help="Optional compressed SPIR-V pack path",
    )
    parser.add_argument(
        "--harness",
        type=Path,
        default=DEFAULT_HARNESS,
        help="Path to executable ShaderHarness wrapper",
    )
    parser.add_argument(
        "--kraken-worker",
        type=Path,
        default=DEFAULT_WORKER,
        help="Kraken Oodle worker script",
    )
    parser.add_argument(
        "--dotnet",
        default=shutil.which("dotnet") or "dotnet",
        help="dotnet executable",
    )
    parser.add_argument(
        "--spirv-val",
        default=shutil.which("spirv-val"),
        help="spirv-val executable",
    )
    parser.add_argument("--jobs", "-j", type=int, default=None, help="Worker parallelism")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Rebuild shaders even if outputs already exist",
    )
    args = parser.parse_args()

    if not args.out_dir and not args.out_pack:
        parser.error("Provide --out-dir and/or --out-pack")

    if not args.force:
        reuse_dir_ok = bool(
            args.out_dir
            and (args.out_dir / "results.tsv").is_file()
            and any(args.out_dir.glob("*.spv"))
        )
        reuse_pack_ok = bool(
            args.out_pack and args.out_pack.is_file() and args.out_pack.stat().st_size > 0
        )
        if (args.out_dir is None or reuse_dir_ok) and (args.out_pack is None or reuse_pack_ok):
            print("[bayo3-shaders] Reusing existing validated shader outputs")
            return 0

    if not args.spv_dir and not args.game_dir:
        parser.error("Provide --spv-dir or --game-dir")

    if args.spv_dir is not None:
        spv_dir = args.spv_dir.resolve()
        checked, failures = validate_spirv_dir(spv_dir, spirv_val=args.spirv_val)
        if failures:
            for fail in failures[:20]:
                print(f"SPIR-V INVALID: {fail}", file=sys.stderr)
            return 1
        print(f"[bayo3-shaders] Validated {checked} SPIR-V modules in {spv_dir}")
        if args.out_dir and args.out_dir.resolve() != spv_dir:
            _publish_spirv_dir(spv_dir, args.out_dir)
        if args.out_pack:
            return _pack_atomic(spv_dir, args.out_pack)
        return 0

    assert args.game_dir is not None
    harness = _resolve_harness(args.harness)
    dotnet_bin = shutil.which(args.dotnet) or args.dotnet
    if not Path(dotnet_bin).is_file() and shutil.which(dotnet_bin) is None:
        raise SystemExit("dotnet CLI not found; install .NET 10 SDK or runtime")

    with tempfile.TemporaryDirectory(prefix="bayo3_shaders_run_") as td:
        run_work = Path(td)
        game_view = _prepare_case_insensitive_game_view(
            args.game_dir.resolve(), run_work / "game_view"
        )
        work_dir = run_work / "work"
        rc = _run_translator_actions(
            game_dir=game_view,
            work_dir=work_dir,
            run_work=run_work,
            harness=harness,
            kraken_worker=args.kraken_worker.resolve(),
            dotnet_bin=dotnet_bin,
            spirv_val=args.spirv_val,
            jobs=args.jobs,
        )
        if rc != 0:
            return rc

        spv_dir = work_dir / "spirv"
        checked, failures = validate_spirv_dir(spv_dir, spirv_val=args.spirv_val)
        if failures:
            for fail in failures[:20]:
                print(f"SPIR-V INVALID: {fail}", file=sys.stderr)
            return 1
        print(f"[bayo3-shaders] Validated {checked} SPIR-V modules")
        if args.out_dir:
            _publish_spirv_dir(spv_dir, args.out_dir)
            print(f"[bayo3-shaders] Published loose SPIR-V -> {args.out_dir}")
        if args.out_pack:
            return _pack_atomic(spv_dir, args.out_pack)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
