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
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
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


def available_ram_bytes() -> int:
    """Return live available RAM in bytes from Linux /proc/meminfo (fallback: 8 GiB)."""
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii", errors="ignore").splitlines():
            if line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1]) * 1024
    except OSError:
        pass
    return 8 * (1024**3)


def default_jobs(budget_mib: int = 768, reserve_mib: int = 1024) -> int:
    """Compute RAM-safe parallel clang worker count from live MemAvailable (Rule 12c)."""
    nproc = os.cpu_count() or 4
    avail_mib = available_ram_bytes() // (1024 * 1024)
    usable_mib = max(budget_mib, avail_mib - reserve_mib)
    return min(nproc, max(1, usable_mib // max(1, budget_mib)))


def resolve_ps5_sdk(cli_sdk: Path | None = None) -> Path:
    candidates = [
        cli_sdk,
        Path(os.environ["BAYO3_PS5_SDK_SRC"]) if os.environ.get("BAYO3_PS5_SDK_SRC") else None,
        Path(os.environ["PS5_SDK_SRC"]) if os.environ.get("PS5_SDK_SRC") else None,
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

    # Prefer bundled Khronos Vulkan-Headers (v1.4.363) so cross-compilation never breaks on
    # older host OS (e.g. Ubuntu 24.04 = 1.3.275) or WSL2 rootfs Vulkan headers (Issue #1).
    # Never expose host /usr/include directly to x86_64-sie-ps5!
    vk_bases: list[Path] = [PROJECT_ROOT / "third_party" / "vulkan-headers" / "include"]
    for env_key in ("BAYO3_VULKAN_INCLUDE_DIR", "PS5_VULKAN_INCLUDE_DIR"):
        env_dir = os.environ.get(env_key, "").strip()
        if env_dir:
            vk_bases.append(Path(env_dir).expanduser())
    vk_bases.extend([Path("/usr/local/include"), Path("/usr/include")])

    for name in ("vulkan", "vk_video"):
        sys_dir = next((base / name for base in vk_bases if (base / name).is_dir()), None)
        if sys_dir is not None:
            dst_dir = inc_root / name
            if dst_dir.is_symlink():
                dst_dir.unlink()
            elif dst_dir.is_dir():
                shutil.rmtree(dst_dir)
            try:
                dst_dir.symlink_to(sys_dir)
            except OSError:
                shutil.copytree(sys_dir, dst_dir)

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
    rt_hot_flags = build_cxx_flags(
        sdk_root,
        stage_inc,
        opt="-O3",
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
        "rule cxx_rt_hot",
        f"  command = {_shell_quote_flags(rt_hot_flags)} -c $in -o $out",
        "  description = CXX(RT-HOT) $out",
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

    # Stage PS5-patched NVN headers & sources into ps5_stage_src/nvn/ without mutating third_party/upstream/.
    stage_nvn = stage_src / "nvn"
    stage_nvn.mkdir(parents=True, exist_ok=True)
    upstream_nvn = UPSTREAM_ROOT / "runtime/src/nvn"
    for hdr_path in sorted(list(upstream_nvn.glob("*.h")) + list(upstream_nvn.glob("*.inc"))):
        raw_hdr = hdr_path.read_text(encoding="utf-8")
        if hdr_path.name == "nvn.h":
            m_trep = "inline thread_local ReplayThread t_replay;"
            m_tl = "        thread_local Slot table[4096];"
            m_get_end = "    e = {guest, gen, mark, p};\n    return p;\n}"
            m_pool = "MemoryPool* pool_at_gpu(uint64_t gpu, uint64_t* offset);"
            for m in (m_trep, m_tl, m_get_end, m_pool):
                if m not in raw_hdr:
                    raise RuntimeError(f"Expected marker {m!r} not found in nvn.h")
            raw_hdr = raw_hdr.replace(
                m_trep,
                "inline thread_local ReplayThread t_replay;\n"
                "inline ReplayThread g_ps5_replay_thread{};  /* Single active replay under gpu_lock() */",
                1,
            )
            raw_hdr = raw_hdr.replace(
                m_tl,
                "#if defined(__PROSPERO__)\n"
                "        /* Guarded by ReplayScope + gpu_lock() (single replay thread): skip __emutls_get_address */\n"
                "        static Slot table[4096];\n"
                "#else\n"
                "        thread_local Slot table[4096];\n"
                "#endif",
                1,
            )
            get_replay_fn = (
                "    e = {guest, gen, mark, p};\n"
                "    return p;\n"
                "}\n\n"
                "/* Separate ODR-safe replay-only lookup: eliminates all __emutls_get_address calls under gpu_lock(). */\n"
                "template <typename T>\n"
                "T* get_replay(uint64_t guest) {\n"
                "#if defined(__PROSPERO__)\n"
                "    const ReplayThread& rt = g_ps5_replay_thread;\n"
                "    if (uint64_t serial = rt.serial; serial && rt.mark && resolve_cache_on()) {\n"
                "        struct Slot { uint64_t guest = 0, serial = 0; T* object = nullptr; };\n"
                "        static Slot table[4096];\n"
                "        static const bool wide = micro_resolve();\n"
                "        Slot& s = wide ? table[(((guest >> 4) * 0x9E3779B97F4A7C15ull) >> 52) & 4095]\n"
                "                       : table[((guest >> 4) ^ (guest >> 14)) & 1023];\n"
                "        if (s.serial == serial && s.guest == guest) return s.object;\n"
                "        T* p;\n"
                "        {\n"
                "            std::shared_lock lk(objects_lock());\n"
                "            p = dynamic_cast<T*>(find_object(guest, rt.mark));\n"
                "        }\n"
                "        if (p) s = {guest, serial, p};\n"
                "        return p;\n"
                "    }\n"
                "    struct Entry { uint64_t guest = 0, generation = 0, mark = 0; T* object = nullptr; };\n"
                "    static Entry cache[8];\n"
                "    ObjectsLock& ol = objects_lock();\n"
                "    uint64_t gen = ol.generation.load(std::memory_order_acquire), mark = rt.mark;\n"
                "    Entry& e = cache[((guest >> 3) ^ (guest >> 11)) & 7];\n"
                "    if (e.generation == gen && e.guest == guest && e.mark == mark) return e.object;\n"
                "    T* p;\n"
                "    {\n"
                "        std::shared_lock lk(ol);\n"
                "        p = dynamic_cast<T*>(find_object(guest, mark));\n"
                "    }\n"
                "    e = {guest, gen, mark, p};\n"
                "    return p;\n"
                "#else\n"
                "    return get<T>(guest);\n"
                "#endif\n"
                "}"
            )
            raw_hdr = raw_hdr.replace(m_get_end, get_replay_fn, 1)
            raw_hdr = raw_hdr.replace(
                m_pool,
                m_pool + "\nMemoryPool* pool_at_gpu_replay(uint64_t gpu, uint64_t* offset);",
                1,
            )
        elif hdr_path.name == "nvn_draw_state.h":
            m_stale = "bool written_texture_stale(const Texture& t, const GpuImage& img);"
            m_gather = "uint32_t gather_textures(const std::vector<const ShaderInfo*>& shaders);"
            for m in (m_stale, m_gather):
                if m not in raw_hdr:
                    raise RuntimeError(f"Expected marker {m!r} not found in nvn_draw_state.h")
            raw_hdr = raw_hdr.replace(
                m_stale,
                m_stale + "\nuint64_t written_write_version();",
                1,
            )
            raw_hdr = raw_hdr.replace(
                m_gather,
                m_gather + "\nuint32_t gather_textures(const std::vector<const ShaderInfo*>& shaders, const ProgramLayout& layout);",
                1,
            )
        elif hdr_path.name == "nvn_shaders.h":
            m_prog = "bool program_require_complete(uint64_t program, uint32_t selected_mask);"
            if m_prog not in raw_hdr:
                raise RuntimeError(f"Expected marker {m_prog!r} not found in nvn_shaders.h")
            raw_hdr = raw_hdr.replace(
                m_prog,
                m_prog
                + "\nbool program_require_complete_replay(uint64_t program, uint32_t selected_mask);"
                + "\nstruct ShaderInfo;"
                + "\nconst std::vector<const ShaderInfo*>* program_shaders_replay(uint64_t program);",
                1,
            )
        elif hdr_path.name == "nvn_vk.h":
            m_inc = "#include <functional>\n"
            m_pc = "VkPipelineCache pipeline_cache();"
            for m in (m_inc, m_pc):
                if m not in raw_hdr:
                    raise RuntimeError(f"Expected marker {m!r} not found in nvn_vk.h")
            if "#include <mutex>" not in raw_hdr:
                raw_hdr = raw_hdr.replace(m_inc, m_inc + "#include <mutex>\n", 1)
            raw_hdr = raw_hdr.replace(m_pc, m_pc + "\nstd::mutex& radv_pipeline_lock();", 1)
        _write_if_changed(stage_nvn / hdr_path.name, raw_hdr)

    replay_only_units = {
        "runtime/src/nvn/nvn_buffer_copy.cpp",
        "runtime/src/nvn/nvn_clears.cpp",
        "runtime/src/nvn/nvn_cmd_replay.cpp",
        "runtime/src/nvn/nvn_copy.cpp",
        "runtime/src/nvn/nvn_draw.cpp",
        "runtime/src/nvn/nvn_draw_state.cpp",
        "runtime/src/nvn/nvn_image.cpp",
        "runtime/src/nvn/nvn_indirect.cpp",
        "runtime/src/nvn/nvn_replay.cpp",
        "runtime/src/nvn/nvn_sets.cpp",
        "runtime/src/nvn/nvn_stencil.cpp",
    }
    staged_nvn_map: dict[str, Path] = {}
    for nvn_unit in (
        "runtime/src/nvn/nvn_binds.cpp",
        "runtime/src/nvn/nvn_buffer_copy.cpp",
        "runtime/src/nvn/nvn_clears.cpp",
        "runtime/src/nvn/nvn_cmd.cpp",
        "runtime/src/nvn/nvn_cmd_replay.cpp",
        "runtime/src/nvn/nvn_copy.cpp",
        "runtime/src/nvn/nvn_dedup.cpp",
        "runtime/src/nvn/nvn_draw.cpp",
        "runtime/src/nvn/nvn_draw_state.cpp",
        "runtime/src/nvn/nvn_frames.cpp",
        "runtime/src/nvn/nvn_image.cpp",
        "runtime/src/nvn/nvn_incarnation.cpp",
        "runtime/src/nvn/nvn_indirect.cpp",
        "runtime/src/nvn/nvn_kept.cpp",
        "runtime/src/nvn/nvn_objects.cpp",
        "runtime/src/nvn/nvn_pipeline.cpp",
        "runtime/src/nvn/nvn_pipeline_cache.cpp",
        "runtime/src/nvn/nvn_program.cpp",
        "runtime/src/nvn/nvn_raster.cpp",
        "runtime/src/nvn/nvn_renderpass.cpp",
        "runtime/src/nvn/nvn_replay.cpp",
        "runtime/src/nvn/nvn_sampler.cpp",
        "runtime/src/nvn/nvn_sets.cpp",
        "runtime/src/nvn/nvn_shaders.cpp",
        "runtime/src/nvn/nvn_state.cpp",
        "runtime/src/nvn/nvn_stencil.cpp",
        "runtime/src/nvn/nvn_upload.cpp",
        "runtime/src/nvn/nvn_written.cpp",
    ):
        dst = stage_nvn / Path(nvn_unit).name
        raw_text = (UPSTREAM_ROOT / nvn_unit).read_text(encoding="utf-8")
        if nvn_unit in replay_only_units:
            raw_text = re.sub(r"(?<!::)(?<!\.)\bget<", "get_replay<", raw_text)
        if nvn_unit == "runtime/src/nvn/nvn_sets.cpp":
            m_fast_slot = "    VkSampler vk_sampler[2] = {};  // sampler_for(sampler, shadow), once a binding asked\n};"
            m_slot_miss = "        s.object = s.texture ? get_replay<Texture>(s.texture) : nullptr;"
            m_ubo_pad = "                    bool indexed = b.set == 0 && b.binding < 64 && (dynamic_uniform_bindings(s) >> b.binding & 1);"
            m_build_tex = (
                "    const DrawTextures& t = g_textures;\n"
                "    for (size_t k = 0; k < t.bindings.size(); k++) {\n"
                "        auto [s, b] = t.bindings[k];\n"
                "        const ResolvedTexture r = k < t.resolved.size() ? t.resolved[k] : ResolvedTexture{};\n"
                "        VkDescriptorImageInfo ii{};\n"
                "        ii.imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;\n"
                "        ii.imageView = r.texture ? sampled_view(cb, r.texture, b->image, &r.view, &ii.imageLayout)\n"
                "                                 : dummy_view(cb, b->image);\n"
                "        ii.sampler = r.vk_sampler ? r.vk_sampler : sampler_for(r.sampler, b->image.depth);\n"
                "        images.push_back(ii);\n"
                "        record(2, b->binding, VkDescriptorType(b->type), images.size() - 1);\n"
                "    }"
            )
            m_gather_fn = (
                "uint32_t gather_textures(const std::vector<const ShaderInfo*>& shaders) {\n"
                "    DrawTextures& t = g_textures;\n"
                "    if (draw_slow(kSlowScratch))\n"
                "        t = DrawTextures{};\n"
                "    else\n"
                "        t.bindings.clear();\n"
                "    const ProgramLayout& layout = program_layout(shaders);\n"
                "    const auto& sampled = layout.sampled;\n"
                "    for (const ProgramBinding& ref : sampled) t.bindings.push_back({ref.shader, ref.binding});\n"
                "    uint32_t out = layout.images.empty() ? 0 : kNeedBreak;  // storage images change layout\n"
                "    t.handles.assign(t.bindings.size(), 0);\n"
                "    t.resolved.assign(t.bindings.size(), ResolvedTexture{});\n"
                "    const uint64_t submit_ns = submit_start_ns();\n"
                "    for (size_t k = 0; k < t.bindings.size(); k++) {\n"
                "        const DescriptorBinding* b = sampled[k].binding;\n"
                "        const int st = sampled[k].stage;\n"
                "        uint64_t handle = 0;\n"
                "        if (b->nvn.source == NvnSource::SamplerBinding && b->nvn.index >= 0 && b->nvn.index < 32)\n"
                "            handle = g_state.textures[st][b->nvn.index];\n"
                "        else if (b->nvn.source == NvnSource::HandleInUniform && b->nvn.bank >= 3) {\n"
                "            const Range& r = g_state.uniforms[st][b->nvn.bank - 3];\n"
                "            const uint8_t* p = r.address ? guest_bytes(r.address) : nullptr;\n"
                "            if (p && uint64_t(b->nvn.word) * 4 + 4 <= r.size) handle = *reinterpret_cast<const uint32_t*>(p + b->nvn.word * 4);\n"
                "        }\n"
                "        t.handles[k] = handle;\n"
                "        ResolvedTexture& r = t.resolved[k];\n"
                "        uint64_t texture = 0;\n"
                "        // A pool entry naming a texture that no longer exists samples the dummy, like no texture: it ended the\n"
                "        // render pass at every draw (~1.4M times in a run, docs/archive/nvn/DEBUG.md #34).\n"
                "        if (HandleSlot* slot = handle_slot(handle)) {\n"
                "            if (slot->object) texture = slot->texture, slot->object->last_sampled = submit_ns;\n"
                "            r.sampler = slot->sampler, r.view = slot->view;\n"
                "            VkSampler& vk = slot->vk_sampler[b->image.depth ? 1 : 0];  // the same for every draw: a cache key built\n"
                "            if (!vk) vk = sampler_for(slot->sampler, b->image.depth);  // per binding otherwise (nvn_sampler.cpp)\n"
                "            r.vk_sampler = vk;\n"
                "        } else {\n"
                "            lookup_handle(handle, texture, r.sampler, &r.view);\n"
                "            if (Texture* sampled = texture ? get_replay<Texture>(texture) : nullptr)\n"
                "                sampled->last_sampled = submit_ns;\n"
                "            else\n"
                "                texture = 0;\n"
                "        }\n"
                "        r.texture = texture;\n"
                "        if (texture ? !sampled_ready(texture) : !dummy_ready(b->image)) out |= kNeedBreak;\n"
                "        if (!texture) continue;\n"
                "        GpuImage* img = image_of(texture);\n"
                "        if (img && reads_stencil(texture, *img, &r.view)) out |= kNeedBreak;  // widened by a dispatch (nvn_stencil.cpp)\n"
                "        // Sampling one of the open pass's targets (a depth buffer read back by the character lighting) needs what\n"
                "        // was rendered stored first: a fresh pass. SetRenderTargets used to end every pass, which did this by chance\n"
                "        // (docs/archive/nvn/DEBUG.md #35). Only when a draw of this pass wrote it (pass_wrote, nvn_draw.cpp).\n"
                "        if (pass_wrote(img)) out |= kNeedBreak;\n"
                "        if (clears_pending_image(img)) out |= kNeedBreak | kSampledPending;\n"
                "    }\n"
                "    return out;\n"
                "}"
            )
            m_shared_idx = "    if (!written_read(cb, p, bytes, bytes, index_size(c.mask), in.index)) in.index = dedup_upload(p, bytes, bytes, 16, async_gpu());"
            for marker in (
                "t_replay.mark",
                "constexpr uint32_t kHandleSlots = 2048;",
                "constexpr uint32_t kSetSlots = 8192;",
                m_fast_slot,
                m_slot_miss,
                m_ubo_pad,
                m_build_tex,
                m_gather_fn,
                m_shared_idx,
            ):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_sets.cpp")
            raw_text = raw_text.replace("t_replay.mark", "g_ps5_replay_thread.mark")
            raw_text = raw_text.replace(
                "constexpr uint32_t kHandleSlots = 2048;",
                "constexpr uint32_t kHandleSlots = 4096;",
                1,
            )
            raw_text = raw_text.replace(
                "constexpr uint32_t kSetSlots = 8192;",
                "constexpr uint32_t kSetSlots = 16384;",
                1,
            )
            raw_text = raw_text.replace(
                m_fast_slot,
                "    VkSampler vk_sampler[2] = {};  // sampler_for(sampler, shadow), once a binding asked\n"
                "    GpuImage* fast_img = nullptr;\n"
                "    VkImageView fast_view = VK_NULL_HANDLE;\n"
                "    VkImageLayout fast_layout = VK_IMAGE_LAYOUT_UNDEFINED;\n"
                "    uint32_t fast_shape = 0;\n"
                "    uint64_t fast_write_ver = UINT64_MAX;\n"
                "};\n"
                "struct FastSampled {\n"
                "    VkImageView view = VK_NULL_HANDLE;\n"
                "    VkImageLayout layout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;\n"
                "    uint32_t slot_idx = UINT32_MAX;\n"
                "};\n"
                "std::vector<FastSampled> g_fast_sampled;",
                1,
            )
            raw_text = raw_text.replace(
                m_slot_miss,
                m_slot_miss + "\n        if (s.object) s.object->last_sampled.store(submit_start_ns(), std::memory_order_relaxed);",
                1,
            )
            raw_text = raw_text.replace(
                m_ubo_pad,
                "                    static const bool need_ubo_pad = pad_min(0x1000) != 16;\n"
                "                    bool indexed = need_ubo_pad && b.set == 0 && b.binding < 64 && (dynamic_uniform_bindings(s) >> b.binding & 1);",
                1,
            )
            raw_text = raw_text.replace(
                m_build_tex,
                "    const DrawTextures& t = g_textures;\n"
                "    static const ResolvedTexture kEmptyResolved{};\n"
                "    for (size_t k = 0; k < t.bindings.size(); k++) {\n"
                "        auto [s, b] = t.bindings[k];\n"
                "        const ResolvedTexture& r = k < t.resolved.size() ? t.resolved[k] : kEmptyResolved;\n"
                "        VkDescriptorImageInfo ii{};\n"
                "        if (k < g_fast_sampled.size() && g_fast_sampled[k].view != VK_NULL_HANDLE) {\n"
                "            ii.imageLayout = g_fast_sampled[k].layout;\n"
                "            ii.imageView = g_fast_sampled[k].view;\n"
                "        } else {\n"
                "            ii.imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;\n"
                "            ii.imageView = r.texture ? sampled_view(cb, r.texture, b->image, &r.view, &ii.imageLayout)\n"
                "                                     : dummy_view(cb, b->image);\n"
                "            if (k < g_fast_sampled.size() && g_fast_sampled[k].slot_idx < kHandleSlots &&\n"
                "                ii.imageView != VK_NULL_HANDLE) {\n"
                "                HandleSlot& hs = g_handle_slots[g_fast_sampled[k].slot_idx];\n"
                "                if (hs.generation == g_handle_generation && hs.texture == r.texture &&\n"
                "                    hs.object && hs.object->image) {\n"
                "                    GpuImage* hi = hs.object->image.get();\n"
                "                    const VkImageLayout expect =\n"
                "                        hi->rendered ? VK_IMAGE_LAYOUT_GENERAL : VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;\n"
                "                    if (hi->layout == expect && ii.imageLayout == expect) {\n"
                "                        hs.fast_img = hi;\n"
                "                        hs.fast_view = ii.imageView;\n"
                "                        hs.fast_layout = expect;\n"
                "                        hs.fast_shape = (uint32_t(b->image.dim) << 2) |\n"
                "                                        (uint32_t(b->image.arrayed ? 1 : 0) << 1) |\n"
                "                                        uint32_t(b->image.depth ? 1 : 0);\n"
                "                        hs.fast_write_ver = hi->rendered ? 0 : written_write_version();\n"
                "                    }\n"
                "                }\n"
                "            }\n"
                "        }\n"
                "        ii.sampler = r.vk_sampler ? r.vk_sampler : sampler_for(r.sampler, b->image.depth);\n"
                "        images.push_back(ii);\n"
                "        record(2, b->binding, VkDescriptorType(b->type), images.size() - 1);\n"
                "    }",
                1,
            )
            new_gather_fn = (
                "uint32_t gather_textures(const std::vector<const ShaderInfo*>& shaders, const ProgramLayout& layout) {\n"
                "    DrawTextures& t = g_textures;\n"
                "    if (draw_slow(kSlowScratch)) {\n"
                "        t = DrawTextures{};\n"
                "        g_fast_sampled.clear();\n"
                "    } else {\n"
                "        t.bindings.clear();\n"
                "    }\n"
                "    const auto& sampled = layout.sampled;\n"
                "    t.bindings.reserve(sampled.size());\n"
                "    for (const ProgramBinding& ref : sampled) t.bindings.push_back({ref.shader, ref.binding});\n"
                "    uint32_t out = layout.images.empty() ? 0 : kNeedBreak;  // storage images change layout\n"
                "    t.handles.resize(sampled.size());\n"
                "    t.resolved.resize(sampled.size());\n"
                "    g_fast_sampled.assign(sampled.size(), FastSampled{});\n"
                "    const uint64_t submit_ns = submit_start_ns();\n"
                "    static const bool fast_tex = !std::getenv(\"NX_TRACE_PRESENT\") && !std::getenv(\"NX_TRACE_VIDEO\") &&\n"
                "                                 !std::getenv(\"NX_HASH_SMALL\");\n"
                "    const uint64_t wver = written_write_version();\n"
                "    for (size_t k = 0; k < sampled.size(); k++) {\n"
                "        const DescriptorBinding* b = sampled[k].binding;\n"
                "        const int st = sampled[k].stage;\n"
                "        uint64_t handle = 0;\n"
                "        if (b->nvn.source == NvnSource::SamplerBinding && b->nvn.index >= 0 && b->nvn.index < 32)\n"
                "            handle = g_state.textures[st][b->nvn.index];\n"
                "        else if (b->nvn.source == NvnSource::HandleInUniform && b->nvn.bank >= 3) {\n"
                "            const Range& r = g_state.uniforms[st][b->nvn.bank - 3];\n"
                "            const uint8_t* p = r.address ? guest_bytes(r.address) : nullptr;\n"
                "            if (p && uint64_t(b->nvn.word) * 4 + 4 <= r.size) handle = *reinterpret_cast<const uint32_t*>(p + b->nvn.word * 4);\n"
                "        }\n"
                "        t.handles[k] = handle;\n"
                "        ResolvedTexture& r = t.resolved[k];\n"
                "        uint64_t texture = 0;\n"
                "        if (HandleSlot* slot = handle_slot(handle)) {\n"
                "            texture = slot->object ? slot->texture : 0;\n"
                "            VkSampler& vk = slot->vk_sampler[b->image.depth ? 1 : 0];\n"
                "            if (!vk) vk = sampler_for(slot->sampler, b->image.depth);\n"
                "            r.texture = texture;\n"
                "            r.vk_sampler = vk;\n"
                "            if (!vk) r.sampler = slot->sampler;\n"
                "            if (fast_tex && slot->object) {\n"
                "                GpuImage* img = slot->object->image.get();\n"
                "                if (img && img->aspect == VK_IMAGE_ASPECT_COLOR_BIT && !slot->object->stride &&\n"
                "                    !slot->object->has_writes.load(std::memory_order_acquire)) {\n"
                "                    const bool is_static_ready = !img->rendered && img->uploaded &&\n"
                "                                                 img->layout == VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL &&\n"
                "                                                 !slot->object->dirty.load(std::memory_order_acquire);\n"
                "                    const bool is_rendered_ready = img->rendered && img->layout == VK_IMAGE_LAYOUT_GENERAL;\n"
                "                    if (is_static_ready || is_rendered_ready) {\n"
                "                        const VkImageLayout want_layout =\n"
                "                            is_rendered_ready ? VK_IMAGE_LAYOUT_GENERAL : VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;\n"
                "                        const uint64_t check_wver = is_static_ready ? wver : 0;\n"
                "                        const bool stale = (is_static_ready && slot->fast_write_ver != check_wver)\n"
                "                                               ? written_texture_stale(*slot->object, *img)\n"
                "                                               : false;\n"
                "                        if (!stale) {\n"
                "                            if (is_rendered_ready && pass_wrote(img)) out |= kNeedBreak;\n"
                "                            const bool pending_clear = clears_pending_image(img);\n"
                "                            if (pending_clear) out |= kNeedBreak | kSampledPending;\n"
                "                            const uint32_t shape_key = (uint32_t(b->image.dim) << 2) |\n"
                "                                                       (uint32_t(b->image.arrayed ? 1 : 0) << 1) |\n"
                "                                                       uint32_t(b->image.depth ? 1 : 0);\n"
                "                            if (!pending_clear && slot->fast_img == img && slot->fast_view != VK_NULL_HANDLE &&\n"
                "                                slot->fast_layout == want_layout && slot->fast_shape == shape_key) {\n"
                "                                if (is_static_ready) slot->fast_write_ver = check_wver;\n"
                "                                g_fast_sampled[k].view = slot->fast_view;\n"
                "                                g_fast_sampled[k].layout = want_layout;\n"
                "                                continue;\n"
                "                            }\n"
                "                            r.view = slot->view;\n"
                "                            if (!pending_clear) g_fast_sampled[k].slot_idx = uint32_t(slot - g_handle_slots);\n"
                "                            continue;\n"
                "                        }\n"
                "                    }\n"
                "                }\n"
                "            }\n"
                "            r.view = slot->view;\n"
                "        } else {\n"
                "            r = ResolvedTexture{};\n"
                "            lookup_handle(handle, texture, r.sampler, &r.view);\n"
                "            if (Texture* sobj = texture ? get_replay<Texture>(texture) : nullptr)\n"
                "                sobj->last_sampled.store(submit_ns, std::memory_order_relaxed);\n"
                "            else\n"
                "                texture = 0;\n"
                "            r.texture = texture;\n"
                "        }\n"
                "        if (texture ? !sampled_ready(texture) : !dummy_ready(b->image)) out |= kNeedBreak;\n"
                "        if (!texture) continue;\n"
                "        GpuImage* img = image_of(texture);\n"
                "        if (img && reads_stencil(texture, *img, &r.view)) out |= kNeedBreak;\n"
                "        if (pass_wrote(img)) out |= kNeedBreak;\n"
                "        if (clears_pending_image(img)) out |= kNeedBreak | kSampledPending;\n"
                "    }\n"
                "    return out;\n"
                "}\n\n"
                "uint32_t gather_textures(const std::vector<const ShaderInfo*>& shaders) {\n"
                "    return gather_textures(shaders, program_layout(shaders));\n"
                "}"
            )
            raw_text = raw_text.replace(m_gather_fn, new_gather_fn, 1)
            raw_text = raw_text.replace(
                m_shared_idx,
                "    if (!written_read(cb, p, bytes, bytes, index_size(c.mask), in.index)) {\n"
                "        auto* kept = kept_hooks().upload;\n"
                "        if (!(kept && kept(p, bytes, bytes, in.index, true)))\n"
                "            in.index = dedup_upload(p, bytes, bytes, 16, async_gpu());\n"
                "    }",
                1,
            )
        elif nvn_unit == "runtime/src/nvn/nvn_pipeline.cpp":
            m_inc_thread = "#include <thread>"
            m_dirty_xchg = (
                "    bool dirty = t->dirty.exchange(false);\n"
                "    uint64_t dirty_lo = t->dirty_lo.exchange(UINT64_MAX), dirty_hi = t->dirty_hi.exchange(0);\n"
                "    if (dirty_hi <= dirty_lo) dirty_lo = 0, dirty_hi = UINT64_MAX;  // marked without a range: all of it"
            )
            m_compile = (
                "    const uint64_t t0 = plat::monotonic_ns();\n"
                "    if (vk_graphics_pipeline_library()) p = compile_libraries(b);\n"
                "    VkResult made = VK_SUCCESS;\n"
                "    if (!p) made = p_vkCreateGraphicsPipelines(vk_device(), b.cache, 1, &b.ci, nullptr, &p);\n"
                "    note_pipeline_created(plat::monotonic_ns() - t0, t_worker);"
            )
            m_compute = "        if (p_vkCreateComputePipelines(vk_device(), pipeline_cache(), 1, &ci, nullptr, &p) != VK_SUCCESS) {"
            m_pool_loop = (
                "        for (unsigned i = 0; i < pl->threads; i++)\n"
                "            std::thread([pl] {\n"
                "                t_worker = true;\n"
                "                for (;;) {\n"
                "                    std::shared_ptr<PipeTask> t;\n"
                "                    {\n"
                "                        std::unique_lock lk(pl->m);\n"
                "                        pl->cv.wait(lk, [&] { return !pl->q.empty(); });\n"
                "                        t = std::move(pl->q.front());\n"
                "                        pl->q.pop_front();\n"
                "                    }\n"
                "                    t->run();\n"
                "                }\n"
                "            }).detach();"
            )
            for marker in (
                m_inc_thread,
                "get<Texture>(",
                "ViewHit g_view_hits[256];",
                "ViewHit& hit = g_view_hits[(h ^ h >> 8) & 255];",
                m_dirty_xchg,
                m_compile,
                m_compute,
                m_pool_loop,
            ):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_pipeline.cpp")
            raw_text = raw_text.replace(
                m_inc_thread,
                m_inc_thread
                + "\n#if defined(__PROSPERO__)\n"
                "#include <pthread.h>\n"
                "extern \"C\" {\n"
                "int32_t scePthreadRename(pthread_t thread, const char* name);\n"
                "int32_t scePthreadSetprio(pthread_t thread, int prio);\n"
                "}\n"
                "#endif",
                1,
            )
            raw_text = raw_text.replace("get<Texture>(", "get_replay<Texture>(")
            raw_text = raw_text.replace("ViewHit g_view_hits[256];", "ViewHit g_view_hits[2048];", 1)
            raw_text = raw_text.replace(
                "ViewHit& hit = g_view_hits[(h ^ h >> 8) & 255];",
                "ViewHit& hit = g_view_hits[(((h * 0x9E3779B97F4A7C15ull) >> 53) & 2047)];",
                1,
            )
            raw_text = raw_text.replace(
                m_dirty_xchg,
                "    bool dirty = false;\n"
                "    uint64_t dirty_lo = 0, dirty_hi = UINT64_MAX;\n"
                "    if (t->dirty.load(std::memory_order_acquire)) {\n"
                "        dirty = t->dirty.exchange(false);\n"
                "        dirty_lo = t->dirty_lo.exchange(UINT64_MAX), dirty_hi = t->dirty_hi.exchange(0);\n"
                "        if (dirty_hi <= dirty_lo) dirty_lo = 0, dirty_hi = UINT64_MAX;  // marked without a range: all of it\n"
                "    }",
                1,
            )
            raw_text = raw_text.replace(
                m_compile,
                "    const uint64_t t0 = plat::monotonic_ns();\n"
                "    VkResult made = VK_SUCCESS;\n"
                "    {\n"
                "        std::lock_guard<std::mutex> radv_lk(radv_pipeline_lock());\n"
                "        if (vk_graphics_pipeline_library()) p = compile_libraries(b);\n"
                "        if (!p) made = p_vkCreateGraphicsPipelines(vk_device(), b.cache, 1, &b.ci, nullptr, &p);\n"
                "    }\n"
                "    note_pipeline_created(plat::monotonic_ns() - t0, t_worker);",
                1,
            )
            raw_text = raw_text.replace(
                m_compute,
                "        VkResult cp_res = VK_SUCCESS;\n"
                "        {\n"
                "            std::lock_guard<std::mutex> radv_lk(radv_pipeline_lock());\n"
                "            cp_res = p_vkCreateComputePipelines(vk_device(), pipeline_cache(), 1, &ci, nullptr, &p);\n"
                "        }\n"
                "        if (cp_res != VK_SUCCESS) {",
                1,
            )
            raw_text = raw_text.replace(
                m_pool_loop,
                "        for (unsigned i = 0; i < pl->threads; i++) {\n"
                "#if defined(__PROSPERO__)\n"
                "            pthread_t tid{};\n"
                "            pthread_attr_t attr;\n"
                "            pthread_attr_init(&attr);\n"
                "            pthread_attr_setstacksize(&attr, 4u << 20);\n"
                "            pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);\n"
                "            auto entry = +[](void* vp) -> void* {\n"
                "                auto* pool_ptr = static_cast<Pool*>(vp);\n"
                "                scePthreadRename(pthread_self(), \"bayo3_pipe_wk\");\n"
                "                scePthreadSetprio(pthread_self(), 730);\n"
                "                t_worker = true;\n"
                "                for (;;) {\n"
                "                    std::shared_ptr<PipeTask> t;\n"
                "                    {\n"
                "                        std::unique_lock lk(pool_ptr->m);\n"
                "                        pool_ptr->cv.wait(lk, [&] { return !pool_ptr->q.empty(); });\n"
                "                        t = std::move(pool_ptr->q.front());\n"
                "                        pool_ptr->q.pop_front();\n"
                "                    }\n"
                "                    t->run();\n"
                "                }\n"
                "                return nullptr;\n"
                "            };\n"
                "            if (pthread_create(&tid, &attr, entry, pl) != 0)\n"
                "                log(\"nvn/vk: pthread_create(bayo3_pipe_wk) failed\");\n"
                "            pthread_attr_destroy(&attr);\n"
                "#else\n"
                + m_pool_loop
                + "\n#endif\n        }",
                1,
            )
        elif nvn_unit == "runtime/src/nvn/nvn_pipeline_cache.cpp":
            m_pc_def = "VkPipelineCache pipeline_cache() {"
            m_pc_saved = "    const size_t saved = g_saved_size.load(std::memory_order_relaxed);"
            m_fwrite = '    if (FILE* f = plat::fopen_utf8(tmp, "wb")) {'
            m_since = "    if (++since_save >= 20 && (quiet || since_save >= 120)) {"
            for marker in (m_pc_def, m_pc_saved, m_fwrite, m_since):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_pipeline_cache.cpp")
            raw_text = raw_text.replace(
                m_pc_def,
                "std::mutex& radv_pipeline_lock() {\n"
                "    static auto* m = new std::mutex;\n"
                "    return *m;\n"
                "}\n\n"
                + m_pc_def,
                1,
            )
            raw_text = raw_text.replace(
                m_pc_saved,
                "    std::unique_lock<std::mutex> radv_lk(radv_pipeline_lock(), std::try_to_lock);\n"
                "    if (!radv_lk.owns_lock()) return;\n"
                + m_pc_saved,
                1,
            )
            raw_text = raw_text.replace(
                m_fwrite,
                "    std::vector<char> io_buf(1u << 20);\n"
                + m_fwrite
                + "\n        std::setvbuf(f, io_buf.data(), _IOFBF, io_buf.size());",
                1,
            )
            raw_text = raw_text.replace(
                m_since,
                "    if (++since_save >= 60 && (quiet || since_save >= 180)) {",
                1,
            )
        elif nvn_unit == "runtime/src/nvn/nvn_dedup.cpp":
            m_slots = "constexpr uint32_t kFrontSlots = 4096;"
            m_front = "if (wide) return g_front[(((uint64_t(p) >> 4) * 0x9E3779B97F4A7C15ull) >> 52) & (kFrontSlots - 1)];"
            for marker in (m_slots, m_front):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_dedup.cpp")
            raw_text = raw_text.replace(m_slots, "constexpr uint32_t kFrontSlots = 16384;", 1)
            raw_text = raw_text.replace(
                m_front,
                "if (wide) return g_front[(((uint64_t(p) >> 4) * 0x9E3779B97F4A7C15ull) >> 50) & (kFrontSlots - 1)];",
                1,
            )
        elif nvn_unit == "runtime/src/nvn/nvn_indirect.cpp":
            m_pool = "auto* pool = pool_at_gpu(gpu, &offset);"
            m_span = "struct Span { const uint8_t* p; uint64_t size; };"
            m_vec = "std::vector<Span>"
            m_brem_decl = "uint64_t buffer_remaining_at_gpu(uint64_t gpu);"
            m_brem_call = "        uint64_t remaining = buffer_remaining_at_gpu(c.a[0]);"
            m_ind_idx = "        in.index = read_spans(cb, indices, index_bytes);"
            for marker in (m_pool, m_span, m_vec, m_brem_decl, m_brem_call, m_ind_idx):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_indirect.cpp")
            raw_text = raw_text.replace(m_pool, "auto* pool = pool_at_gpu_replay(gpu, &offset);", 1)
            raw_text = raw_text.replace(
                m_brem_decl,
                m_brem_decl + "\nuint64_t buffer_remaining_at_gpu_replay(uint64_t gpu);",
                1,
            )
            raw_text = raw_text.replace(
                m_brem_call,
                "        uint64_t remaining = buffer_remaining_at_gpu_replay(c.a[0]);",
                1,
            )
            raw_text = raw_text.replace(
                m_ind_idx,
                "        if (!index_generated && indices.size() == 1) {\n"
                "            auto* kept = replay::kept_hooks().upload;\n"
                "            if (!(kept && kept(indices[0].p, index_bytes, index_bytes, in.index, true)))\n"
                "                in.index = replay::dedup_upload(indices[0].p, index_bytes, index_bytes, 16, async_gpu());\n"
                "        } else {\n"
                "            in.index = read_spans(cb, indices, index_bytes);\n"
                "        }",
                1,
            )
            raw_text = raw_text.replace(m_vec, "SmallSpans")
            small_spans = (
                "struct Span { const uint8_t* p; uint64_t size; };\n"
                "struct SmallSpans {\n"
                "    Span inline_buf[4]{};\n"
                "    size_t count = 0;\n"
                "    std::vector<Span> extra;\n"
                "    void push_back(Span s) {\n"
                "        if (extra.empty()) {\n"
                "            if (count < 4) { inline_buf[count++] = s; return; }\n"
                "            extra.assign(inline_buf, inline_buf + 4);\n"
                "        }\n"
                "        extra.push_back(s);\n"
                "    }\n"
                "    size_t size() const { return extra.empty() ? count : extra.size(); }\n"
                "    const Span& operator[](size_t i) const { return extra.empty() ? inline_buf[i] : extra[i]; }\n"
                "    struct Iter {\n"
                "        const SmallSpans* owner;\n"
                "        size_t i;\n"
                "        Span operator*() const { return (*owner)[i]; }\n"
                "        Iter& operator++() { ++i; return *this; }\n"
                "        bool operator!=(const Iter& o) const { return i != o.i; }\n"
                "    };\n"
                "    Iter begin() const { return {this, 0}; }\n"
                "    Iter end() const { return {this, size()}; }\n"
                "};"
            )
            raw_text = raw_text.replace(m_span, small_spans, 1)
        elif nvn_unit == "runtime/src/nvn/nvn_draw.cpp":
            m_pool_draw = "    MemoryPool* p = pool_at_gpu(gpu, &off);"
            m_gather_disp = "gather_textures(stages);"
            m_gather_draw = "gather_textures(*shaders);"
            for marker in (m_pool_draw, m_gather_disp, m_gather_draw, "program_require_complete("):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_draw.cpp")
            raw_text = raw_text.replace(
                m_pool_draw,
                "#if defined(__PROSPERO__)\n"
                "    MemoryPool* p = pool_at_gpu_replay(gpu, &off);\n"
                "#else\n"
                "    MemoryPool* p = pool_at_gpu(gpu, &off);\n"
                "#endif",
                1,
            )
            raw_text = raw_text.replace("program_require_complete(", "program_require_complete_replay(")
            raw_text = raw_text.replace(m_gather_disp, "gather_textures(stages, layout);", 1)
            raw_text = raw_text.replace(m_gather_draw, "gather_textures(*shaders, layout);", 1)
        elif nvn_unit == "runtime/src/nvn/nvn_draw_state.cpp":
            m_pshaders = "if (const auto* shaders = program_shaders(state.programs[stage]))"
            if m_pshaders not in raw_text:
                raise RuntimeError(f"Expected marker {m_pshaders!r} not found in nvn_draw_state.cpp")
            raw_text = raw_text.replace(
                m_pshaders,
                "if (const auto* shaders = program_shaders_replay(state.programs[stage]))",
                1,
            )
        elif nvn_unit == "runtime/src/nvn/nvn_program.cpp":
            m_prog_end = (
                "const std::vector<const ShaderInfo*>* program_shaders(uint64_t program) {\n"
                "    auto* p = get<Program>(program);\n"
                "    return p ? &p->shaders : nullptr;\n"
                "}"
            )
            if m_prog_end not in raw_text:
                raise RuntimeError(f"Expected marker {m_prog_end!r} not found in nvn_program.cpp")
            raw_text = raw_text.replace(
                m_prog_end,
                m_prog_end
                + "\n\nbool program_require_complete_replay(uint64_t program, uint32_t selected_mask) {\n"
                "    if (!program) return true;\n"
                "    static const bool strict = std::getenv(\"NX_STRICT_SHADERS\") != nullptr;\n"
                "    if (auto* p = get_replay<Program>(program))\n"
                "        for (const auto& stage : p->pending)\n"
                "            if (stage.stage_mask & selected_mask) {\n"
                "                if (strict)\n"
                "                    fatal(\"nvn: program %llx cannot execute selected stage %#x: original shader %s (SPH %u, code %#x) \"\n"
                "                          \"has no usable translation\", (unsigned long long)program, stage.stage_mask,\n"
                "                          stage.hash.c_str(), stage.sph_type, stage.control.code_size);\n"
                "                static int skipped = 0;\n"
                "                if (skipped++ < 20 || skipped % 1000 == 0)\n"
                "                    log(\"nvn: program %llx skipped: stage %#x shader %s (SPH %u, code %#x) has no usable translation \"\n"
                "                        \"(%d such draws)\", (unsigned long long)program, stage.stage_mask, stage.hash.c_str(),\n"
                "                        stage.sph_type, stage.control.code_size, skipped);\n"
                "                return false;\n"
                "            }\n"
                "    return true;\n"
                "}\n\n"
                "const std::vector<const ShaderInfo*>* program_shaders_replay(uint64_t program) {\n"
                "    auto* p = get_replay<Program>(program);\n"
                "    return p ? &p->shaders : nullptr;\n"
                "}",
                1,
            )
        elif nvn_unit == "runtime/src/nvn/nvn_incarnation.cpp":
            raw_text = raw_text.replace(
                "    t_replay.serial = ++serial;",
                "    t_replay.serial = ++serial;\n"
                "#if defined(__PROSPERO__)\n"
                "    g_ps5_replay_thread = t_replay;\n"
                "#endif",
                1,
            ).replace(
                "ReplayScope::~ReplayScope() { t_replay.mark = 0, t_replay.serial = 0; }",
                "ReplayScope::~ReplayScope() {\n"
                "    t_replay.mark = 0, t_replay.serial = 0;\n"
                "#if defined(__PROSPERO__)\n"
                "    g_ps5_replay_thread = {};\n"
                "#endif\n"
                "}",
                1,
            )
        elif nvn_unit == "runtime/src/nvn/nvn_objects.cpp":
            m_bov = "bool g_buffer_overlap = false;                          // two live buffers' GPU ranges meet: use the full scan"
            m_btr = "    g_buffer_by_gpu.emplace(b.gpu, b.size);"
            m_bun = "    if (g_buffer_by_guest.empty()) g_buffer_overlap = false;"
            m_brem_end = "    return 0;\n}\n\nNX_HLE(\"nvnMemoryPoolInitialize\", MemoryPoolInitialize);"
            fast_pool_fn = (
                "    if (offset) *offset = gpu - p->gpu;\n"
                "    return p;\n"
                "}\n\n"
                "MemoryPool* pool_at_gpu_replay(uint64_t gpu, uint64_t* offset) {\n"
                "    struct Hit { uint64_t generation = 0, start = 0, size = 0; MemoryPool* pool = nullptr; };\n"
                "    static Hit hits[64] = {};\n"
                "    const uint64_t generation = g_pools_generation.load(std::memory_order_acquire);\n"
                "    Hit& h = hits[(gpu >> 16) & 63];\n"
                "    if (h.generation == generation && gpu - h.start < h.size) {\n"
                "        if (offset) *offset = gpu - h.start;\n"
                "        return h.pool;\n"
                "    }\n"
                "    std::lock_guard lk(g_gpu_lock);\n"
                "    auto it = g_pools_by_gpu.upper_bound(gpu);\n"
                "    if (it == g_pools_by_gpu.begin()) return nullptr;\n"
                "    --it;\n"
                "    MemoryPool* p = it->second;\n"
                "    if (gpu - p->gpu >= p->size) return nullptr;\n"
                "    h = {g_pools_generation.load(std::memory_order_relaxed), p->gpu, p->size, p};\n"
                "    if (offset) *offset = gpu - p->gpu;\n"
                "    return p;\n"
                "}"
            )
            for marker in ("    if (offset) *offset = gpu - p->gpu;\n    return p;\n}", m_bov, m_btr, m_bun, m_brem_end):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_objects.cpp")
            raw_text = raw_text.replace("    if (offset) *offset = gpu - p->gpu;\n    return p;\n}", fast_pool_fn, 1)
            raw_text = raw_text.replace(m_bov, m_bov + "\nstd::atomic<uint64_t> g_buffer_generation{1};", 1)
            raw_text = raw_text.replace(m_btr, m_btr + "\n    g_buffer_generation.fetch_add(1, std::memory_order_release);", 1)
            raw_text = raw_text.replace(m_bun, m_bun + "\n    g_buffer_generation.fetch_add(1, std::memory_order_release);", 1)
            raw_text = raw_text.replace(
                m_brem_end,
                "    return 0;\n"
                "}\n\n"
                "uint64_t buffer_remaining_at_gpu_replay(uint64_t gpu) {\n"
                "    struct Hit { uint64_t gen = 0, gpu = 0, rem = 0; };\n"
                "    static Hit hits[256] = {};\n"
                "    const uint64_t gen = g_buffer_generation.load(std::memory_order_acquire);\n"
                "    Hit& h = hits[(((gpu >> 4) * 0x9E3779B97F4A7C15ull) >> 56) & 255];\n"
                "    if (h.gen == gen && h.gpu == gpu) return h.rem;\n"
                "    const uint64_t rem = buffer_remaining_at_gpu(gpu);\n"
                "    if (g_buffer_generation.load(std::memory_order_acquire) == gen) h = {gen, gpu, rem};\n"
                "    return rem;\n"
                "}\n\n"
                "NX_HLE(\"nvnMemoryPoolInitialize\", MemoryPoolInitialize);",
                1,
            )
        elif nvn_unit == "runtime/src/nvn/nvn_written.cpp":
            m_tl_vec = "    thread_local std::vector<It> v;  // one thread replays one submit"
            m_wb_loop = "    for (; k + 32 <= count; k += 32) block32(src + k, was + k, to + k);"
            m_stale_flag = "bool g_spans_stale = false;"
            m_touches = (
                "bool touches_region(const uint8_t* p, uint64_t size) {\n"
                "    if (g_spans_stale) {\n"
                "        g_spans.clear();\n"
                "        for (const auto& [lo, r] : g_regions) g_spans.push_back({lo, lo + r.size});\n"
                "        g_spans_stale = false;\n"
                "    }"
            )
            m_wover = (
                "bool written_overlaps(const uint8_t* p, uint64_t size) {\n"
                "    return p && size && !g_regions.empty() && !overlapping(p, size).empty();\n"
                "}\n\n"
                "uint64_t written_texture_version(const uint8_t* p, uint64_t size) {\n"
                "    uint64_t version = 0;\n"
                "    if (p && size && !written_separate())\n"
                "        for (It it : overlapping(p, size)) version = std::max(version, it->second.version);\n"
                "    return version;\n"
                "}"
            )
            for marker in (m_tl_vec, m_wb_loop, m_stale_flag, m_touches, m_wover):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_written.cpp")
            raw_text = raw_text.replace(
                m_stale_flag,
                "bool g_spans_stale = false;\nuintptr_t g_spans_min = 0, g_spans_max = 0;",
                1,
            )
            raw_text = raw_text.replace(
                m_touches,
                "bool touches_region(const uint8_t* p, uint64_t size) {\n"
                "    if (g_spans_stale) {\n"
                "        g_spans.clear();\n"
                "        for (const auto& [lo, r] : g_regions) g_spans.push_back({lo, lo + r.size});\n"
                "        g_spans_min = g_spans.empty() ? 0 : reinterpret_cast<uintptr_t>(g_spans.front().lo);\n"
                "        g_spans_max = g_spans.empty() ? 0 : reinterpret_cast<uintptr_t>(g_spans.back().hi);\n"
                "        g_spans_stale = false;\n"
                "    }\n"
                "    if (g_spans.empty()) return false;\n"
                "    const uintptr_t up = reinterpret_cast<uintptr_t>(p);\n"
                "    if (up >= g_spans_max || (up < g_spans_min && size <= g_spans_min - up)) return false;",
                1,
            )
            raw_text = raw_text.replace(
                m_wover,
                "bool written_overlaps(const uint8_t* p, uint64_t size) {\n"
                "    return p && size && !g_regions.empty() && touches_region(p, size);\n"
                "}\n\n"
                "uint64_t written_texture_version(const uint8_t* p, uint64_t size) {\n"
                "    uint64_t version = 0;\n"
                "    if (p && size && !g_regions.empty() && !written_separate() && touches_region(p, size))\n"
                "        for (It it : overlapping(p, size)) version = std::max(version, it->second.version);\n"
                "    return version;\n"
                "}\n\n"
                "uint64_t written_write_version() { return g_write_version; }",
                1,
            )
            raw_text = raw_text.replace(
                m_tl_vec,
                "#if defined(__PROSPERO__)\n"
                "    static std::vector<It> v;  // one thread replays one submit\n"
                "#else\n"
                "    thread_local std::vector<It> v;  // one thread replays one submit\n"
                "#endif",
                1,
            )
            avx2_unroll = (
                "#if defined(__AVX2__)\n"
                "    for (; k + 128 <= count; k += 128) {\n"
                "        _mm_prefetch(reinterpret_cast<const char*>(src + k + 256), _MM_HINT_NTA);\n"
                "        _mm_prefetch(reinterpret_cast<const char*>(was + k + 256), _MM_HINT_T0);\n"
                "        const __m256i d0 = _mm256_xor_si256(_mm256_loadu_si256(reinterpret_cast<const __m256i*>(src + k)),\n"
                "                                            _mm256_loadu_si256(reinterpret_cast<const __m256i*>(was + k)));\n"
                "        const __m256i d1 = _mm256_xor_si256(_mm256_loadu_si256(reinterpret_cast<const __m256i*>(src + k + 32)),\n"
                "                                            _mm256_loadu_si256(reinterpret_cast<const __m256i*>(was + k + 32)));\n"
                "        const __m256i d2 = _mm256_xor_si256(_mm256_loadu_si256(reinterpret_cast<const __m256i*>(src + k + 64)),\n"
                "                                            _mm256_loadu_si256(reinterpret_cast<const __m256i*>(was + k + 64)));\n"
                "        const __m256i d3 = _mm256_xor_si256(_mm256_loadu_si256(reinterpret_cast<const __m256i*>(src + k + 96)),\n"
                "                                            _mm256_loadu_si256(reinterpret_cast<const __m256i*>(was + k + 96)));\n"
                "        const __m256i any = _mm256_or_si256(_mm256_or_si256(d0, d1), _mm256_or_si256(d2, d3));\n"
                "        if (_mm256_testz_si256(any, any)) continue;\n"
                "        for (uint32_t j = 0; j < 128; j += 32) block32(src + k + j, was + k + j, to + k + j);\n"
                "    }\n"
                "#endif\n"
                + m_wb_loop
            )
            raw_text = raw_text.replace(m_wb_loop, avx2_unroll, 1)
        elif nvn_unit == "runtime/src/nvn/nvn_shaders.cpp":
            m_sh_inc = '#include "nvn_shaders.h"\n'
            m_sh_dir = '    std::string dir = plat::data_root() + "/spirv/";'
            for marker in (m_sh_inc, m_sh_dir):
                if marker not in raw_text:
                    raise RuntimeError(f"Expected marker {marker!r} not found in nvn_shaders.cpp")
            raw_text = raw_text.replace(
                m_sh_inc,
                m_sh_inc + "#if defined(__PROSPERO__)\n#include <unistd.h>\n#endif\n",
                1,
            )
            raw_text = raw_text.replace(
                m_sh_dir,
                "#if defined(__PROSPERO__)\n"
                '    std::string dir = (access("/app0/spirv/results.tsv", R_OK) == 0)\n'
                '                          ? std::string("/app0/spirv/")\n'
                '                          : (plat::data_root() + "/spirv/");\n'
                "#else\n"
                '    std::string dir = plat::data_root() + "/spirv/";\n'
                "#endif",
                1,
            )
        _write_if_changed(dst, raw_text)
        staged_nvn_map[nvn_unit] = dst

    # Stage nvn_queue.cpp with live g_ps5_fps_cap support (instant 60 FPS / 30 FPS switching without restart)
    nvn_q_src = (UPSTREAM_ROOT / "runtime/src/nvn/nvn_queue.cpp").read_text(encoding="utf-8")
    q_ns_marker = "namespace nx::nvn {"
    q_floor_marker = (
        "uint32_t present_interval_floor() {\n"
        "    static const uint32_t floor_interval = [] {\n"
        "        const char* e = std::getenv(\"NX_FPS_CAP\");"
    )
    q_floor_end = "    return floor_interval;\n}"
    q_slot_marker = (
        "    const bool capped = present_interval_floor() != 0;\n"
        "    const int interval = (honor_interval || capped) ? requested : 1;"
    )
    if (
        q_ns_marker not in nvn_q_src
        or q_floor_marker not in nvn_q_src
        or q_floor_end not in nvn_q_src
        or q_slot_marker not in nvn_q_src
    ):
        raise RuntimeError("Expected markers not found in nvn_queue.cpp")
    nvn_q_patched = nvn_q_src.replace(
        q_ns_marker,
        "#if defined(__PROSPERO__)\n"
        "namespace nx::plat { extern std::atomic<int> g_ps5_fps_cap; }\n"
        "#endif\n"
        + q_ns_marker,
        1,
    )
    nvn_q_patched = nvn_q_patched.replace(
        q_floor_marker,
        "uint32_t present_interval_floor() {\n"
        "#if defined(__PROSPERO__)\n"
        "    if (const char* e = std::getenv(\"NX_FPS_CAP\")) {\n"
        "        const int fps = std::atoi(e);\n"
        "        return (fps >= 1 && fps < 60) ? uint32_t((60 + fps - 1) / fps) : 0u;\n"
        "    }\n"
        "    const int fps = nx::plat::g_ps5_fps_cap.load(std::memory_order_relaxed);\n"
        "    if (fps < 1 || fps >= 60) return 0u;\n"
        "    return uint32_t((60 + fps - 1) / fps);\n"
        "#else\n"
        "    static const uint32_t floor_interval = [] {\n"
        "        const char* e = std::getenv(\"NX_FPS_CAP\");",
        1,
    )
    nvn_q_patched = nvn_q_patched.replace(
        q_floor_end,
        "    return floor_interval;\n#endif\n}",
        1,
    )
    nvn_q_patched = nvn_q_patched.replace(
        q_slot_marker,
        "    const uint32_t floor_iv = present_interval_floor();\n"
        "    const bool capped = floor_iv != 0;\n"
        "    const int interval = (honor_interval || capped) ? std::max(requested, int(floor_iv)) : 1;",
        1,
    )
    staged_nvn_q = stage_nvn / "nvn_queue.cpp"
    _write_if_changed(staged_nvn_q, nvn_q_patched)
    staged_nvn_map["runtime/src/nvn/nvn_queue.cpp"] = staged_nvn_q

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
        "    int32_t x = 28;\n"
        "    int32_t y = 24;\n"
        "    if (plat::settings_panel_open()) {\n"
        "        x = (int32_t(g_sc_extent.width) - bw) / 2;\n"
        "        y = (int32_t(g_sc_extent.height) - bh) / 2;\n"
        "    } else {\n"
        "        const int32_t sw = int32_t(g_sc_extent.width);\n"
        "        const int32_t sh = int32_t(g_sc_extent.height);\n"
        "        const int32_t mx = 28;\n"
        "        const int32_t my = 24;\n"
        "#if defined(__PROSPERO__)\n"
        "        const int pos = bayo3_ps5_hud_position();\n"
        "#else\n"
        "        const int pos = 0;\n"
        "#endif\n"
        "        switch (pos) {\n"
        "            case 0: x = sw - bw - mx; y = my; break;\n"
        "            case 1: x = (sw - bw) / 2; y = my; break;\n"
        "            case 2: x = mx; y = my; break;\n"
        "            case 3: x = mx; y = sh - bh - my; break;\n"
        "            case 4: x = sw - bw - mx; y = sh - bh - my; break;\n"
        "            default: x = sw - bw - mx; y = my; break;\n"
        "        }\n"
        "    }\n"
        "    if (x < 0) x = 0;\n"
        "    if (y < 0) y = 0;\n"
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
    nvn_vk_patched = nvn_vk_patched.replace(
        "    if (shown_version != version)\n"
        "        log(\"nvn/vk: settings panel %ux%u shown at %d,%d as %dx%d on %ux%u (picture %llu)\", w, h, x, y, bw, bh,\n"
        "            g_sc_extent.width, g_sc_extent.height, (unsigned long long)version), shown_version = version;\n"
        "}",
        "    if (shown_version != version)\n"
        "        log(\"nvn/vk: settings panel %ux%u shown at %d,%d as %dx%d on %ux%u (picture %llu)\", w, h, x, y, bw, bh,\n"
        "            g_sc_extent.width, g_sc_extent.height, (unsigned long long)version), shown_version = version;\n"
        "}\n\n"
        "namespace {\n"
        "GpuImage g_toast;\n"
        "uint64_t g_toast_uploaded = 0;\n"
        "bool g_toast_ever_shown = false;\n"
        "bool g_toast_retired = false;\n"
        "}  // namespace\n\n"
        "static void boot_toast_record(VkCommandBuffer cb, GpuImage& dst) {\n"
        "#if defined(__PROSPERO__)\n"
        "    if (g_toast_retired) return;\n"
        "    uint32_t w = 0, h = 0;\n"
        "    uint64_t version = 0;\n"
        "    const uint8_t* px = bayo3_ps5_boot_toast(&w, &h, &version);\n"
        "    if (!px || !w || !h) {\n"
        "        if (g_toast_ever_shown && !plat::settings_panel_open() && g_toast.image) {\n"
        "            p_vkDeviceWaitIdle(g_device);\n"
        "            ps5_panel_release_slot(1);\n"
        "            p_vkDestroyImage(g_device, g_toast.image, nullptr);\n"
        "            p_vkFreeMemory(g_device, g_toast.memory, nullptr);\n"
        "            g_toast = GpuImage{};\n"
        "            g_toast_retired = true;\n"
        "        }\n"
        "        return;\n"
        "    }\n"
        "    g_toast_ever_shown = true;\n"
        "    const bool srgb = g_sc_format == VK_FORMAT_B8G8R8A8_SRGB || g_sc_format == VK_FORMAT_R8G8B8A8_SRGB;\n"
        "    const VkFormat format = srgb ? VK_FORMAT_R8G8B8A8_SRGB : VK_FORMAT_R8G8B8A8_UNORM;\n"
        "    if (g_toast.image && (g_toast.width != w || g_toast.height != h || g_toast.format != format)) {\n"
        "        p_vkDeviceWaitIdle(g_device);\n"
        "        ps5_panel_release_slot(1);\n"
        "        p_vkDestroyImage(g_device, g_toast.image, nullptr);\n"
        "        p_vkFreeMemory(g_device, g_toast.memory, nullptr);\n"
        "        g_toast = GpuImage{};\n"
        "    }\n"
        "    if (!g_toast.image) {\n"
        "        VkImageCreateInfo ci{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};\n"
        "        ci.imageType = VK_IMAGE_TYPE_2D, ci.format = format, ci.extent = {w, h, 1};\n"
        "        ci.mipLevels = ci.arrayLayers = 1, ci.samples = VK_SAMPLE_COUNT_1_BIT, ci.tiling = VK_IMAGE_TILING_OPTIMAL;\n"
        "        ci.usage = VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_SAMPLED_BIT;\n"
        "        if (p_vkCreateImage(g_device, &ci, nullptr, &g_toast.image) != VK_SUCCESS) return;\n"
        "        VkMemoryRequirements req{};\n"
        "        p_vkGetImageMemoryRequirements(g_device, g_toast.image, &req);\n"
        "        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};\n"
        "        ai.allocationSize = req.size, ai.memoryTypeIndex = memory_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);\n"
        "        if (p_vkAllocateMemory(g_device, &ai, nullptr, &g_toast.memory) != VK_SUCCESS) {\n"
        "            p_vkDestroyImage(g_device, g_toast.image, nullptr);\n"
        "            g_toast = GpuImage{};\n"
        "            return;\n"
        "        }\n"
        "        p_vkBindImageMemory(g_device, g_toast.image, g_toast.memory, 0);\n"
        "        g_toast.width = w, g_toast.height = h, g_toast.format = format;\n"
        "        g_toast_uploaded = 0;\n"
        "    }\n"
        "    if (g_toast_uploaded != version) {\n"
        "        const uint64_t bytes = uint64_t(w) * h * 4;\n"
        "        Upload u = staging_alloc(bytes);\n"
        "        if (!u.ptr) return;\n"
        "        std::memcpy(u.ptr, px, bytes);\n"
        "        transition(cb, g_toast, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);\n"
        "        VkBufferImageCopy r{};\n"
        "        r.bufferOffset = u.offset;\n"
        "        r.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};\n"
        "        r.imageExtent = {w, h, 1};\n"
        "        p_vkCmdCopyBufferToImage(cb, u.buffer, g_toast.image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &r);\n"
        "        g_toast_uploaded = version;\n"
        "    }\n"
        "    transition(cb, g_toast, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);\n"
        "    const float scale = std::min({1.0f, float(g_sc_extent.width) * 0.94f / float(w), float(g_sc_extent.height) * 0.94f / float(h)});\n"
        "    const int32_t bw = int32_t(float(w) * scale), bh = int32_t(float(h) * scale);\n"
        "    int32_t x = std::max(0, int32_t(g_sc_extent.width) - bw - 28);\n"
        "    int32_t y = std::max(0, int32_t(g_sc_extent.height) - bh - 24);\n"
        "    if (!plat::settings_panel_open() && bayo3_ps5_hud_position() == 4) y = std::max(0, y - 56);\n"
        "    if (!ps5_panel_alpha_blend_slot(g_device, cb, dst.image, g_sc_format, g_sc_extent,\n"
        "                                    g_toast.image, g_toast.format, g_toast.width, g_toast.height, x, y, bw, bh, 1)) {\n"
        "        transition(cb, dst, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);\n"
        "        VkImageBlit blit{};\n"
        "        blit.srcSubresource = blit.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};\n"
        "        blit.srcOffsets[1] = {int32_t(w), int32_t(h), 1};\n"
        "        blit.dstOffsets[0] = {x, y, 0}, blit.dstOffsets[1] = {x + bw, y + bh, 1};\n"
        "        p_vkCmdBlitImage(cb, g_toast.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, dst.image,\n"
        "                         VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &blit, VK_FILTER_LINEAR);\n"
        "        transition(cb, dst, VK_IMAGE_LAYOUT_PRESENT_SRC_KHR);\n"
        "    }\n"
        "#else\n"
        "    (void)cb; (void)dst;\n"
        "#endif\n"
        "}",
        1,
    )
    nvn_vk_patched = nvn_vk_patched.replace(
        "    settings_panel_record(g_cb, dst);\n",
        "    settings_panel_record(g_cb, dst);\n"
        "    boot_toast_record(g_cb, dst);\n",
        1,
    )
    fg_decl = (
        "#if defined(__PROSPERO__)\n"
        "extern \"C\" int bayo3_ps5_hud_position(void);\n"
        "extern \"C\" const uint8_t *bayo3_ps5_boot_toast(uint32_t *out_w, uint32_t *out_h, uint64_t *out_version);\n"
        "#endif\n"
        "namespace nx::nvn {\n"
        "#if defined(__PROSPERO__)\n"
        "void ps5_framegen_reset();\n"
        "void ps5_framegen_maybe_present_mid(VkPhysicalDevice phys, VkDevice dev, VkQueue queue, uint32_t qfam,\n"
        "                                    VkSwapchainKHR swapchain, const std::vector<VkImage> &sc_images,\n"
        "                                    VkExtent2D sc_extent, VkImage src_img, uint32_t src_w, uint32_t src_h,\n"
        "                                    VkImageLayout src_layout, const int32_t *crop);\n"
        "bool ps5_panel_alpha_blend(VkDevice dev, VkCommandBuffer cb, VkImage dst_img, VkFormat sc_fmt, VkExtent2D sc_ext,\n"
        "                           VkImage panel_img, VkFormat panel_fmt, uint32_t panel_w, uint32_t panel_h,\n"
        "                           int32_t x, int32_t y, int32_t bw, int32_t bh);\n"
        "bool ps5_panel_alpha_blend_slot(VkDevice dev, VkCommandBuffer cb, VkImage dst_img, VkFormat sc_fmt, VkExtent2D sc_ext,\n"
        "                                VkImage panel_img, VkFormat panel_fmt, uint32_t panel_w, uint32_t panel_h,\n"
        "                                int32_t x, int32_t y, int32_t bw, int32_t bh, int slot_idx);\n"
        "void ps5_panel_release_slot(int slot_idx);\n"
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
        fg_decl,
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

    # Stage zero-bias b3_scene_clock.cpp: eliminates -4.500 frame (-150 ms) in-engine cutscene A/V desync
    # caused by fixed-30 even=1.0f bias when running cutscenes at 60 FPS (due = 0.500).
    sc_src = (UPSTREAM_ROOT / "runtime/src/b3_scene_clock.cpp").read_text(encoding="utf-8")
    m_scene_step = (
        "float scene_step(float* owed, float due, float even) {\n"
        "    float o = *owed + due - even, k = even;\n"
        "    if (o > 90.0f) o = 90.0f;\n"
        "    if (o > even) k += (o - even) / 8.0f; else if (o < -even) k += (o + even) / 8.0f;\n"
        "    if (k > 2.0f) k = 2.0f;\n"
        "    *owed = o + even - k;\n"
        "    return k;\n"
        "}"
    )
    if m_scene_step not in sc_src:
        raise RuntimeError("Expected marker scene_step() not found in b3_scene_clock.cpp")
    sc_patched = sc_src.replace(
        m_scene_step,
        "float scene_step(float* owed, float due, float /*even*/) {\n"
        "    float target = *owed + due;\n"
        "    if (target > 90.0f) target = 90.0f;\n"
        "    float k = due + (*owed) / 8.0f;\n"
        "    if (k > 2.0f) k = 2.0f;\n"
        "    if (k < 0.0f) k = 0.0f;\n"
        "    *owed = target - k;\n"
        "    return k;\n"
        "}",
        1,
    )
    staged_scene_clock = stage_src / "b3_scene_clock.cpp"
    _write_if_changed(staged_scene_clock, sc_patched)

    # Stage /app0 -> <data_root> read-only .ffpkg fallbacks for main.cpp (analysis/) and hle_fs.cpp (extract/romfs/)
    main_src = (UPSTREAM_ROOT / "runtime/src/main.cpp").read_text(encoding="utf-8")
    m_main_inc = '#include "platform.h"\n'
    m_main_load = '    load_modules(mods, sizeof mods / sizeof mods[0], plat::data_root() + "/analysis");'
    for marker in (m_main_inc, m_main_load):
        if marker not in main_src:
            raise RuntimeError(f"Expected marker {marker!r} not found in main.cpp")
    main_patched = main_src.replace(
        m_main_inc,
        m_main_inc + "#if defined(__PROSPERO__)\n#include <unistd.h>\n#endif\n",
        1,
    ).replace(
        m_main_load,
        "#if defined(__PROSPERO__)\n"
        '    const std::string analysis_dir = (access("/app0/analysis/main.bin", R_OK) == 0)\n'
        '                                         ? std::string("/app0/analysis")\n'
        '                                         : (plat::data_root() + "/analysis");\n'
        "    load_modules(mods, sizeof mods / sizeof mods[0], analysis_dir);\n"
        "#else\n"
        '    load_modules(mods, sizeof mods / sizeof mods[0], plat::data_root() + "/analysis");\n'
        "#endif",
        1,
    )
    staged_main = stage_src / "main.cpp"
    _write_if_changed(staged_main, main_patched)

    hle_fs_src = (UPSTREAM_ROOT / "runtime/src/hle_fs.cpp").read_text(encoding="utf-8")
    m_fs_dr = "fs::path data_root() { return fs::u8path(plat::data_root()); }"
    m_fs_mount = (
        "uint32_t mount(const std::string& name, const fs::path& p) {\n"
        "    std::error_code ec;\n"
        "    fs::create_directories(p, ec);\n"
        "    if (ec) return host_error(ec.value());"
    )
    m_fs_rom = '    c.x[0] = mount(name, data_root() / "extract" / "romfs");'
    m_fs_read = '    FILE* f = plat::fopen_utf8(utf8(data_root() / "extract" / "romfs" / fs::u8path(relative_to_romfs)), "rb");'
    for marker in (m_fs_dr, m_fs_mount, m_fs_rom, m_fs_read):
        if marker not in hle_fs_src:
            raise RuntimeError(f"Expected marker {marker!r} not found in hle_fs.cpp")
    hle_fs_patched = hle_fs_src.replace(
        m_fs_dr,
        m_fs_dr
        + "\n\nfs::path resolve_romfs_root() {\n"
        "#if defined(__PROSPERO__)\n"
        "    std::error_code ec;\n"
        '    const fs::path app0_romfs("/app0/extract/romfs");\n'
        "    if (fs::is_directory(app0_romfs, ec) &&\n"
        '        (fs::is_regular_file(app0_romfs / "core_000.pkz", ec) ||\n'
        "         fs::directory_iterator(app0_romfs, ec) != fs::directory_iterator())) {\n"
        "        return app0_romfs;\n"
        "    }\n"
        "#endif\n"
        '    return data_root() / "extract" / "romfs";\n'
        "}",
        1,
    ).replace(
        m_fs_mount,
        "uint32_t mount(const std::string& name, const fs::path& p) {\n"
        "    std::error_code ec;\n"
        "    if (!fs::is_directory(p, ec)) {\n"
        "        fs::create_directories(p, ec);\n"
        "        if (ec) return host_error(ec.value());\n"
        "    }",
        1,
    ).replace(
        m_fs_rom,
        "    c.x[0] = mount(name, resolve_romfs_root());",
        1,
    ).replace(
        m_fs_read,
        "    FILE* f = plat::fopen_utf8(utf8(resolve_romfs_root() / fs::u8path(relative_to_romfs)), \"rb\");",
        1,
    )
    staged_hle_fs = stage_src / "hle_fs.cpp"
    _write_if_changed(staged_hle_fs, hle_fs_patched)

    all_objs: list[Path] = []
    hot_nvn_units = set(staged_nvn_map.keys()) - {"runtime/src/nvn/nvn_caps.cpp", "runtime/src/nvn/nvn_shaders.cpp"}
    for rel in UPSTREAM_RUNTIME_SOURCES:
        if rel == "runtime/src/svc_opus.cpp":
            src = staged_opus
        elif rel == "runtime/src/hle_fiber.cpp":
            src = staged_fiber
        elif rel == "runtime/src/movie.cpp":
            src = staged_movie
        elif rel == "runtime/src/b3_scene_clock.cpp":
            src = staged_scene_clock
        elif rel == "runtime/src/main.cpp":
            src = staged_main
        elif rel == "runtime/src/hle_fs.cpp":
            src = staged_hle_fs
        elif rel in staged_nvn_map:
            src = staged_nvn_map[rel]
        else:
            src = UPSTREAM_ROOT / rel
        obj = obj_root / "rt" / (rel.replace("/", "_") + ".o")
        obj.parent.mkdir(parents=True, exist_ok=True)
        rule = "cxx_rt_hot" if rel in hot_nvn_units else "cxx_rt"
        lines.append(f"build {_ninja_escape(obj)}: {rule} {_ninja_escape(src)}")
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
        gen_units: list[tuple[str, Path]] = []
        for mod in ("main", "subsdk0", "sdk"):
            mod_dir = gen_dir / mod
            if not mod_dir.is_dir():
                raise FileNotFoundError(f"Missing generated module directory: {mod_dir}")
            for src in mod_dir.glob("*.cpp"):
                gen_units.append((mod, src))

        def _safe_size(p: Path) -> int:
            try:
                return p.stat().st_size
            except OSError:
                return 0

        # Rule 12c: schedule largest generated C++20 units first (LPT) to avoid a single-core long tail.
        gen_units.sort(key=lambda item: (-_safe_size(item[1]), item[0], item[1].name))
        for mod, src in gen_units:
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


def emit_ps5_title_support_files(sdk_root: Path, out_dir: Path, gen_root: Path | None = None) -> None:
    """Emit PS5 title sce_module/libc.prx, sce_sys/param.json, and analysis/*.bin into *out_dir*."""
    kit = sdk_root / "kit"
    sce_mod_out = out_dir / "sce_module"
    sce_sys_out = out_dir / "sce_sys"
    sce_mod_out.mkdir(parents=True, exist_ok=True)
    sce_sys_out.mkdir(parents=True, exist_ok=True)

    libc_prx = kit / "title" / "sce_module" / "libc.prx"
    if libc_prx.is_file():
        shutil.copy2(libc_prx, sce_mod_out / "libc.prx")

    param_tpl = kit / "title" / "sce_sys" / "param.json"
    if param_tpl.is_file():
        param = json.loads(param_tpl.read_text(encoding="utf-8-sig"))
    else:
        param = {
            "ageLevel": {"default": 0},
            "applicationCategoryType": 0,
            "applicationDrmType": "free",
            "attribute": 0,
            "attribute2": 0,
            "contentVersion": "01.000.000",
            "downloadDataSize": 256,
            "gameIntent": {"permittedIntents": [{"intentType": "launchActivity"}]},
            "masterVersion": "01.00",
            "requiredSystemSoftwareVersion": "0x0000000000000000",
            "sdkVersion": "0x0000000000000000",
            "versionFileUri": "",
        }
    param["titleId"] = "PPSA99204"
    param["conceptId"] = "99204"
    param["contentId"] = "UP9000-PPSA99204_00-PS5BAYO30000001"
    param["attribute3"] = 0x140040
    param.setdefault("kernel", {})["flexibleMemorySize"] = 1073741824
    param["localizedParameters"] = {
        "defaultLanguage": "en-US",
        "en-US": {"titleName": "Bayonetta 3"},
        "es-MX": {"titleName": "Bayonetta 3"},
        "es-ES": {"titleName": "Bayonetta 3"},
    }
    (sce_sys_out / "param.json").write_text(json.dumps(param, indent=2) + "\n", encoding="utf-8")

    if gen_root is not None:
        analysis_src = gen_root / "analysis"
        if analysis_src.is_dir():
            analysis_dst = out_dir / "analysis"
            analysis_dst.mkdir(parents=True, exist_ok=True)
            for name in ("main.bin", "subsdk0.bin", "sdk.bin"):
                src_bin = analysis_src / name
                if src_bin.is_file():
                    shutil.copy2(src_bin, analysis_dst / name)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build Bayonetta 3 PS5 (PPSA99204) FSELF from decrypted v1.2.0 dump.")
    ap.add_argument("--game-dir", type=Path, help="Path to decrypted Bayonetta 3 v1.2.0 dump (exefs/ + romfs/)")
    ap.add_argument("--out-dir", type=Path, default=PROJECT_ROOT / "out" / "PPSA99204", help="Output PS5 title directory")
    ap.add_argument("--sdk-src", type=Path, help="Path to ps5-kit SDK root")
    ap.add_argument("--check-toolchain", action="store_true", help="Verify PS5 C++20 cross-compilation of ps5/*.cpp bridge only")
    ap.add_argument("--runtime-only", action="store_true", help="Compile all upstream runtime + PS5 C++20 objects via Ninja without lifting/linking game modules")
    ap.add_argument("--skip-lift", action="store_true", help="Reuse existing <out-dir>/.work/bayo3_gen generated C++20 tree")
    ap.add_argument("--jobs", "-j", type=int, default=None, help="Parallel Ninja compile jobs (default: RAM-aware MemAvailable sizing)")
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
        compile_jobs = args.jobs if (args.jobs and args.jobs > 0) else default_jobs()
        avail_mib = available_ram_bytes() // (1024 * 1024)
        ninja_file, objs = generate_ninja_build(sdk, work_root, None, runtime_only=True)
        print(f"[bayo3-ps5] Compiling {len(objs)} runtime + PS5 objects via Ninja (-j {compile_jobs}, MemAvailable={avail_mib} MiB)...")
        subprocess.run(["ninja", "-f", str(ninja_file), "-j", str(compile_jobs)], check=True)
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

        from scripts.bayo3_preflight_audit import locate_exefs_romfs

        game_dir = args.game_dir.expanduser().resolve()
        exefs_dir, romfs_dir = locate_exefs_romfs(game_dir)
        if exefs_dir is None or romfs_dir is None:
            print(f"ERROR: Could not locate exefs/ and romfs/ inside {game_dir}", file=sys.stderr)
            return 2

        prep_script = UPSTREAM_ROOT / "tools" / "prepare_bayonetta3.py"
        # Upstream prepare_bayonetta3.py uses renameat2(RENAME_EXCHANGE) when --output already
        # exists, which fails with EINVAL (Errno 22) on NTFS, exFAT, FUSE, and WSL2 /mnt/c.
        # Move any pre-existing bayo3_gen aside first so publish() uses portable rename().
        gen_backup = work_root / "bayo3_gen.prev"
        if gen_backup.exists() or gen_backup.is_symlink():
            shutil.rmtree(gen_backup, ignore_errors=True)
        moved_prev = False
        if gen_root.exists() or gen_root.is_symlink():
            gen_root.rename(gen_backup)
            moved_prev = True

        prep_cmd = [
            sys.executable,
            str(prep_script),
            "--generate",
            "--exefs", str(exefs_dir),
            "--romfs", str(romfs_dir),
            "--output", str(gen_root),
        ]
        print(f"[bayo3-ps5] Running AArch64->C++20 static lifter: {' '.join(prep_cmd)}")
        rc = subprocess.call(prep_cmd, env=clean_env_for_upstream())
        if rc != 0:
            if moved_prev and not gen_root.exists() and gen_backup.exists():
                gen_backup.rename(gen_root)
            return rc
        if moved_prev and gen_backup.exists():
            shutil.rmtree(gen_backup, ignore_errors=True)

    # Rule 12c: size parallel clang jobs from live MemAvailable *after* Python lifter subprocess exits.
    compile_jobs = args.jobs if (args.jobs and args.jobs > 0) else default_jobs()
    avail_mib = available_ram_bytes() // (1024 * 1024)
    ninja_file, objs = generate_ninja_build(sdk, work_root, gen_root, runtime_only=False)
    print(f"[bayo3-ps5] Compiling {len(objs)} PS5 C++20/C objects via Ninja (-j {compile_jobs}, MemAvailable={avail_mib} MiB)...")
    subprocess.run(["ninja", "-f", str(ninja_file), "-j", str(compile_jobs)], check=True)

    eboot = link_and_sign_fself(sdk, work_root, objs, out_dir)
    emit_ps5_title_support_files(sdk, out_dir, gen_root)
    print(f"[bayo3-ps5] SUCCESS: Signed Bayonetta 3 PS5 FSELF -> {eboot} ({eboot.stat().st_size / (1 << 20):.2f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
