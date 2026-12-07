# bayo3-ps5-recomp — Tests for GameBanana ID 17404 browser, safety filters, and RomFS staging.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify GameBanana API v11 parsing, ExeFS/ReShade/Zip Slip blocking, and RomFS layout."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from unittest import mock

import pytest

from builder import gamebanana


def test_fetch_mods_and_detail_parse_gamebanana_v11() -> None:
    index_payload = {
        "_aRecords": [
            {
                "_idRow": 500001,
                "_sName": "Classic Umbra Outfit",
                "_aSubmitter": {"_sName": "WitchModder"},
                "_aRootCategory": {"_sName": "Skins"},
                "_nDownloadCount": 4200,
                "_nViewCount": 9876,
                "_nLikeCount": 310,
                "_sProfileUrl": "https://gamebanana.com/mods/500001",
                "_aPreviewMedia": {
                    "_aImages": [
                        {
                            "_sBaseUrl": "https://images.gamebanana.com/img/ss/mods",
                            "_sFile530": "thumb_530.jpg",
                            "_sFile": "full_0.jpg",
                        }
                    ]
                },
            }
        ]
    }
    detail_payload = {
        "_idRow": 500001,
        "_sName": "Classic Umbra Outfit",
        "_sText": "<p>High-res Umbran dress.</p><br>Enjoy!",
        "_aSubmitter": {"_sName": "WitchModder"},
        "_aPreviewMedia": {
            "_aImages": [
                {"_sBaseUrl": "https://images.gamebanana.com/img/ss/mods", "_sFile": "shot1.jpg"},
                {"_sBaseUrl": "https://images.gamebanana.com/img/ss/mods", "_sFile": "shot2.png"},
            ]
        },
        "_aFiles": [
            {
                "_idRow": 9001,
                "_sFile": "umbra_outfit.zip",
                "_nFilesize": 1234567,
                "_sDownloadUrl": "https://gamebanana.com/dl/9001",
                "_sMd5Checksum": "deadbeef",
            }
        ],
    }

    with mock.patch("builder.gamebanana._http_get_json", return_value=index_payload) as mock_subfeed:
        browse_mods = gamebanana.fetch_mods(sort="default")
    assert gamebanana.DEFAULT_GAMEBANANA_GAME_ID == 17404
    assert "Game/17404/Subfeed" in mock_subfeed.call_args[0][0]
    assert "_sSort=default" in mock_subfeed.call_args[0][0]
    assert len(browse_mods) == 1
    assert browse_mods[0].mod_id == 500001
    assert browse_mods[0].views == 9876
    assert browse_mods[0].thumb_url == "https://images.gamebanana.com/img/ss/mods/thumb_530.jpg"

    with mock.patch("builder.gamebanana._http_get_json", return_value=index_payload) as mock_search:
        mods = gamebanana.fetch_mods(search="Umbra")
    assert "Util/Search/Results" in mock_search.call_args[0][0]
    assert "_idGameRow=17404" in mock_search.call_args[0][0]
    assert len(mods) == 1
    assert mods[0].mod_id == 500001
    assert mods[0].views == 9876

    with mock.patch("builder.gamebanana._http_get_json", return_value=detail_payload):
        detail = gamebanana.fetch_mod_detail(500001)
    assert "High-res Umbran dress." in detail.description_text
    assert detail.preview_urls == [
        "https://images.gamebanana.com/img/ss/mods/shot1.jpg",
        "https://images.gamebanana.com/img/ss/mods/shot2.png",
    ]
    assert detail.files[0].filename == "umbra_outfit.zip"


def test_fetch_categories_pagination_sections_and_sound_detail() -> None:
    calls: list[str] = []

    def _fake_get(url: str) -> object:
        calls.append(url)
        if "Mod/Categories" in url:
            return [
                {"_idRow": 20013, "_sName": "Skins", "_nItemCount": 115},
                {"_idRow": 19771, "_sName": "Other/Misc", "_nItemCount": 27},
                {"_idRow": 19772, "_sName": "GUIs", "_nItemCount": 1},
            ]
        if "_csvModelInclusions=Sound" in url:
            return {
                "_aMetadata": {"_nRecordCount": 3, "_nPerpage": 15, "_bIsComplete": True},
                "_aRecords": [
                    {
                        "_idRow": 69969,
                        "_sName": "Al Fine Voice Pack",
                        "_sModelName": "Sound",
                        "_nViewCount": 420,
                        "_nLikeCount": 12,
                    }
                ],
            }
        if "Mod/Index" in url:
            return {
                "_aMetadata": {"_nRecordCount": 115, "_nPerpage": 30, "_bIsComplete": False},
                "_aRecords": [
                    {"_idRow": 300 + i, "_sName": f"Skin {i}", "_sModelName": "Mod"} for i in range(30)
                ],
            }
        if "Subfeed" in url and "_nPage=1" in url:
            return {
                "_aMetadata": {"_nRecordCount": 146, "_nPerpage": 15, "_bIsComplete": False},
                "_aRecords": [{"_idRow": 100 + i, "_sName": f"All P1 {i}"} for i in range(15)],
            }
        if "Subfeed" in url and "_nPage=2" in url:
            return {
                "_aMetadata": {"_nRecordCount": 146, "_nPerpage": 15, "_bIsComplete": False},
                "_aRecords": [{"_idRow": 200 + i, "_sName": f"All P2 {i}"} for i in range(15)],
            }
        if "Sound/69969/ProfilePage" in url:
            return {"_idRow": 69969, "_sName": "Al Fine Voice Pack", "_sText": "BGM swap", "_aFiles": []}
        return {"_aMetadata": {"_nRecordCount": 1, "_bIsComplete": True}, "_aRecords": []}

    with mock.patch("builder.gamebanana._http_get_json", side_effect=_fake_get):
        cats = gamebanana.fetch_categories(17404)
        assert [(c.name, c.item_count, c.model_name) for c in cats] == [
            ("Skins", 115, "Mod"),
            ("Other/Misc", 27, "Mod"),
            ("GUIs", 1, "Mod"),
            ("Sounds", 3, "Sound"),
        ]

        all_p1 = gamebanana.fetch_mods_page(17404, page=1, per_page=30)
        assert len(all_p1.mods) == 30
        assert all_p1.total_count == 146
        assert all_p1.is_complete is False

        skins_p1 = gamebanana.fetch_mods_page(17404, page=1, per_page=30, category_id=20013, sort="most_downloaded")
        assert len(skins_p1.mods) == 30
        assert skins_p1.total_count == 115
        assert any("Generic_Category%5D=20013" in u and "Generic_MostDownloaded" in u for u in calls)

        snd_p1 = gamebanana.fetch_mods_page(17404, page=1, category_id=-1, model_name="Sound")
        assert snd_p1.mods[0].model_name == "Sound"

        snd_detail = gamebanana.fetch_mod_detail(69969, model_name="Sound")
        assert snd_detail.mod.model_name == "Sound"
        assert "Sound/69969/ProfilePage" in calls[-1]


def test_stage_romfs_mod_normalizes_extract_and_loose_paths(tmp_path: Path) -> None:
    mods_dir = tmp_path / "mods"

    # Case 1: archive uses extract/romfs/pl/model.dat wrapper
    z1 = tmp_path / "mod1.zip"
    with zipfile.ZipFile(z1, "w") as zf:
        zf.writestr("WrapperFolder/extract/romfs/pl/pl0000.dat", b"DAT1")
        zf.writestr("WrapperFolder/extract/romfs/effect/fx.eff", b"EFF1")
    u1 = tmp_path / "u1"
    gamebanana._extract_archive(z1, u1)
    out1 = gamebanana.stage_unpacked_mod_tree(u1, mods_dir, mod_name="Cool Outfit!", meta={"mod_id": 1})
    assert (out1 / "romfs" / "pl" / "pl0000.dat").read_bytes() == b"DAT1"
    assert (out1 / "romfs" / "effect" / "fx.eff").read_bytes() == b"EFF1"
    assert json.loads((out1 / ".gb_meta.json").read_text(encoding="utf-8"))["mod_id"] == 1

    # Case 2: loose .pkz directly in root -> normalized into romfs/data00.pkz
    z2 = tmp_path / "mod2.zip"
    with zipfile.ZipFile(z2, "w") as zf:
        zf.writestr("MyMod/data05.pkz", b"PKZ5")
    u2 = tmp_path / "u2"
    gamebanana._extract_archive(z2, u2)
    out2 = gamebanana.stage_unpacked_mod_tree(u2, mods_dir, mod_name="PKZ Pack")
    assert (out2 / "romfs" / "data05.pkz").read_bytes() == b"PKZ5"


@pytest.mark.parametrize(
    "bad_entry",
    [
        "Mod/exefs/main.npdm",
        "Mod/60fps.pchtxt",
        "Mod/dxgi.dll",
        "Mod/ReShade.ini",
        "../escape.pkz",
    ],
)
def test_incompatible_and_traversal_mods_blocked(tmp_path: Path, bad_entry: str) -> None:
    z = tmp_path / "bad.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(bad_entry, b"BAD")
    with pytest.raises(gamebanana.IncompatibleModError):
        unpack = tmp_path / "unpack"
        gamebanana._extract_archive(z, unpack)
        gamebanana.stage_unpacked_mod_tree(unpack, tmp_path / "mods", mod_name="BadMod")
