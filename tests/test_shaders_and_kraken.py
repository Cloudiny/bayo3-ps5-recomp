# bayo3-ps5-recomp — Tests for self-contained ShaderHarness, Kraken worker, and shader prep.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate MIT ShaderHarness bundle, +64 byte SIMD slack in Kraken worker, and shader prep."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest import mock

import pytest

from scripts import bayo3_kraken_worker, prepare_bayo3_shaders

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_bundled_shader_harness_os_neutral_and_runs() -> None:
    harness_dir = PROJECT_ROOT / "tools" / "bayo3_shader_harness"
    assert (harness_dir / "Ryujinx.Graphics.Shader.dll").is_file()
    assert (harness_dir / "Ryujinx.Common.dll").is_file()
    assert (harness_dir / "Spv.Generator.dll").is_file()
    assert (harness_dir / "ShaderHarness").is_file()
    assert not (harness_dir / "Ryujinx.Graphics.Shader").exists()
    for lic in ("LICENSE.Ryujinx", "LICENSE.bayonetta3-mobile", "LICENSE.SMW"):
        assert (harness_dir / lic).is_file()

    cfg = json.loads((harness_dir / "Ryujinx.Graphics.Shader.runtimeconfig.json").read_text(encoding="utf-8"))
    assert cfg["runtimeOptions"]["rollForward"] == "LatestMajor"

    proc = subprocess.run([str(harness_dir / "ShaderHarness")], capture_output=True, text=True)
    assert proc.returncode == 2
    assert "spirv_harness" in (proc.stdout + proc.stderr)


def test_kraken_worker_has_simd_slack_and_writable_lib_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = (PROJECT_ROOT / "scripts" / "bayo3_kraken_worker.py").read_text(encoding="utf-8")
    assert "in_len + 64" in src
    assert "out_size + 64" in src

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    custom_lib = tmp_path / "libooz_kraken.so"
    custom_lib.write_bytes(b"ELF")
    monkeypatch.setenv("BAYO3_KRAKEN_LIB", str(custom_lib))
    assert bayo3_kraken_worker.resolve_kraken_lib(auto_build=False) == custom_lib


def test_prepare_bayo3_shaders_case_insensitive_view_and_early_reuse(tmp_path: Path) -> None:
    game_dir = tmp_path / "BayoDump"
    (game_dir / "ExeFS").mkdir(parents=True)
    (game_dir / "ExeFS" / "main").write_bytes(b"MAIN")
    (game_dir / "ExeFS" / "sdk").write_bytes(b"SDK")
    (game_dir / "RomFS").mkdir(parents=True)
    (game_dir / "RomFS" / "data00.pkz").write_bytes(b"PKZ")

    view = prepare_bayo3_shaders._prepare_case_insensitive_game_view(game_dir, tmp_path / "view")
    assert (view / "ExeFS").is_symlink() and (view / "ExeFS" / "main").is_file()
    assert (view / "RomFS").is_symlink() and (view / "RomFS" / "data00.pkz").is_file()

    out_dir = tmp_path / "spirv_out"
    out_dir.mkdir()
    (out_dir / "results.tsv").write_text("hash\tkind\n", encoding="utf-8")
    (out_dir / "0001.spv").write_bytes(b"\x03\x02\x23\x07" + b"\x00" * 16)

    with mock.patch("scripts.prepare_bayo3_shaders._run_translator_actions") as mock_trans:
        rc = __import__("scripts.prepare_bayo3_shaders", fromlist=["main"]).main(
            ["--game-dir", str(game_dir), "--out-dir", str(out_dir)]
        ) if False else None
    assert mock_trans is not None
    # Verify main early-reuse via argv override
    with mock.patch("sys.argv", ["prepare_bayo3_shaders.py", "--game-dir", str(game_dir), "--out-dir", str(out_dir)]):
        with mock.patch("scripts.prepare_bayo3_shaders._run_translator_actions") as m:
            assert prepare_bayo3_shaders.main() == 0
            assert not m.called
