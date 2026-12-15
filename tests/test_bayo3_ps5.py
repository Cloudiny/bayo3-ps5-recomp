"""Unit tests for bayo3-ps5-recomp (PPSA99204): VA layout, preflight, SPIR-V validator, and non-mutating staging."""

from __future__ import annotations

import json
import re
import struct
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import bayo3_preflight_audit as preflight
import build_bayo3_ps5 as bayo3_build
import prepare_bayo3_shaders as bayo3_shaders


def test_port_config_bayo3_identity() -> None:
    cfg = json.loads((PROJECT_ROOT / "port_config.json").read_text(encoding="utf-8"))
    assert cfg["slug"] == "bayo3"
    assert cfg["title_id"] == "PPSA99204"
    assert cfg["app_name"] == "PS5Bayo3Builder"
    assert cfg["data_slug"] == "bayo3-ps5"
    assert cfg["scenario"] == "cpp20_static_lifter"
    assert cfg["flexible_memory_bytes"] == 1073741824


def test_ps5_va_layout_invariants() -> None:
    """All Bayonetta 3 PS5 guest VA regions must be <= 16 GiB, non-overlapping, and inside W3 [144, 256) GiB."""
    hdr = (PROJECT_ROOT / "ps5" / "bayo3_ps5_va.h").read_text(encoding="utf-8")
    defs = {
        m.group(1): int(m.group(2), 16)
        for m in re.finditer(r"#define\s+(BAYO3_PS5_\w+)\s+(0x[0-9A-Fa-f]+)ULL", hdr)
    }
    w3_start = 144 * (1 << 30)
    w3_end = 256 * (1 << 30)
    horizon_39bit = 1 << 39
    max_chunk = 16 * (1 << 30)

    regions = [
        ("modules", defs["BAYO3_PS5_NX_BASE"], defs["BAYO3_PS5_MODULE_SIZE"]),
        ("heap", defs["BAYO3_PS5_HEAP_BASE"], defs["BAYO3_PS5_HEAP_SIZE"]),
        ("alias", defs["BAYO3_PS5_ALIAS_BASE"], defs["BAYO3_PS5_ALIAS_SIZE"]),
        ("stack", defs["BAYO3_PS5_STACK_BASE"], defs["BAYO3_PS5_STACK_SIZE"]),
        ("kernel", defs["BAYO3_PS5_KERNEL_BASE"], defs["BAYO3_PS5_KERNEL_SIZE"]),
        ("thunk", defs["BAYO3_PS5_THUNK_BASE"], defs["BAYO3_PS5_THUNK_SIZE"]),
    ]
    regions.sort(key=lambda r: r[1])
    for name, base, size in regions:
        assert size <= max_chunk, f"{name} exceeds PS5 16 GiB reservation cap"
        assert base >= w3_start, f"{name} below PS5 W3 window"
        assert base + size <= w3_end, f"{name} exceeds PS5 W3 window"
        assert base + size <= horizon_39bit, f"{name} exceeds 39-bit Horizon VA space"
        assert (base & 0xFFFF) == 0, f"{name} not 64 KiB aligned"
    for (_, b1, s1), (_, b2, _) in zip(regions, regions[1:]):
        assert b1 + s1 <= b2, "VA regions overlap"


def test_preflight_audit_structural_and_pkz(tmp_path: Path) -> None:
    exefs = tmp_path / "exefs"
    romfs = tmp_path / "romfs"
    exefs.mkdir()
    romfs.mkdir()
    for mod in ("main", "subsdk0", "sdk"):
        (exefs / mod).write_bytes(b"NSO0" + b"\x00" * 60)
    (romfs / "core_000.pkz").write_bytes(b"pkzl")
    # Valid minimal 32-byte pkzl v0x20000 header
    pkz = struct.pack("<4sIQ4I", b"pkzl", 0x20000, 32, 0, 32, 0, 16)
    (romfs / "root_000.pkz").write_bytes(pkz)

    rep = preflight.audit_bayo3_dump(tmp_path, check_hashes=False)
    assert rep["ok"] is True, rep["errors"]
    assert rep["romfs_checks"]["root_000.pkz"]["ok"] is True

    # Corrupt magic -> must fail
    (romfs / "root_000.pkz").write_bytes(b"BAD!" + pkz[4:])
    rep_bad = preflight.audit_bayo3_dump(tmp_path, check_hashes=False)
    assert rep_bad["ok"] is False


def test_spirv_structural_validator() -> None:
    # Minimal valid SPIR-V: 5-word header + OpFunction (wc=5, op=54) + OpFunctionEnd (wc=1, op=56)
    valid = struct.pack(
        "<5I5II",
        0x07230203, 0x00010500, 0, 10, 0,
        (5 << 16) | 54, 1, 2, 0, 3,
        (1 << 16) | 56,
    )
    ok, _ = bayo3_shaders.validate_spirv_bytes(valid)
    assert ok is True

    # Truncated OpFunctionEnd -> must fail
    ok_trunc, _ = bayo3_shaders.validate_spirv_bytes(valid[:-4])
    assert ok_trunc is False

    # Bad magic -> must fail
    ok_bad, _ = bayo3_shaders.validate_spirv_bytes(b"\x00" * 24)
    assert ok_bad is False


def test_non_mutating_ps5_header_staging(tmp_path: Path) -> None:
    upstream_rt = PROJECT_ROOT / "third_party" / "upstream" / "runtime" / "include" / "nx" / "runtime.h"
    before = upstream_rt.read_text(encoding="utf-8")
    inc = bayo3_build.stage_ps5_headers(tmp_path)
    staged = (inc / "nx" / "runtime.h").read_text(encoding="utf-8")
    assert "#if defined(__PROSPERO__)" in staged
    assert "BAYO3_PS5_HEAP_BASE" in staged
    assert upstream_rt.read_text(encoding="utf-8") == before


def test_gui_has_bayo3_umbran_violet_theme() -> None:
    gui_src = (PROJECT_ROOT / "builder" / "gui.py").read_text(encoding="utf-8")
    assert "#0c0814" in gui_src
    assert "#c77dff" in gui_src
    assert "#f5d380" in gui_src
    assert "#0b1110" not in gui_src  # Never reuse template default green palette verbatim


@pytest.mark.skipif(
    not (PROJECT_ROOT / "third_party" / "ps5-sdk" / "tools" / "bin" / "clang").exists(),
    reason="local ps5-sdk not present",
)
def test_ps5_cpp20_bridge_cross_compiles(tmp_path: Path) -> None:
    sdk = bayo3_build.resolve_ps5_sdk()
    objs = bayo3_build.verify_ps5_cpp_bridge(sdk, tmp_path)
    assert len(objs) == 7
    for obj in objs:
        assert obj.is_file() and obj.stat().st_size > 0


def test_platform_ps5_memory_and_ipc_guards() -> None:
    src = (PROJECT_ROOT / "ps5" / "platform_ps5.cpp").read_text(encoding="utf-8")
    # Exact 5-region guest-VA guard in read_at prevents mspace host-heap corruption in unreserved VA holes
    assert "is_bayo3_guest_va" in src and "BAYO3_PS5_NX_BASE" in src
    # Guest DMEM MUST use PS5_KERNEL_DIRECT_TYPE_CPU (12 = WB Onion), NEVER 3 (WC Garlic -> 0.10 GB/s reads!)
    assert "12 /* PS5_KERNEL_DIRECT_TYPE_CPU */" in src
    assert "3 /* SCE_KERNEL_WB_ONION */" not in src
    # decommit -> commit must restore RW permissions and zero re-committed units
    assert "g_decommitted_units" in src
    # SIGSEGV/SIGBUS handler must delegate to write_watch_fault (page_watch + texture write_watch)
    assert "write_watch_fault" in src
    # Stale exit.flag cleanup on startup + atomic cmd_input.txt injection
    assert "stale_exit" in src
    assert "cmd_input.txt" in src


def test_build_script_stages_real_libopus_and_ps5_fibers() -> None:
    src = (PROJECT_ROOT / "scripts" / "build_bayo3_ps5.py").read_text(encoding="utf-8")
    assert "opus_decoder_get_size" in src
    assert "opus_*.o" in src
    assert "NX_FIBER_PS5_X64" in src
    assert "nx_host_switch" in src


def test_kraken_worker_script_present_and_parseable() -> None:
    worker = PROJECT_ROOT / "scripts" / "bayo3_kraken_worker.py"
    assert worker.is_file()
    compile(worker.read_text(encoding="utf-8"), str(worker), "exec")


def test_movie_ps5_rule_of_five_and_single_threaded_vp9() -> None:
    src = (PROJECT_ROOT / "ps5" / "movie_ps5.cpp").read_text(encoding="utf-8")
    # Rule of Five: prevent double-fclose(fp_) when WebmDemuxer is moved into Ps5WebmStream
    assert "WebmDemuxer(const WebmDemuxer &) = delete;" in src
    assert "WebmDemuxer(WebmDemuxer &&o) noexcept" in src
    assert "o.fp_ = nullptr;" in src
    # Single-threaded VP9 decode avoids libavcodec pthread_frame crashes on PS5
    assert 'av_opt_set_int(avctx, "threads", 1, 0)' in src
    assert 'av_opt_set(avctx, "thread_type", "slice", 0)' in src


def test_hud_menu_has_cloudiny_github_credit() -> None:
    src = (PROJECT_ROOT / "ps5" / "hud_menu_ps5.cpp").read_text(encoding="utf-8")
    assert "GITHUB.COM/CLOUDINY" in src
    assert "bayo3_ps5_boot_toast" in src
    assert "PS5 PORT // GITHUB.COM/CLOUDINY" in src

    blend_src = (PROJECT_ROOT / "ps5" / "panel_blend_ps5.cpp").read_text(encoding="utf-8")
    assert "ps5_panel_alpha_blend_slot" in blend_src
    assert "ps5_panel_release_slot" in blend_src

    build_src = (PROJECT_ROOT / "scripts" / "build_bayo3_ps5.py").read_text(encoding="utf-8")
    assert "boot_toast_record" in build_src


def test_ps5_throughput_defaults_and_live_fps_mode() -> None:
    plat_src = (PROJECT_ROOT / "ps5" / "platform_ps5.cpp").read_text(encoding="utf-8")
    assert 'setenv("NX_EARLY_COMPLETE", "1", 0);' in plat_src
    assert 'setenv("NX_RECORD_COMPACT", "1", 0);' in plat_src
    assert 'setenv("NX_RECORD_BATCH", "1", 0);' in plat_src
    assert 'setenv("NX_PRESENT_QUEUE", "3", 0);' in plat_src
    assert 'setenv("NX_COPY_BEHIND", "3", 0);' in plat_src
    assert 'setenv("BAYO3_DISPLAY_HEIGHT"' in plat_src
    assert 'setenv("NX_MICRO", "1", 0);' in plat_src
    assert 'setenv("NX_CRASH_NVN", "0", 0);' in plat_src
    assert 'setenv("NX_REPLAY_CUTS", "all", 0);' in plat_src
    assert 'setenv("NX_SPLIT_EXACT", "1", 0);' in plat_src
    assert 'setenv("NX_CLEARS_TRANSFER", "1", 0);' in plat_src
    assert 'setenv("NX_DYNAMIC_UBO", "1", 0);' in plat_src
    assert 'setenv("NX_INDIRECT_PROF", "1", 0);' in plat_src
    assert 'setenv("NX_SCENE_PROBE", "60", 0);' in plat_src
    assert 'setenv("NX_DEFER_WRITEBACK"' not in plat_src
    assert 'setenv("NX_DESCRIPTOR_TEMPLATE"' not in plat_src

    menu_src = (PROJECT_ROOT / "ps5" / "hud_menu_ps5.cpp").read_text(encoding="utf-8")
    assert "std::atomic<int> g_ps5_fps_cap{60};" in menu_src
    assert '{"60 FPS", "30 FPS"}' in menu_src
    assert "bayo3_ps5_hud_position" in menu_src
    assert '"1440P"' in menu_src
    assert '"4K (EXP)"' in menu_src
    assert '"1080P"' in menu_src
    assert '"< %s >"' in menu_src

    build_src = (PROJECT_ROOT / "scripts" / "build_bayo3_ps5.py").read_text(encoding="utf-8")
    assert "g_ps5_fps_cap.load" in build_src
    assert "static Slot table[4096];" in build_src
    assert "T* get_replay(uint64_t guest)" in build_src
    assert "NX_REPLAY_ONLY_TU" not in build_src
    assert "pool_at_gpu_replay" in build_src
    assert "cxx_rt_hot" in build_src
    assert "g_view_hits[2048]" in build_src
    assert "kFrontSlots = 16384" in build_src
    assert "kHandleSlots = 4096" in build_src
    assert "kSetSlots = 16384" in build_src
    assert "SmallSpans" in build_src
    assert "_mm256_xor_si256" in build_src and "_mm_prefetch" in build_src
    assert "nvn_renderpass.cpp" in build_src and "nvn_stencil.cpp" in build_src
    assert "nvn_program.cpp" in build_src
    assert "program_require_complete_replay" in build_src
    assert "program_shaders_replay" in build_src
    assert "buffer_remaining_at_gpu_replay" in build_src
    assert "written_write_version" in build_src
    assert "g_fast_sampled" in build_src
    assert "g_spans_min" in build_src
    assert "need_ubo_pad" in build_src
    assert 'setenv("NX_PIPE_PREWARM", "0", 0);' in plat_src
    assert 'setenv("NX_PIPE_THREADS", "1", 0);' in plat_src
    assert 'setenv("NX_ASYNC_PIPELINES", "1", 0);' in plat_src
    assert 'setenv("NX_EXTENDED_DYNAMIC_STATE", "1", 0);' in plat_src
    assert 'setenv("NX_ASTC_CACHE_MB", "64", 0);' in plat_src
    assert 'setenv("NX_TEX_PREP_MB", "64", 0);' in plat_src
    assert "b3_scene_clock.cpp" in build_src
    assert "radv_pipeline_lock" in build_src
    assert "nvn_pipeline_cache.cpp" in build_src
    assert "bayo3_pipe_wk" in build_src
    assert "4u << 20" in build_src
    assert "try_to_lock" in build_src

    # Overlay auto-pause pulse + continuous audio drain while muted (cutscene A/V sync)
    assert "g_ps5_request_native_pause" in menu_src
    assert "g_ps5_request_native_pause" in plat_src
    assert "p.buttons = kPlus;" in plat_src
    drain_section = plat_src.split("void *audio_drain_thread", 1)[1].split("if (g_audio_handle >= 0)", 1)[0]
    pop_pos = drain_section.find("g_audio_q.pop_front();")
    mute_pos = drain_section.find("if (g_audio_paused.load")
    assert 0 < pop_pos < mute_pos, "audio_drain_thread must drain g_audio_q before zeroing grain while paused"


def test_default_ps_prompts_mod_config_and_fault_tolerance(tmp_path, monkeypatch):
    from builder import DEFAULT_PS_PROMPTS_MOD
    from builder import gamebanana as gb

    assert isinstance(DEFAULT_PS_PROMPTS_MOD, dict)
    assert DEFAULT_PS_PROMPTS_MOD["mod_id"] == 409185
    assert DEFAULT_PS_PROMPTS_MOD["file_id"] == 883448
    assert DEFAULT_PS_PROMPTS_MOD["mod_name"] == "Bayo3_DS4_Prompts"

    # Unconfigured returns None
    assert gb.ensure_default_ps_prompts_mod(tmp_path / "mods", spec=None) is None

    # Cached mod returns immediately without touching the network
    cached = tmp_path / "mods" / "Bayo3_DS4_Prompts" / "romfs"
    cached.mkdir(parents=True)
    (cached / "ui_000.pkz").write_bytes(b"pkzl")
    monkeypatch.setattr(
        gb,
        "download_and_stage_mod",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should not download when cached")),
    )
    res = gb.ensure_default_ps_prompts_mod(tmp_path / "mods", spec=DEFAULT_PS_PROMPTS_MOD)
    assert res == tmp_path / "mods" / "Bayo3_DS4_Prompts"

    # Offline / network failure returns None cleanly and never fails the build
    msgs: list[str] = []
    monkeypatch.setattr(
        gb,
        "download_and_stage_mod",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("offline")),
    )
    res_fail = gb.ensure_default_ps_prompts_mod(
        tmp_path / "empty_mods",
        spec=DEFAULT_PS_PROMPTS_MOD,
        progress_cb=lambda _p, m: msgs.append(m),
    )
    assert res_fail is None
    assert any("skipped" in m.lower() for m in msgs)


def test_bundled_vulkan_headers_match_vk_gen(tmp_path):
    from scripts.build_bayo3_ps5 import PROJECT_ROOT, stage_ps5_headers

    vk_core = PROJECT_ROOT / "third_party" / "vulkan-headers" / "include" / "vulkan" / "vulkan_core.h"
    assert vk_core.is_file(), "Khronos C Vulkan-Headers must be vendored under third_party/vulkan-headers/"
    vk_text = vk_core.read_text(encoding="utf-8", errors="ignore")
    for pfn in (
        "PFN_vkClearShaderInstrumentationMetricsARM",
        "PFN_vkCmdBeginConditionalRendering2EXT",
        "PFN_vkCmdBeginCustomResolveEXT",
        "PFN_vkCmdBeginGpaSampleAMD",
    ):
        assert pfn in vk_text, f"Bundled vulkan_core.h missing {pfn} required by vk_gen.h"

    inc = stage_ps5_headers(tmp_path / "work")
    staged_vk = (inc / "vulkan").resolve()
    assert staged_vk == vk_core.parent.resolve()


def test_build_bayo3_script_adds_project_root_to_sys_path():
    from builder import PROJECT_ROOT

    src = (PROJECT_ROOT / "scripts" / "build_bayo3_ps5.py").read_text(encoding="utf-8")
    assert "if str(PROJECT_ROOT) not in sys.path:" in src
    wsl_src = (PROJECT_ROOT / "builder" / "wsl_entry.py").read_text(encoding="utf-8")
    assert 'os.environ["PYTHONPATH"]' in wsl_src
    assert 'include_prompts=bool(options.get("include_prompts", False))' in wsl_src
    gb_src = (PROJECT_ROOT / "builder" / "gamebanana.py").read_text(encoding="utf-8")
    assert 'shutil.which("tar") if os.name == "nt"' in gb_src
