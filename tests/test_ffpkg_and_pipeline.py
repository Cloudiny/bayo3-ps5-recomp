# bayo3-ps5-recomp — Tests for Bayo3 /app0 .ffpkg staging, dynamic UFS2 -i, and INI presets.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate Bayonetta 3 /app0 UFS2 staging, dynamic -i inodes, symlinks, and bayo3.ini presets."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

from builder import INI_NAME, cli, ffpkg


def test_dynamic_bpi_prevents_inode_exhaustion() -> None:
    # Many tiny SPIR-V files -> clamp to 4096 BPI minimum so inodes scale well above file_count
    assert ffpkg.compute_dynamic_bpi(40 * 1024 * 1024, 15000) == 4096
    # Large single archive -> bounded to 262144 max BPI
    assert ffpkg.compute_dynamic_bpi(20 * 1024**3, 100) == 262144


def test_ffpkg_stages_bayo3_app0_layout_and_excludes_mods(tmp_path: Path) -> None:
    title_dir = tmp_path / "PPSA99204"
    (title_dir / "sce_module").mkdir(parents=True)
    (title_dir / "sce_sys").mkdir(parents=True)
    (title_dir / "analysis").mkdir(parents=True)
    (title_dir / "mods" / "TestMod" / "romfs").mkdir(parents=True)
    (title_dir / "eboot.bin").write_bytes(b"ELF" + b"\x00" * 64)
    (title_dir / "sce_module" / "libc.prx").write_bytes(b"PRX")
    (title_dir / "sce_sys" / "param.json").write_text('{"titleId":"PPSA99204"}', encoding="utf-8")
    (title_dir / INI_NAME).write_text("render_res = 2560x1440\nxlate = listen://1234\n", encoding="utf-8")
    (title_dir / "analysis" / "main.bin").write_bytes(b"ANA")
    (title_dir / "mods" / "TestMod" / "romfs" / "x.dat").write_bytes(b"MOD")

    game_dir = tmp_path / "GameDump"
    (game_dir / "ExeFS").mkdir(parents=True)
    (game_dir / "ExeFS" / "main").write_bytes(b"NSO")
    (game_dir / "ExeFS" / "sdk").write_bytes(b"SDK")
    (game_dir / "ExeFS" / "main.npdm").write_bytes(b"NPDM")
    real_romfs_file = tmp_path / "real_data00.pkz"
    real_romfs_file.write_bytes(b"PKZ0")
    (game_dir / "RomFS").mkdir(parents=True)
    (game_dir / "RomFS" / "data00.pkz").symlink_to(real_romfs_file)

    spirv_dir = tmp_path / "spirv_src"
    spirv_dir.mkdir()
    (spirv_dir / "results.tsv").write_text("hash\tkind\n", encoding="utf-8")
    (spirv_dir / "abc.spv").write_bytes(b"\x03\x02\x23\x07" + b"\x00" * 16)

    seen_stage: dict[str, object] = {}

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "newfs" in cmd:
            stage = Path(cmd[cmd.index("-D") + 1])
            seen_stage["bpi"] = int(cmd[cmd.index("-i") + 1])
            seen_stage["has_eboot"] = (stage / "eboot.bin").is_file()
            seen_stage["has_analysis"] = (stage / "analysis" / "main.bin").is_file()
            seen_stage["romfs_file_is_real"] = (
                (stage / "extract" / "romfs" / "data00.pkz").is_file()
                and not (stage / "extract" / "romfs" / "data00.pkz").is_symlink()
            )
            seen_stage["has_spirv"] = (stage / "spirv" / "results.tsv").is_file() and (
                stage / "spirv" / "abc.spv"
            ).is_file()
            seen_stage["has_mods"] = (stage / "mods").exists()
            seen_stage["ini_txt"] = (stage / INI_NAME).read_text(encoding="utf-8")
            Path(cmd[-1]).write_bytes(b"UFS2")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if "fsck_ufs" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "image is clean\n", "")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    fake_dll = tmp_path / "UFS2Tool.dll"
    fake_dll.write_bytes(b"DLL")
    out_ffpkg = tmp_path / "PPSA99204.ffpkg"

    with (
        mock.patch("shutil.which", return_value="/usr/bin/dotnet"),
        mock.patch("subprocess.run", side_effect=_fake_run),
    ):
        res = ffpkg.build_ffpkg(
            title_dir,
            game_dir=game_dir,
            shader_cache_dir=spirv_dir,
            out_ffpkg=out_ffpkg,
            ufs2tool_dll=fake_dll,
        )

    assert res == out_ffpkg and out_ffpkg.is_file()
    assert seen_stage["has_eboot"] is True
    assert seen_stage["has_analysis"] is True
    assert seen_stage["romfs_file_is_real"] is True
    assert seen_stage["has_spirv"] is True
    assert seen_stage["has_mods"] is False
    assert "xlate" not in str(seen_stage["ini_txt"])


def test_write_bayo3_ini_1440p_default_no_framegen_and_hud_pos(tmp_path: Path) -> None:
    ini_path = tmp_path / INI_NAME
    cli.write_bayo3_ini(ini_path)
    text = ini_path.read_text(encoding="utf-8")
    assert "fps_hud = 1" in text
    assert "fps_hud_pos = top_right" in text
    assert "render_res = 2560x1440" in text
    assert "fps_cap = 60" in text
    assert "frame_gen = 2x" not in text

    cli.write_bayo3_ini(ini_path, res="3840x2160", fps_cap=30, fps_hud=False, fps_hud_pos="bottom_left", audio_volume=75)
    text2 = ini_path.read_text(encoding="utf-8")
    assert "render_res = 3840x2160" in text2
    assert "fps_cap = 30" in text2
    assert "fps_hud = 0" in text2
    assert "fps_hud_pos = bottom_left" in text2
    assert "audio_volume = 75" in text2
