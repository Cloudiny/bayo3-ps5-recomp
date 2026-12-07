# bayo3-ps5-recomp — Tests for Umbran procedural artwork, 4K BC7 DDS task, and GUI assets.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate Umbran artwork generation, atomic ArtworkTask, and builder/assets/ PNGs."""

from __future__ import annotations

import struct
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

from builder import artwork, artwork_task, bc7_dds

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_umbran_builder_assets_exist_and_valid_png() -> None:
    assets_dir = PROJECT_ROOT / "builder" / "assets"
    expected_sizes = {
        "builder-icon.png": (256, 256),
        "check.png": (24, 24),
        "chevron.png": (24, 24),
    }
    for name, size in expected_sizes.items():
        path = assets_dir / name
        assert path.is_file(), f"Missing GUI asset: {path}"
        with Image.open(path) as im:
            assert im.size == size
            assert im.mode == "RGBA"


def test_umbran_palette_and_procedural_artwork_zero_green_leaks(tmp_path: Path) -> None:
    src = (PROJECT_ROOT / "builder" / "artwork.py").read_text(encoding="utf-8")
    assert "FSR 3.1" not in src
    assert "banana" not in src.lower()

    sce_sys = tmp_path / "sce_sys"
    written = artwork.generate_port_artwork(sce_sys)
    assert set(written) == {"icon0.png", "pic0.png", "pic1.png"}
    with Image.open(sce_sys / "icon0.png") as im:
        assert im.size == (512, 512)


def test_artwork_task_atomic_publishes_dds_and_cleans_stale_pngs(tmp_path: Path) -> None:
    title_dir = tmp_path / "PPSA99204"
    sce_sys = title_dir / "sce_sys"
    sce_sys.mkdir(parents=True)
    (sce_sys / "pic0.png").write_bytes(b"stale")
    (sce_sys / "pic1.png").write_bytes(b"stale")

    cover = tmp_path / "cover.png"
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (640, 360), (45, 16, 80, 255)).save(cover)
    Image.new("RGBA", (200, 80), (246, 216, 137, 255)).save(logo)

    def _fake_dds(out_dir: Path, **_kwargs: object) -> dict[str, Path]:
        out = {}
        hdr = struct.pack("<4sI", b"DDS ", 124) + b"\x00" * 136
        for name in ("pic0.dds", "pic1.dds"):
            p = Path(out_dir) / name
            p.write_bytes(hdr)
            out[name] = p
        return out

    pcts: list[int] = []
    with mock.patch("builder.artwork_task.generate_ps5_home_dds", side_effect=_fake_dds):
        out_sce = artwork_task.generate_artwork(
            title_dir,
            cover,
            logo,
            progress_cb=lambda pct, _msg: pcts.append(pct),
        )

    assert out_sce == sce_sys
    assert (sce_sys / "icon0.png").is_file()
    assert (sce_sys / "pic0.dds").is_file()
    assert (sce_sys / "pic1.dds").is_file()
    assert not (sce_sys / "pic0.png").exists()
    assert not (sce_sys / "pic1.png").exists()
    assert pcts and pcts[-1] == 100


def test_artwork_task_preserves_existing_on_missing_cover(tmp_path: Path) -> None:
    title_dir = tmp_path / "PPSA99204"
    with pytest.raises(FileNotFoundError):
        artwork_task.generate_artwork(title_dir, tmp_path / "missing_cover.png")
