#!/usr/bin/env python3
# bayo3-ps5-recomp — End-to-End Bayonetta 3 (v1.2.0) -> PS5 FSELF / .ffpkg Builder.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lift Bayonetta 3 NSOs to C++20, generate Ninja build, cross-compile with ps5-kit clang++, and sign FSELF."""

from __future__ import annotations

import argparse
import json
import os
import re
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

# Exact upstream Bayonetta 3 runtime source list (matching third_party/upstream/CMakeLists.txt)
UPSTREAM_RUNTIME_SOURCES: tuple[str, ...] = (
    "games/bayonetta3/game.cpp",
    "runtime/src/main.cpp",
    "runtime/src/sampler.cpp",
    "runtime/src/loader.cpp",
    "runtime/src/memory.cpp",
    "runtime/src/kernel.cpp",
    "runtime/src/kernel_watch.cpp",
    "runtime/src/ipc.cpp",
    "runtime/src/svc_am.cpp",
    "runtime/src/svc_set.cpp",
    "runtime/src/language.cpp",
    "runtime/src/svc_misc.cpp",
    "runtime/src/svc_nv.cpp",
    "runtime/src/svc_time.cpp",
    "runtime/src/svc_process.cpp",
    "runtime/src/hle_fs.cpp",
    "runtime/src/svc_account.cpp",
    "runtime/src/users.cpp",
    "runtime/src/hle_ro.cpp",
    "runtime/src/hle_vi.cpp",
    "runtime/src/hle_hid.cpp",
    "runtime/src/hle_net.cpp",
    "runtime/src/hle_audio.cpp",
    "runtime/src/hle_pl.cpp",
    "runtime/src/input_script.cpp",
    "runtime/src/touch_layout.cpp",
    "runtime/src/touch_art.cpp",
    "runtime/src/perf_hint.cpp",
    "runtime/src/frame_stats.cpp",
    "runtime/src/write_watch.cpp",
    "runtime/src/page_watch.cpp",
    "runtime/src/hle_fiber.cpp",
    "runtime/src/svc_opus.cpp",
    "runtime/src/movie.cpp",
    "runtime/src/hle_movie.cpp",
    "runtime/src/hle_movie_api.cpp",
    "runtime/src/movie_host_decoder.cpp",
    "runtime/src/b3_scene_clock.cpp",
    "runtime/src/b3_fps_counters.cpp",
    "runtime/src/b3_model_lod.cpp",
    "runtime/src/b3_film_grain.cpp",
    "runtime/src/b3_debug.cpp",
    "runtime/src/b3_guest_fastpaths.cpp",
    "runtime/src/nvn/nvn_caps.cpp",
    "runtime/src/nvn/nvn_renderpass.cpp",
    "runtime/src/nvn/nvn_gpu_busy.cpp",
    "runtime/src/nvn/nvn_janitor.cpp",
    "runtime/src/nvn/nvn_trace.cpp",
    "runtime/src/nvn/nvn_device.cpp",
    "runtime/src/nvn/nvn_objects.cpp",
    "runtime/src/nvn/nvn_incarnation.cpp",
    "runtime/src/nvn/nvn_texture_layout.cpp",
    "runtime/src/nvn/nvn_program.cpp",
    "runtime/src/nvn/nvn_queue.cpp",
    "runtime/src/nvn/nvn_cmd.cpp",
    "runtime/src/nvn/nvn_cmd_replay.cpp",
    "runtime/src/nvn/nvn_state.cpp",
    "runtime/src/nvn/nvn_format.cpp",
    "runtime/src/nvn/nvn_enums.cpp",
    "runtime/src/nvn/nvn_sampler.cpp",
    "runtime/src/nvn/nvn_sampler_objects.cpp",
    "runtime/src/nvn/nvn_draw_state.cpp",
    "runtime/src/nvn/nvn_raster.cpp",
    "runtime/src/nvn/nvn_worker.cpp",
    "runtime/src/nvn/nvn_shaders.cpp",
    "runtime/src/nvn/nvn_spirv_reflect.cpp",
    "runtime/src/nvn/nvn_tiling.cpp",
    "runtime/src/nvn/nvn_vk.cpp",
    "runtime/src/nvn/nvn_gpu_pick.cpp",
    "runtime/src/nvn/nvn_image.cpp",
    "runtime/src/nvn/nvn_frames.cpp",
    "runtime/src/nvn/nvn_dedup.cpp",
    "runtime/src/nvn/nvn_kept.cpp",
    "runtime/src/nvn/nvn_written.cpp",
    "runtime/src/nvn/nvn_replay.cpp",
    "runtime/src/nvn/nvn_debug.cpp",
    "runtime/src/nvn/nvn_binds.cpp",
    "runtime/src/nvn/nvn_copy.cpp",
    "runtime/src/nvn/nvn_buffer_copy.cpp",
    "runtime/src/nvn/nvn_zcull.cpp",
    "runtime/src/nvn/nvn_indirect.cpp",
    "runtime/src/nvn/nvn_pipeline.cpp",
    "runtime/src/nvn/nvn_dummy.cpp",
    "runtime/src/nvn/nvn_stencil.cpp",
    "runtime/src/nvn/nvn_pipeline_cache.cpp",
    "runtime/src/nvn/nvn_upload.cpp",
    "runtime/src/nvn/nvn_tex_prep.cpp",
    "runtime/src/nvn/nvn_astc.cpp",
    "runtime/src/nvn/nvn_astc_bc7.cpp",
    "runtime/src/nvn/nvn_bc7_encode.cpp",
    "runtime/src/nvn/nvn_spirv_patch.cpp",
    "runtime/src/nvn/nvn_spirv_clip.cpp",
    "runtime/src/nvn/nvn_spirv_alpha.cpp",
    "runtime/src/nvn/nvn_ultrawide.cpp",
    "runtime/src/nvn/nvn_present.cpp",
    "runtime/src/nvn/nvn_frame_overlay.cpp",
    "runtime/src/nvn/nvn_bc.cpp",
    "runtime/src/nvn/nvn_draw.cpp",
    "runtime/src/nvn/nvn_sets.cpp",
    "runtime/src/nvn/nvn_clears.cpp",
    "runtime/src/nvn/nvn_mask_clear.cpp",
    "runtime/src/nvn/nvn_draw_trace.cpp",
    "runtime/src/vk_bridge.cpp",
    "runtime/src/vk_swapchain.cpp",
    "runtime/src/vk_gen.cpp",
    "runtime/src/vk_present.cpp",
    "runtime/src/code_preload.cpp",
    "runtime/src/settings_live.cpp",
)

PS5_CPP_SOURCES: tuple[str, ...] = (
    "ps5/platform_ps5.cpp",
    "ps5/vk_wsi_ps5.cpp",
    "ps5/memguard_ps5.cpp",
    "ps5/movie_ps5.cpp",
    "ps5/hud_menu_ps5.cpp",
    "ps5/framegen_ps5.cpp",
    "ps5/panel_blend_ps5.cpp",
)

PS5_C_SOURCES: tuple[str, ...] = (
    "ps5/port_mem_ps5.c",
    "ps5/port_display_ps5.c",
    "ps5/port_input_ps5.c",
    "ps5/port_audio_ps5.c",
)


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


def _write_if_changed(path: Path, text: str) -> None:
    if path.is_file():
        try:
            if path.read_text(encoding="utf-8") == text:
                return
        except OSError:
            pass
    path.write_text(text, encoding="utf-8")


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
    _write_if_changed(nx_dir / "runtime.h", patched)
    return inc_root


def build_cxx_flags(
    sdk_root: Path,
    stage_inc: Path,
    *,
    opt: str = "-Os",
    exceptions_rtti: bool = False,
    extra_defs: tuple[str, ...] = (),
) -> list[str]:
    flags = [
        str(sdk_root / "tools" / "bin" / "clang"),
        "-x", "c++",
        "-std=c++20",
        "-target", "x86_64-sie-ps5",
        "-fvisibility-nodllstorageclass=default",
        "-march=znver2",
        "-ffp-contract=off",
        "-fno-math-errno",
        "-isysroot", str(sdk_root / "kit" / "sdk"),
        "-I", str(sdk_root / "kit" / "sdk" / "target" / "include" / "c++" / "v1"),
        "-I", str(sdk_root / "kit" / "sdk" / "target" / "include"),
        "-I", str(stage_inc),
        "-I", str(PROJECT_ROOT / "ps5"),
        "-I", str(PROJECT_ROOT / "ps5" / "include"),
        "-I", str(UPSTREAM_ROOT / "runtime" / "include"),
        "-I", str(UPSTREAM_ROOT / "runtime" / "src"),
        "-I", str(UPSTREAM_ROOT / "runtime" / "src" / "nvn"),
        "-I", str(UPSTREAM_ROOT / "games" / "bayonetta3"),
        "-D__PROSPERO__",
        "-DNX_BAYONETTA3=1",
        "-DNX_BASE=0x0000002400000000ULL",
        "-DPORT_SLUG=\"bayo3\"",
        "-DPORT_DATA_SLUG=\"bayo3-ps5\"",
        "-DPORT_TITLE_ID=\"PPSA99204\"",
        "-DNDEBUG",
        "-ffunction-sections",
        "-fdata-sections",
        "-Wno-unused-label",
        "-Wno-unused-value",
        "-Wno-parentheses-equality",
        "-Wno-unused-variable",
        "-Wno-unused-but-set-variable",
        "-Wno-constant-logical-operand",
        "-Wno-unused-function",
        opt,
    ]
    if exceptions_rtti:
        flags += [
            "-fexceptions",
            "-frtti",
            "-femulated-tls",
            "-include",
            str(PROJECT_ROOT / "ps5" / "bayo3_ps5_compat.h"),
        ]
    else:
        flags += [
            "-fno-exceptions",
            "-fno-rtti",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            "-fvisibility=hidden",
        ]
    flags.extend(extra_defs)
    return flags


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
    built: list[Path] = []
    base_cmd = build_cxx_flags(sdk_root, stage_inc, opt="-O2", exceptions_rtti=False)
    for rel in PS5_CPP_SOURCES:
        src = PROJECT_ROOT / rel
        obj = obj_dir / f"{src.stem}.o"
        subprocess.run(base_cmd + ["-c", str(src), "-o", str(obj)], check=True)
        built.append(obj)
    return built


def _ninja_escape(p: Path | str) -> str:
    return str(p).replace("$", "$$").replace(" ", "$ ").replace(":", "$:")


def _shell_quote_flags(flags: list[str]) -> str:
    out = []
    for f in flags:
        if any(c in f for c in (' ', '"', "'", '(', ')', '$')):
            out.append("'" + f.replace("'", "'\"'\"'") + "'")
        else:
            out.append(f)
    return " ".join(out)


def generate_ninja_build(
    sdk_root: Path,
    work_root: Path,
    gen_root: Path | None,
    *,
    runtime_only: bool = False,
) -> tuple[Path, list[Path]]:
    """Generate a parallel Ninja build file for runtime + PS5 bridge + lifted Bayonetta 3 modules."""
    stage_inc = stage_ps5_headers(work_root)
    kit = sdk_root / "kit"
    info = json.loads((kit / "kit.json").read_text(encoding="utf-8"))
    obj_root = work_root / "obj"
    obj_root.mkdir(parents=True, exist_ok=True)

    def place(s: str) -> str:
        return s.replace("{kit}", str(kit)).replace("{KIT}", str(kit)).replace("{SDK}", str(kit / "sdk"))

    rt_flags = build_cxx_flags(
        sdk_root,
        stage_inc,
        opt="-O2",
        exceptions_rtti=True,
        extra_defs=("-DBAYO3_PS5_FULL_MAIN=1", "-DNX_MOVIE_VTABLE=1"),
    )
    gen_flags = build_cxx_flags(sdk_root, stage_inc, opt="-O2", exceptions_rtti=False)
    gen_eh_flags = [
        f for f in gen_flags
        if f not in ("-fno-exceptions", "-fno-asynchronous-unwind-tables", "-fno-unwind-tables")
    ] + ["-fexceptions"]
    c_flags = (
        [str(sdk_root / "tools" / "bin" / "clang")]
        + [place(f) for f in info["target_flags"]]
        + [
            "-march=znver2",
            "-ffp-contract=off",
            "-O2",
            "-ffunction-sections",
            "-fdata-sections",
            "-D__PROSPERO__",
            "-DPORT_SLUG=\"bayo3\"",
            "-DPORT_TITLE=\"Bayonetta 3\"",
            "-DPORT_TITLE_ID=\"PPSA99204\"",
            "-DPORT_DATA_SLUG=\"bayo3-ps5\"",
            "-DPORT_INI_NAME=\"bayo3.ini\"",
            "-DPORT_ENV_PREFIX=\"BAYO3\"",
            f"-I{PROJECT_ROOT / 'ps5'}",
            "-isystem",
            str(stage_inc),
        ]
    )

    lines: list[str] = [
        "ninja_required_version = 1.8",
        "",
        "rule cxx_rt",
        f"  command = {_shell_quote_flags(rt_flags)} -c $in -o $out",
        "  description = CXX(RT) $out",
        "",
        "rule cxx_gen",
        f"  command = {_shell_quote_flags(gen_flags)} -c $in -o $out",
        "  description = CXX(GEN) $out",
        "",
        "rule cxx_gen_eh",
        f"  command = {_shell_quote_flags(gen_eh_flags)} -c $in -o $out",
        "  description = CXX(GEN+EH) $out",
        "",
        "rule cc_ps5",
        f"  command = {_shell_quote_flags(c_flags)} -c $in -o $out",
        "  description = CC(PS5) $out",
        "",
    ]

    stage_src = work_root / "ps5_stage_src"
    stage_src.mkdir(parents=True, exist_ok=True)
    opus_src = UPSTREAM_ROOT / "runtime/src/svc_opus.cpp"
    opus_text = opus_src.read_text(encoding="utf-8")
    ps5_opus_externs = """#if defined(__PROSPERO__)
extern "C" {
int opus_decoder_get_size(int channels);
int opus_decoder_init(void* st, int32_t Fs, int channels);
int opus_decode(void* st, const unsigned char* data, int32_t len, int16_t* pcm, int frame_size, int decode_fec);
int opus_packet_get_nb_samples(const unsigned char* packet, int32_t len, int32_t Fs);
int opus_decoder_ctl(void* st, int request, ...);
const char* opus_get_version_string(void);
}
#endif
namespace nx {"""
    ps5_opus_branch = """#elif defined(__PROSPERO__)
        auto symbol = [&](const char* name) -> void* {
            if (std::strcmp(name, "opus_decoder_get_size") == 0)
                return reinterpret_cast<void*>(&opus_decoder_get_size);
            if (std::strcmp(name, "opus_decoder_init") == 0)
                return reinterpret_cast<void*>(&opus_decoder_init);
            if (std::strcmp(name, "opus_decode") == 0)
                return reinterpret_cast<void*>(&opus_decode);
            if (std::strcmp(name, "opus_packet_get_nb_samples") == 0)
                return reinterpret_cast<void*>(&opus_packet_get_nb_samples);
            if (std::strcmp(name, "opus_decoder_ctl") == 0)
                return reinterpret_cast<void*>(&opus_decoder_ctl);
            if (std::strcmp(name, "opus_get_version_string") == 0)
                return reinterpret_cast<void*>(&opus_get_version_string);
            return nullptr;
        };
#elif defined(__linux__) || defined(__APPLE__)"""
    opus_marker = "#elif defined(__linux__) || defined(__APPLE__)\n        // The host's own libopus"
    staged_opus = stage_src / "svc_opus.cpp"
    opus_patched = opus_text.replace("namespace nx {", ps5_opus_externs, 1).replace(
        opus_marker,
        ps5_opus_branch.replace(
            "#elif defined(__linux__) || defined(__APPLE__)", opus_marker, 1
        ),
        1,
    )
    _write_if_changed(staged_opus, opus_patched)

    # Stage PS5 x86-64 System V cooperative fiber switcher into ps5_stage_src/hle_fiber.cpp (non-mutating)
    fiber_src = UPSTREAM_ROOT / "runtime/src/hle_fiber.cpp"
    fiber_text = fiber_src.read_text(encoding="utf-8")
    ps5_fiber_define = """#if (defined(__APPLE__) || defined(__ANDROID__)) && defined(__aarch64__)
#define NX_FIBER_OWN_SWITCH 1
#elif defined(__PROSPERO__) && defined(__x86_64__)
#define NX_FIBER_OWN_SWITCH 1
#define NX_FIBER_PS5_X64 1
#endif"""
    ps5_fiber_asm = """#if defined(NX_FIBER_PS5_X64)
namespace nx {
struct HostCtx {
    uint64_t rbx, rbp, r12, r13, r14, r15;
    uint64_t rsp, rip;
};
static_assert(sizeof(HostCtx) == 64, "nx_host_switch x86-64 layout");
} // namespace nx
extern "C" void nx_host_switch(nx::HostCtx* from, nx::HostCtx* to);
extern "C" void nx_host_bootstrap();
extern "C" void nx_fiber_enter(void* context);
__asm__(
    ".text\\n"
    ".p2align 4\\n"
    ".globl nx_host_switch\\n"
    "nx_host_switch:\\n"
    "  movq %rbx,  0(%rdi)\\n"
    "  movq %rbp,  8(%rdi)\\n"
    "  movq %r12, 16(%rdi)\\n"
    "  movq %r13, 24(%rdi)\\n"
    "  movq %r14, 32(%rdi)\\n"
    "  movq %r15, 40(%rdi)\\n"
    "  leaq 8(%rsp), %rax\\n"
    "  movq %rax, 48(%rdi)\\n"
    "  movq (%rsp), %rax\\n"
    "  movq %rax, 56(%rdi)\\n"
    "  movq  0(%rsi), %rbx\\n"
    "  movq  8(%rsi), %rbp\\n"
    "  movq 16(%rsi), %r12\\n"
    "  movq 24(%rsi), %r13\\n"
    "  movq 32(%rsi), %r14\\n"
    "  movq 40(%rsi), %r15\\n"
    "  movq 48(%rsi), %rsp\\n"
    "  jmp *56(%rsi)\\n"
    ".globl nx_host_bootstrap\\n"
    "nx_host_bootstrap:\\n"
    "  andq $-16, %rsp\\n"
    "  movq %r12, %rdi\\n"
    "  call nx_fiber_enter\\n"
    "  ud2\\n");
#elif defined(NX_FIBER_OWN_SWITCH)"""
    fiber_text = fiber_text.replace(
        "#if (defined(__APPLE__) || defined(__ANDROID__)) && defined(__aarch64__)\n#define NX_FIBER_OWN_SWITCH 1\n#endif",
        ps5_fiber_define,
        1,
    )
    fiber_text = fiber_text.replace("#if defined(NX_FIBER_OWN_SWITCH)", ps5_fiber_asm, 1)
    fiber_text = fiber_text.replace(
        "    long page = sysconf(_SC_PAGESIZE);",
        "#if defined(NX_FIBER_PS5_X64)\n"
        "    fiber.allocation_size = kHostStackSize;\n"
        "    if (posix_memalign(&fiber.allocation, 0x4000, kHostStackSize) != 0 || !fiber.allocation)\n"
        "        fatal(\"Fiber: PS5 host stack alloc failed (%d)\", errno);\n"
        "    auto* stack = static_cast<char*>(fiber.allocation);\n"
        "    std::memset(&fiber.host, 0, sizeof(fiber.host));\n"
        "    fiber.host.rsp = (reinterpret_cast<uint64_t>(stack) + kHostStackSize) & ~uint64_t(15);\n"
        "    fiber.host.rip = reinterpret_cast<uint64_t>(&nx_host_bootstrap);\n"
        "    fiber.host.r12 = reinterpret_cast<uint64_t>(&fiber);\n"
        "#else\n"
        "    long page = sysconf(_SC_PAGESIZE);",
        1,
    )
    fiber_text = fiber_text.replace(
        "    fiber.owner = std::this_thread::get_id();",
        "#endif\n    fiber.owner = std::this_thread::get_id();",
        1,
    )
    fiber_text = fiber_text.replace(
        "munmap(fiber.allocation, fiber.allocation_size);",
        "#if defined(NX_FIBER_PS5_X64)\n        free(fiber.allocation);\n#else\n        munmap(fiber.allocation, fiber.allocation_size);\n#endif",
    )
    staged_fiber = stage_src / "hle_fiber.cpp"
    _write_if_changed(staged_fiber, fiber_text)

    # Stage PS5-optimized nvn_copy_behind.h (read snapshot from cached guest RAM s.from instead of GPU ring s.to!)
    # and nvn_vk.cpp (position HUD top-left when menu is closed, centered when menu is open) without mutating upstream.
    stage_nvn = stage_src / "nvn"
    stage_nvn.mkdir(parents=True, exist_ok=True)
    cb_hdr = (UPSTREAM_ROOT / "runtime/src/nvn/nvn_copy_behind.h").read_text(encoding="utf-8")
    cb_hdr_patched = cb_hdr.replace(
        "if (s.snapshot) std::memcpy(s.snapshot, s.to, size_t(s.bytes));",
        "if (s.snapshot) std::memcpy(s.snapshot, s.from, size_t(s.bytes));",
        1,
    )
    _write_if_changed(stage_nvn / "nvn_copy_behind.h", cb_hdr_patched)

    staged_nvn_map: dict[str, Path] = {}
    for cb_user in (
        "runtime/src/nvn/nvn_dedup.cpp",
        "runtime/src/nvn/nvn_draw_state.cpp",
        "runtime/src/nvn/nvn_frames.cpp",
        "runtime/src/nvn/nvn_replay.cpp",
        "runtime/src/nvn/nvn_upload.cpp",
        "runtime/src/nvn/nvn_written.cpp",
    ):
        dst = stage_nvn / Path(cb_user).name
        raw_text = (UPSTREAM_ROOT / cb_user).read_text(encoding="utf-8")
        _write_if_changed(dst, raw_text)
        staged_nvn_map[cb_user] = dst

    nvn_vk_src = (UPSTREAM_ROOT / "runtime/src/nvn/nvn_vk.cpp").read_text(encoding="utf-8")
    nvn_vk_patched = nvn_vk_src.replace(
        "#if defined(__linux__) && !defined(__ANDROID__)\n"
        "    // RADV decodes ASTC on the GPU when asked",
        "#if (defined(__linux__) && !defined(__ANDROID__)) || defined(__PROSPERO__)\n"
        "    // RADV decodes ASTC on the GPU when asked",
        1,
    )
    nvn_vk_patched = nvn_vk_patched.replace(
        "        ci.usage = VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;",
        "        ci.usage = VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_SAMPLED_BIT;",
        1,
    )
    nvn_vk_patched = nvn_vk_patched.replace(
        "    transition(cb, g_panel, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);\n"
        "    transition(cb, dst, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);\n"
        "    const float scale = std::min({1.0f, float(g_sc_extent.width) * 0.94f / float(w), float(g_sc_extent.height) * 0.94f / float(h)});\n"
        "    const int32_t bw = int32_t(float(w) * scale), bh = int32_t(float(h) * scale);\n"
        "    const int32_t x = (int32_t(g_sc_extent.width) - bw) / 2, y = (int32_t(g_sc_extent.height) - bh) / 2;\n"
        "    VkImageBlit blit{};\n"
        "    blit.srcSubresource = blit.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};\n"
        "    blit.srcOffsets[1] = {int32_t(w), int32_t(h), 1};\n"
        "    blit.dstOffsets[0] = {x, y, 0}, blit.dstOffsets[1] = {x + bw, y + bh, 1};\n"
        "    p_vkCmdBlitImage(cb, g_panel.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, dst.image,\n"
        "                     VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &blit, VK_FILTER_LINEAR);\n"
        "    transition(cb, dst, VK_IMAGE_LAYOUT_PRESENT_SRC_KHR);",
        "    transition(cb, g_panel, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);\n"
        "    const float scale = std::min({1.0f, float(g_sc_extent.width) * 0.94f / float(w), float(g_sc_extent.height) * 0.94f / float(h)});\n"
        "    const int32_t bw = int32_t(float(w) * scale), bh = int32_t(float(h) * scale);\n"
        "    const int32_t x = plat::settings_panel_open() ? (int32_t(g_sc_extent.width) - bw) / 2 : 28;\n"
        "    const int32_t y = plat::settings_panel_open() ? (int32_t(g_sc_extent.height) - bh) / 2 : 24;\n"
        "    bool blended = false;\n"
        "#if defined(__PROSPERO__)\n"
        "    blended = ps5_panel_alpha_blend(g_device, cb, dst.image, g_sc_format, g_sc_extent,\n"
        "                                    g_panel.image, g_panel.format, g_panel.width, g_panel.height, x, y, bw, bh);\n"
        "#endif\n"
        "    if (!blended) {\n"
        "        transition(cb, dst, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);\n"
        "        VkImageBlit blit{};\n"
        "        blit.srcSubresource = blit.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};\n"
        "        blit.srcOffsets[1] = {int32_t(w), int32_t(h), 1};\n"
        "        blit.dstOffsets[0] = {x, y, 0}, blit.dstOffsets[1] = {x + bw, y + bh, 1};\n"
        "        p_vkCmdBlitImage(cb, g_panel.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, dst.image,\n"
        "                         VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &blit, VK_FILTER_LINEAR);\n"
        "        transition(cb, dst, VK_IMAGE_LAYOUT_PRESENT_SRC_KHR);\n"
        "    }",
        1,
    )
    fg_decl = (
        "#if defined(__PROSPERO__)\n"
        "void ps5_framegen_reset();\n"
        "void ps5_framegen_maybe_present_mid(VkPhysicalDevice phys, VkDevice dev, VkQueue queue, uint32_t qfam,\n"
        "                                    VkSwapchainKHR swapchain, const std::vector<VkImage> &sc_images,\n"
        "                                    VkExtent2D sc_extent, VkImage src_img, uint32_t src_w, uint32_t src_h,\n"
        "                                    VkImageLayout src_layout, const int32_t *crop);\n"
        "bool ps5_panel_alpha_blend(VkDevice dev, VkCommandBuffer cb, VkImage dst_img, VkFormat sc_fmt, VkExtent2D sc_ext,\n"
        "                           VkImage panel_img, VkFormat panel_fmt, uint32_t panel_w, uint32_t panel_h,\n"
        "                           int32_t x, int32_t y, int32_t bw, int32_t bh);\n"
        "#endif\n"
    )
    nvn_vk_patched = nvn_vk_patched.replace(
        "    const uint64_t t_queue = plat::monotonic_ns();\n"
        "    r = p_vkQueuePresentKHR(g_queue, &pi);\n",
        "#if defined(__PROSPERO__)\n"
        "    ps5_framegen_maybe_present_mid(g_physical, g_device, g_queue, g_family, g_swapchain,\n"
        "                                   g_sc_images, g_sc_extent, dst.image, g_sc_extent.width,\n"
        "                                   g_sc_extent.height, VK_IMAGE_LAYOUT_PRESENT_SRC_KHR, nullptr);\n"
        "#endif\n"
        "    const uint64_t t_queue = plat::monotonic_ns();\n"
        "    r = p_vkQueuePresentKHR(g_queue, &pi);\n",
        1,
    )
    nvn_vk_patched = nvn_vk_patched.replace(
        "namespace nx::nvn {\n",
        "namespace nx::nvn {\n" + fg_decl,
        1,
    )
    staged_nvn_vk = stage_nvn / "nvn_vk.cpp"
    _write_if_changed(staged_nvn_vk, nvn_vk_patched)
    staged_nvn_map["runtime/src/nvn/nvn_vk.cpp"] = staged_nvn_vk

    # Stage PS5-optimized nvn_caps.cpp: prefer DEVICE_LOCAL | HOST_VISIBLE | HOST_COHERENT (type 3 DVC/h1 UMA)
    # over slow heap-0 GTT (type 2/5 ~0.10 GB/s) on PS5 RADV!
    nvn_caps_src = (UPSTREAM_ROOT / "runtime/src/nvn/nvn_caps.cpp").read_text(encoding="utf-8")
    nvn_caps_patched = nvn_caps_src.replace(
        "    const VkMemoryPropertyFlags plain = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;",
        "    const VkMemoryPropertyFlags plain = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;\n"
        "#if defined(__PROSPERO__)\n"
        "    {\n"
        "        const VkMemoryPropertyFlags uma = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT | plain;\n"
        "        VkPhysicalDeviceMemoryProperties mp{};\n"
        "        p_vkGetPhysicalDeviceMemoryProperties(vk_physical(), &mp);\n"
        "        for (uint32_t k = 0; k < mp.memoryTypeCount; k++)\n"
        "            if ((bits >> k & 1) && (mp.memoryTypes[k].propertyFlags & uma) == uma) {\n"
        "                static bool said_uma = false;\n"
        "                if (!said_uma) said_uma = true, log(\"nvn/vk: uploads in PS5 UMA device-local coherent memory (type %u)\", k);\n"
        "                return k;\n"
        "            }\n"
        "    }\n"
        "#endif",
        1,
    )
    staged_nvn_caps = stage_nvn / "nvn_caps.cpp"
    _write_if_changed(staged_nvn_caps, nvn_caps_patched)
    staged_nvn_map["runtime/src/nvn/nvn_caps.cpp"] = staged_nvn_caps

    # Stage PS5-native movie.cpp: route cutscene decoding through ps5/movie_ps5.cpp (libavcodec.a VP9/VP8)
    # using the clean movie_android::probe/open/Stream NV12 contract instead of POSIX fork(ffmpeg).
    movie_src = (UPSTREAM_ROOT / "runtime/src/movie.cpp").read_text(encoding="utf-8")
    movie_patched = movie_src.replace("defined(__ANDROID__)", "(defined(__ANDROID__) || defined(__PROSPERO__))")
    staged_movie = stage_src / "movie.cpp"
    _write_if_changed(staged_movie, movie_patched)

    all_objs: list[Path] = []
    for rel in UPSTREAM_RUNTIME_SOURCES:
        if rel == "runtime/src/svc_opus.cpp":
            src = staged_opus
        elif rel == "runtime/src/hle_fiber.cpp":
            src = staged_fiber
        elif rel == "runtime/src/movie.cpp":
            src = staged_movie
        elif rel in staged_nvn_map:
            src = staged_nvn_map[rel]
        else:
            src = UPSTREAM_ROOT / rel
        obj = obj_root / "rt" / (rel.replace("/", "_") + ".o")
        obj.parent.mkdir(parents=True, exist_ok=True)
        lines.append(f"build {_ninja_escape(obj)}: cxx_rt {_ninja_escape(src)}")
        all_objs.append(obj)

    for rel in PS5_CPP_SOURCES:
        src = PROJECT_ROOT / rel
        obj = obj_root / "ps5" / f"{src.stem}.o"
        obj.parent.mkdir(parents=True, exist_ok=True)
        lines.append(f"build {_ninja_escape(obj)}: cxx_rt {_ninja_escape(src)}")
        all_objs.append(obj)

    for rel in PS5_C_SOURCES:
        src = PROJECT_ROOT / rel
        obj = obj_root / "ps5" / f"{src.stem}.o"
        obj.parent.mkdir(parents=True, exist_ok=True)
        lines.append(f"build {_ninja_escape(obj)}: cc_ps5 {_ninja_escape(src)}")
        all_objs.append(obj)

    if not runtime_only and gen_root is not None:
        gen_dir = gen_root / "gen" if (gen_root / "gen").is_dir() else gen_root
        for mod in ("main", "subsdk0", "sdk"):
            mod_dir = gen_dir / mod
            if not mod_dir.is_dir():
                raise FileNotFoundError(f"Missing generated module directory: {mod_dir}")
            for src in sorted(mod_dir.glob("*.cpp")):
                obj = obj_root / "gen" / mod / f"{src.stem}.o"
                obj.parent.mkdir(parents=True, exist_ok=True)
                raw = src.read_bytes()
                rule = "cxx_gen_eh" if (b"try {" in raw or b"throw;" in raw) else "cxx_gen"
                lines.append(f"build {_ninja_escape(obj)}: {rule} {_ninja_escape(src)}")
                all_objs.append(obj)

    ninja_path = work_root / "build.ninja"
    ninja_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ninja_path, all_objs


def link_and_sign_fself(sdk_root: Path, work_root: Path, objs: list[Path], out_dir: Path) -> Path:
    """Link all PS5 objects + libc++ + RADV into signed eboot.bin and verify with ps5-native-tool."""
    kit = sdk_root / "kit"
    tools_bin = sdk_root / "tools" / "bin"
    lld = str(tools_bin / "ld.lld")
    nm = str(tools_bin / "llvm-nm")
    native_tool = str(tools_bin / "ps5-native-tool")
    info = json.loads((kit / "kit.json").read_text(encoding="utf-8"))
    lk = info["link"]
    sdk_lib = kit / "sdk" / "target" / "lib"

    def place(s: str) -> str:
        return s.replace("{kit}", str(kit)).replace("{KIT}", str(kit)).replace("{SDK}", str(kit / "sdk"))

    stubs = [str(kit / "lib" / "stubs" / n) for n in ("libSceAgc.so", "libSceAgcDriver.so")]
    elf = work_root / "bayo3-llvm-pie.elf"
    link_map = work_root / "bayo3.map"
    linker_script = PROJECT_ROOT / "ps5" / "ps5-port.ld"

    cpp_libs = [
        str(kit / "lib" / "libavcodec.a"),
        str(kit / "lib" / "libdav1d.a"),
        str(kit / "lib" / "libavutil.a"),
        str(sdk_lib / "libc++.a"),
        str(sdk_lib / "libc++abi.a"),
        str(kit / "lib" / "libclang_rt.builtins-x86_64.a"),
    ]
    opus_objs = sorted(str(p) for p in (kit / "obj").glob("opus_*.o"))

    app_syms_map = work_root / "bayo3_app_symbols.map"
    app_syms_map.write_text("{\n    local:\n        _Zn*;\n        _Zd*;\n        isatty;\n};\n", encoding="utf-8")

    link_args = (
        [
            "-m", "elf_x86_64",
            "-pie",
            "--eh-frame-hdr",
            "-z", "max-page-size=0x4000",
            "-mllvm", "-emulated-tls",
            "-T", str(linker_script),
            "-L", str(kit / "link" / "native"),
        ]
        + [place(a) for a in lk["flags"]]
        + [
            "--version-script", str(app_syms_map),
            "--defsym=isatty=bayo3_ps5_isatty_stub",
            "--exclude-libs=ALL",
            "--gc-sections",
            "-e", "_start",
            f"-Map={link_map}",
            "-o", str(elf),
            str(kit / "obj" / "app_crt.o"),
            *[str(o) for o in objs],
            *opus_objs,
        ]
        + cpp_libs
        + stubs
        + [place(a) for a in lk["inputs"]]
        + ["--as-needed"]
        + sorted(str(sdk_lib / f) for f in os.listdir(sdk_lib) if f.endswith(".so"))
        + ["--hash-style=gnu"]
    )

    def _rsp_quote(a: str) -> str:
        return f'"{a}"' if " " in a else a

    rsp_path = work_root / "link.rsp"
    rsp_path.write_text("\n".join(_rsp_quote(a) for a in link_args) + "\n", encoding="utf-8")
    subprocess.run([lld, f"@{rsp_path}"], check=True)

    exported = set((kit / "link" / "exported.txt").read_text(encoding="utf-8").split())

    def undefined(kinds: tuple[str, ...]) -> list[str]:
        res = subprocess.run([nm, "-D", "--undefined-only", str(elf)], check=True, capture_output=True, text=True)
        syms: set[str] = set()
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] in kinds:
                syms.add(parts[1].split("@")[0])
        return sorted(syms)

    weak_unexported = [s for s in undefined(("w", "v")) if s not in exported]
    if weak_unexported:
        rsp_path.write_text(
            "\n".join(_rsp_quote(a) for a in (link_args + [f"--defsym={s}=0" for s in weak_unexported])) + "\n",
            encoding="utf-8",
        )
        subprocess.run([lld, f"@{rsp_path}"], check=True)

    unresolved = [s for s in undefined(("U",)) if s not in exported]
    if unresolved:
        raise RuntimeError("Unresolved dynamic imports not in PS5 exported.txt:\n  " + "\n  ".join(unresolved[:30]))

    out_dir.mkdir(parents=True, exist_ok=True)
    eboot_elf = work_root / "eboot.elf.new"
    eboot_bin = out_dir / "eboot.bin"
    subprocess.run(
        [
            native_tool, "link",
            "--in", str(elf),
            "--out", str(eboot_elf),
            "--stub-dir", str(sdk_lib),
            "--stub", str(kit / "lib" / "stubs" / "libSceAgc.so"),
            "--stub", str(kit / "lib" / "stubs" / "libSceAgcDriver.so"),
            "--module-sdk", "0x02000009",
            "--companion-sdk", "0x08050001",
            "--file-name", "eboot.elf",
        ],
        check=True,
    )
    subprocess.run(
        [
            native_tool, "self", "--sign",
            "--in", str(eboot_elf),
            "--out", str(eboot_bin),
            "--magic", "0x1D3D154F",
        ],
        check=True,
    )
    subprocess.run([native_tool, "self", "--inspect", "--file", str(eboot_bin)], check=True)
    return eboot_bin


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build Bayonetta 3 PS5 (PPSA99204) FSELF from decrypted v1.2.0 dump.")
    ap.add_argument("--game-dir", type=Path, help="Path to decrypted Bayonetta 3 v1.2.0 dump (exefs/ + romfs/)")
    ap.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "out" / "PPSA99204", help="Output PS5 title directory")
    ap.add_argument("--sdk-src", type=Path, help="Path to ps5-kit SDK root")
    ap.add_argument("--check-toolchain", action="store_true", help="Verify PS5 C++20 cross-compilation of ps5/*.cpp bridge only")
    ap.add_argument("--runtime-only", action="store_true", help="Compile all upstream runtime + PS5 C++20 objects via Ninja without lifting/linking game modules")
    ap.add_argument("--skip-lift", action="store_true", help="Reuse existing <out-dir>/.work/bayo3_gen generated C++20 tree")
    ap.add_argument("--jobs", "-j", type=int, default=os.cpu_count() or 8, help="Parallel Ninja compile jobs")
    ap.add_argument("--smoke", action="store_true", help="Build Phase 0 Smoke FSELF (PPSA99204)")
    args = ap.parse_args(argv)

    if args.smoke:
        return subprocess.call([sys.executable, str(PROJECT_ROOT / "scripts" / "build_smoke_ps5.py")])

    sdk = resolve_ps5_sdk(args.sdk_src)
    out_dir = args.out_dir.expanduser().resolve()
    work_root = out_dir / ".work"
    work_root.mkdir(parents=True, exist_ok=True)

    if args.check_toolchain:
        objs = verify_ps5_cpp_bridge(sdk, work_root)
        print(f"[bayo3-ps5] Verified PS5 C++20 bridge ({len(objs)} objects compiled for x86_64-sie-ps5)")
        shutil.rmtree(work_root, ignore_errors=True)
        return 0

    if args.runtime_only:
        ninja_file, objs = generate_ninja_build(sdk, work_root, None, runtime_only=True)
        print(f"[bayo3-ps5] Compiling {len(objs)} runtime + PS5 objects via Ninja (-j {args.jobs})...")
        subprocess.run(["ninja", "-f", str(ninja_file), "-j", str(args.jobs)], check=True)
        print(f"[bayo3-ps5] ALL {len(objs)} runtime + PS5 objects compiled cleanly for x86_64-sie-ps5!")
        return 0

    gen_root = work_root / "bayo3_gen"
    if not args.skip_lift:
        if not args.game_dir:
            print("ERROR: --game-dir is required unless --skip-lift / --runtime-only / --smoke is passed.", file=sys.stderr)
            return 2
        audit_rc = subprocess.call(
            [sys.executable, str(PROJECT_ROOT / "scripts" / "bayo3_preflight_audit.py"), str(args.game_dir)]
        )
        if audit_rc != 0:
            return audit_rc

        prep_script = UPSTREAM_ROOT / "tools" / "prepare_bayonetta3.py"
        game_dir = args.game_dir.expanduser().resolve()
        prep_cmd = [
            sys.executable,
            str(prep_script),
            "--generate",
            "--exefs", str(game_dir / "exefs"),
            "--romfs", str(game_dir / "romfs"),
            "--output", str(gen_root),
        ]
        print(f"[bayo3-ps5] Running AArch64->C++20 static lifter: {' '.join(prep_cmd)}")
        rc = subprocess.call(prep_cmd, env=clean_env_for_upstream())
        if rc != 0:
            return rc

    ninja_file, objs = generate_ninja_build(sdk, work_root, gen_root, runtime_only=False)
    print(f"[bayo3-ps5] Compiling {len(objs)} PS5 C++20/C objects via Ninja (-j {args.jobs})...")
    subprocess.run(["ninja", "-f", str(ninja_file), "-j", str(args.jobs)], check=True)

    eboot = link_and_sign_fself(sdk, work_root, objs, out_dir)
    print(f"[bayo3-ps5] SUCCESS: Signed Bayonetta 3 PS5 FSELF -> {eboot} ({eboot.stat().st_size / (1 << 20):.2f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
