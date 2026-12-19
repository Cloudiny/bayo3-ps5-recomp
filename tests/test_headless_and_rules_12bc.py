"""Tests for Headless Port Contract, Rule 12b (Loose Files), and Rule 12c (Low-RAM Build)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def test_port_config_headless_contract() -> None:
    cfg = json.loads((PROJECT_ROOT / "port_config.json").read_text(encoding="utf-8"))
    assert cfg["has_gui"] is False
    assert cfg["headless"] is True
    assert cfg["supports_framegen"] is False
    assert cfg["supports_fps_hud"] is True
    assert cfg["supports_hud_position"] is True
    assert cfg["default_hud_pos"] == "top_right"
    assert cfg["supports_mods"] is True
    assert cfg["gamebanana_game_id"] == 17404


def test_wsl_entry_supports_eboot_only_and_work_scratch() -> None:
    src = (PROJECT_ROOT / "builder" / "wsl_entry.py").read_text(encoding="utf-8")
    assert 'options.get("eboot_only", False)' in src
    assert 'title_dir / ".work" / "extracted-dumps"' in src
    assert "eboot_only=eboot_only" in src


def test_cli_parses_eboot_only_flag() -> None:
    from builder import cli

    args = cli.build_arg_parser().parse_args(["--build", "--eboot-only"])
    assert args.build is True
    assert args.eboot_only is True


def test_rule_12b_stage_loose_data_dir(tmp_path: Path) -> None:
    from builder import cli

    game_dir = tmp_path / "dump"
    (game_dir / "exefs").mkdir(parents=True)
    (game_dir / "exefs" / "main").write_bytes(b"NSO0")
    (game_dir / "romfs").mkdir(parents=True)
    (game_dir / "romfs" / "core_000.pkz").write_bytes(b"PKZDATA")

    out_root = tmp_path / "out"
    title_dir = out_root / "PPSA99204"
    (title_dir / "analysis").mkdir(parents=True)
    (title_dir / "analysis" / "main.bin").write_bytes(b"AN")
    (title_dir / "spirv").mkdir(parents=True)
    (title_dir / "spirv" / "results.tsv").write_text("ok\n", encoding="utf-8")
    (title_dir / "mods" / "Bayo3_DS4_Prompts" / "romfs").mkdir(parents=True)
    (title_dir / "mods" / "Bayo3_DS4_Prompts" / "romfs" / "ui_000.pkz").write_bytes(b"UI")
    (title_dir / "bayo3.ini").write_text("render_res = 2560x1440\n", encoding="utf-8")

    data_dir = cli.stage_loose_data_dir(
        title_dir,
        game_dir,
        title_dir / "spirv",
        include_shaders=True,
    )
    assert data_dir == out_root / "data_bayo3_ps5"
    assert (data_dir / "extract" / "romfs" / "core_000.pkz").read_bytes() == b"PKZDATA"
    assert (data_dir / "analysis" / "main.bin").read_bytes() == b"AN"
    assert (data_dir / "spirv" / "results.tsv").read_text(encoding="utf-8") == "ok\n"
    assert (data_dir / "mods" / "Bayo3_DS4_Prompts" / "romfs" / "ui_000.pkz").read_bytes() == b"UI"
    assert (data_dir / "bayo3.ini").read_text(encoding="utf-8") == "render_res = 2560x1440\n"


def test_rule_12c_default_jobs_memavailable(monkeypatch) -> None:
    from scripts import build_bayo3_ps5

    # 9.7 GiB free, 6 vCPU -> uses all 6 vCPUs after codegen exits
    monkeypatch.setattr(build_bayo3_ps5.os, "cpu_count", lambda: 6)
    monkeypatch.setattr(build_bayo3_ps5, "available_ram_bytes", lambda: int(9.7 * (1024**3)))
    assert build_bayo3_ps5.default_jobs() == 6

    # 3.5 GiB free, 8 vCPU -> capped to (3584 - 1024) // 768 = 3 workers
    monkeypatch.setattr(build_bayo3_ps5.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(build_bayo3_ps5, "available_ram_bytes", lambda: int(3.5 * (1024**3)))
    assert build_bayo3_ps5.default_jobs() == 3

    # Very low RAM (1.2 GiB) -> safely clamps to 1 worker
    monkeypatch.setattr(build_bayo3_ps5, "available_ram_bytes", lambda: int(1.2 * (1024**3)))
    assert build_bayo3_ps5.default_jobs() == 1


def test_rule_12c_lpt_ordering_in_ninja_build(tmp_path: Path, monkeypatch) -> None:
    from scripts import build_bayo3_ps5

    sdk = tmp_path / "ps5-kit"
    (sdk / "tools" / "bin").mkdir(parents=True)
    (sdk / "tools" / "bin" / "clang").write_text("", encoding="utf-8")
    (sdk / "kit" / "include" / "c++" / "v1").mkdir(parents=True)
    (sdk / "kit" / "include" / "vulkan").mkdir(parents=True)
    (sdk / "kit" / "kit.json").write_text('{"target_flags": []}', encoding="utf-8")

    work = tmp_path / ".work"
    gen_root = work / "bayo3_gen" / "gen"
    for mod in ("main", "subsdk0", "sdk"):
        (gen_root / mod).mkdir(parents=True)
    (gen_root / "main" / "small.cpp").write_text("int s() { return 1; }\n", encoding="utf-8")
    (gen_root / "subsdk0" / "huge.cpp").write_text("// " + ("x" * 20000) + "\n", encoding="utf-8")
    (gen_root / "sdk" / "medium.cpp").write_text("// " + ("y" * 4000) + "\n", encoding="utf-8")

    monkeypatch.setattr(build_bayo3_ps5, "stage_ps5_headers", lambda _w: tmp_path / "inc")
    ninja_path, objs = build_bayo3_ps5.generate_ninja_build(sdk, work, work / "bayo3_gen", runtime_only=False)
    assert ninja_path.is_file()
    gen_names = [o.name for o in objs if o.parent.parent.name == "gen"]
    assert gen_names == ["huge.o", "medium.o", "small.o"]
