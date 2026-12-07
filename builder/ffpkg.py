# bayo3-ps5-recomp — ShadowMountPlus UFS2 All-in-One .ffpkg Packager (via BSD-2-Clause UFS2Tool).
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage an all-in-one Bayonetta 3 /app0 tree and pack PPSA99204.ffpkg (UFS2) for ShadowMountPlus."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from builder import ENV_PREFIX, INI_NAME, PROJECT_ROOT, TITLE_ID

DEFAULT_UFS2TOOL_DLL = PROJECT_ROOT / "tools" / "ufs2tool" / "UFS2Tool.dll"
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from bayo3_preflight_audit import locate_exefs_romfs  # noqa: E402


def resolve_ufs2tool_dll() -> Path:
    """Locate bundled UFS2Tool.dll (works both in repo checkout and AppImage)."""
    env = os.environ.get(f"{ENV_PREFIX}_UFS2TOOL_DLL", "").strip()
    if env:
        return Path(env).expanduser()
    return DEFAULT_UFS2TOOL_DLL


def _find_child_ci(parent: Path, name: str) -> Path | None:
    if not parent.is_dir():
        return None
    exact = parent / name
    if exact.is_dir():
        return exact
    low = name.lower()
    for child in parent.iterdir():
        if child.is_dir() and child.name.lower() == low:
            return child
    return None


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    if src.is_symlink():
        src = src.resolve(strict=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _link_or_copy_tree(
    src_dir: Path,
    dst_dir: Path,
    *,
    predicate: Callable[[Path], bool] | None = None,
) -> tuple[int, int]:
    count = 0
    total_bytes = 0
    for item in sorted(src_dir.rglob("*")):
        real_item = item.resolve(strict=True) if item.is_symlink() else item
        if not real_item.is_file():
            continue
        if predicate is not None and not predicate(real_item):
            continue
        rel = item.relative_to(src_dir)
        _link_or_copy(real_item, dst_dir / rel)
        count += 1
        total_bytes += real_item.stat().st_size
    return count, total_bytes


def compute_dynamic_bpi(total_bytes: int, file_count: int) -> int:
    """Compute UFS2 `-i` bytes-per-inode preventing inode exhaustion on many small .spv files."""
    min_inodes = max(file_count * 2 + 4096, 8192)
    return max(4096, min(262144, total_bytes // min_inodes))


def _resolve_spirv_dir(shader_cache_dir: Path | None, title_dir: Path) -> Path | None:
    candidates: list[Path] = []
    if shader_cache_dir is not None:
        sc = Path(shader_cache_dir)
        candidates.append(sc)
        candidates.append(sc / "spirv")
    candidates.extend([title_dir / "spirv", title_dir / "shader-cache"])
    for cand in candidates:
        if cand.is_dir() and (
            (cand / "results.tsv").is_file() or any(cand.glob("*.spv"))
        ):
            return cand
    return None


def build_ffpkg(
    title_dir: Path,
    *,
    game_dir: Path,
    romfs_bin: Path | None = None,  # kept optional for template API parity
    romfs_index: Path | None = None,  # kept optional for template API parity
    shader_cache_dir: Path | None = None,
    out_ffpkg: Path | None = None,
    ufs2tool_dll: Path | None = None,
    dotnet: str = "dotnet",
    progress_cb: Callable[[str], None] | None = None,
) -> Path:
    """Pack a ShadowMountPlus-ready all-in-one UFS2 image (<TITLE_ID>.ffpkg).

    Layout mounted read-only at /app0 by ShadowMountPlus:
      /eboot.bin
      /sce_module/libc.prx
      /sce_sys/{param.json, icon0.png, pic0.dds, pic1.dds}
      /bayo3.ini                 (dev xlate= stripped)
      /language.txt              (optional)
      /analysis/*.bin
      /extract/romfs/...         (case-insensitive romfs tree, symlinks resolved)
      /spirv/{results.tsv, *.spv}

    Writable per-user saves and GameBanana mods live in /data/bayo3-ps5/:
      /data/bayo3-ps5/user/save*/  and /data/bayo3-ps5/saves/
      /data/bayo3-ps5/mods/      (NOT baked into /app0)
    """
    _ = romfs_bin, romfs_index
    log = progress_cb or (lambda _m: None)
    dll = Path(ufs2tool_dll) if ufs2tool_dll is not None else resolve_ufs2tool_dll()
    if not dll.is_file():
        raise FileNotFoundError(f"Bundled UFS2Tool.dll not found: {dll}")
    if shutil.which(dotnet) is None:
        raise RuntimeError(f"'{dotnet}' runtime is required to run UFS2Tool.dll")

    title_dir = Path(title_dir)
    game_dir = Path(game_dir)
    out_path = Path(out_ffpkg) if out_ffpkg is not None else (title_dir.parent / f"{TITLE_ID}.ffpkg")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    for req in (
        title_dir / "eboot.bin",
        title_dir / "sce_module" / "libc.prx",
        title_dir / "sce_sys" / "param.json",
    ):
        if not req.is_file():
            raise FileNotFoundError(f"Missing required PS5 title artifact for .ffpkg: {req}")

    _, located_romfs = locate_exefs_romfs(game_dir)
    if located_romfs is None:
        located_romfs = _find_child_ci(game_dir, "romfs")
    if located_romfs is None:
        staged_romfs = title_dir / "extract" / "romfs"
        if staged_romfs.is_dir():
            located_romfs = staged_romfs
    if located_romfs is None or not located_romfs.is_dir():
        raise FileNotFoundError(f"Missing RomFS directory under {game_dir}")

    with tempfile.TemporaryDirectory(dir=out_path.parent, prefix=".ffpkg-") as work:
        stage_dir = Path(work) / "app0"
        stage_dir.mkdir(parents=True, exist_ok=True)
        log(f"[ffpkg] Staging all-in-one /app0 tree -> {stage_dir} ...")

        _link_or_copy(title_dir / "eboot.bin", stage_dir / "eboot.bin")
        _link_or_copy(title_dir / "sce_module" / "libc.prx", stage_dir / "sce_module" / "libc.prx")
        for sname in ("param.json", "icon0.png", "pic0.dds", "pic1.dds"):
            sp = title_dir / "sce_sys" / sname
            if sp.is_file():
                _link_or_copy(sp, stage_dir / "sce_sys" / sname)

        ini_src = title_dir / INI_NAME
        if ini_src.is_file():
            ini_lines = [
                ln
                for ln in ini_src.read_text(encoding="utf-8", errors="replace").splitlines()
                if not ln.strip().lower().startswith("xlate =")
                and not ln.strip().lower().startswith("xlate=")
            ]
            (stage_dir / INI_NAME).write_text("\n".join(ini_lines) + "\n", encoding="utf-8")

        lang_src = title_dir / "language.txt"
        if lang_src.is_file():
            _link_or_copy(lang_src, stage_dir / "language.txt")

        analysis_src = title_dir / "analysis"
        if analysis_src.is_dir():
            n_ana, _ = _link_or_copy_tree(
                analysis_src,
                stage_dir / "analysis",
                predicate=lambda p: p.suffix.lower() == ".bin",
            )
            if n_ana:
                log(f"[ffpkg] Bundled {n_ana} analysis metadata files")

        n_rom, _ = _link_or_copy_tree(located_romfs, stage_dir / "extract" / "romfs")
        if n_rom == 0:
            raise FileNotFoundError(f"No RomFS files found in {located_romfs}")

        spirv_src = _resolve_spirv_dir(shader_cache_dir, title_dir)
        if spirv_src is not None:
            n_spv, spv_bytes = _link_or_copy_tree(
                spirv_src,
                stage_dir / "spirv",
                predicate=lambda p: p.name == "results.tsv" or p.suffix.lower() == ".spv",
            )
            log(f"[ffpkg] Bundled SPIR-V cache ({n_spv} files, {spv_bytes / (1024**2):.1f} MiB)")

        file_count = 0
        total_bytes = 0
        for staged_file in stage_dir.rglob("*"):
            if staged_file.is_file():
                file_count += 1
                total_bytes += staged_file.stat().st_size
        bpi = compute_dynamic_bpi(total_bytes, file_count)

        log(
            f"[ffpkg] Staged {n_rom} RomFS files ({file_count} total files, "
            f"{total_bytes / (1024**3):.2f} GiB, -i {bpi}). Packing {out_path.name} ..."
        )
        tmp_out = Path(work) / "image.ffpkg"
        subprocess.run(
            [
                dotnet,
                str(dll),
                "newfs",
                "-O",
                "2",
                "-b",
                "65536",
                "-f",
                "65536",
                "-m",
                "0",
                "-S",
                "4096",
                "-i",
                str(bpi),
                "-D",
                str(stage_dir),
                str(tmp_out),
            ],
            check=True,
        )
        log("[ffpkg] Verifying UFS2 filesystem integrity (fsck_ufs -nf) ...")
        fsck = subprocess.run(
            [dotnet, str(dll), "fsck_ufs", "-nf", str(tmp_out)],
            capture_output=True,
            text=True,
            check=False,
        )
        if fsck.returncode != 0 or "is clean" not in fsck.stdout:
            raise RuntimeError(f"UFS2 integrity check failed (rc={fsck.returncode}):\n{fsck.stdout}\n{fsck.stderr}")
        tmp_out.replace(out_path)
        size_gb = out_path.stat().st_size / (1024**3)
        log(f"[ok] All-in-one ShadowMountPlus .ffpkg ready & verified clean: {out_path} ({size_gb:.2f} GiB)")
        return out_path
