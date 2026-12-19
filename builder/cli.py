# bayo3-ps5-recomp — Bilingual ES/EN CLI for PS5Bayo3Builder.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Parameterized ES/EN CLI (check, layout, build, shader prep, artwork, .ffpkg, and safe FTP deploy)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from builder import (
    APP_NAME,
    APP_TITLE,
    DATA_SLUG,
    DEFAULT_FPS_CAP,
    DEFAULT_HUD_POS,
    DEFAULT_PS_PROMPTS_MOD,
    DEFAULT_RES,
    ENV_PREFIX,
    INI_NAME,
    PORT_SLUG,
    PROJECT_ROOT,
    TITLE_ID,
    UPSTREAM_REPO_NAME,
    __version__,
    env_get,
)
from builder.artwork import ArtworkOptions, generate_port_artwork
from builder.bc7_dds import generate_ps5_home_dds
from builder.ffpkg import build_ffpkg
from builder.ftp_deploy import (
    DATA_ROOT_MARKER_NAME,
    DEFAULT_PROMPTS_DIR,
    DEFAULT_SHADER_CACHE_DIR,
    DEFAULT_TITLE_DIR,
    SUPPORTED_STORAGE_ROOTS,
    default_prompts_dir,
    deploy_ffpkg,
    deploy_full_title,
    normalize_storage_root,
    prompts_dir_name_for_layout,
    storage_paths,
    upload_mod_folder,
)
from builder.game_source import resolve_game_source
from builder.gamebanana import ensure_default_ps_prompts_mod

UPSTREAM_ROOT = PROJECT_ROOT / "third_party" / UPSTREAM_REPO_NAME
SDK_DIR = PROJECT_ROOT / "third_party" / "ps5-sdk"
HEADERS_DIR = PROJECT_ROOT / "build" / "ps5-headers"
CAPS_PATH = PROJECT_ROOT / "docs" / "ps5_vk_caps.json"
HARNESS_DLL = PROJECT_ROOT / "tools" / "bayo3_shader_harness" / "Ryujinx.Graphics.Shader.dll"
UFS2TOOL_DLL = PROJECT_ROOT / "tools" / "ufs2tool" / "UFS2Tool.dll"
VULKAN_EBOOT = PROJECT_ROOT / "out" / TITLE_ID / "eboot.bin"

SUPPORTED_RESOLUTIONS: tuple[str, ...] = ("1920x1080", "2560x1440", "3840x2160")
SUPPORTED_HUD_POSITIONS: tuple[str, ...] = (
    "top_right",
    "top_center",
    "top_left",
    "bottom_left",
    "bottom_right",
)


def is_appimage_mode() -> bool:
    """Return True when running inside the packaged AppImage."""
    return bool(env_get("APPIMAGE_ROOT"))


def writable_work_root() -> Path:
    """Return a guaranteed writable workspace root (outside read-only SquashFS in AppImage mode)."""
    if is_appimage_mode():
        cwd = Path.cwd()
        if str(cwd).startswith("/tmp/.mount_") or not os.access(cwd, os.W_OK):
            return Path.home() / f"{APP_NAME}-out"
        if cwd == Path.home():
            appimage_bin = os.environ.get("APPIMAGE", "").strip()
            if appimage_bin:
                for parent in Path(appimage_bin).resolve().parents:
                    if (parent / "third_party" / "ps5-sdk").is_dir() and os.access(parent, os.W_OK):
                        return parent
            return Path.home() / f"{APP_NAME}-out"
        if cwd.name == "out" and os.access(cwd.parent, os.W_OK):
            return cwd.parent
        return cwd
    return PROJECT_ROOT


def default_title_dir() -> Path:
    """Return mutable default output bundle directory."""
    if is_appimage_mode():
        return writable_work_root() / "out" / TITLE_ID
    return DEFAULT_TITLE_DIR


def default_cli_prompts_dir(layout: str = "western") -> Path:
    """Return mutable default overlay directory."""
    if is_appimage_mode():
        return writable_work_root() / "build" / prompts_dir_name_for_layout(layout)
    return default_prompts_dir(layout)


def default_shaders_dir() -> Path:
    """Return mutable default PS5 SPIR-V directory."""
    if is_appimage_mode():
        return writable_work_root() / "build" / "spirv"
    return DEFAULT_SHADER_CACHE_DIR


def _is_valid_sdk(sdk_dir: Path) -> bool:
    return all(
        (sdk_dir / rel).is_file()
        for rel in (
            "kit/kit.json",
            "tools/bin/clang",
            "tools/bin/ld.lld",
            "tools/bin/ps5-native-tool",
        )
    )


def _is_valid_upstream(upstream_root: Path) -> bool:
    return (upstream_root / "runtime" / "src").is_dir() or (upstream_root / "runtime").is_dir()


def _appimage_search_roots() -> list[Path]:
    """Return candidate directories near cwd or the launching $APPIMAGE binary."""
    roots: list[Path] = []
    cwd = Path.cwd()
    for base in (cwd, cwd.parent, writable_work_root()):
        if base not in roots:
            roots.append(base)
    appimage_bin = os.environ.get("APPIMAGE", "").strip()
    if appimage_bin:
        for parent in Path(appimage_bin).resolve().parents:
            if parent not in roots:
                roots.append(parent)
            if len(roots) >= 10:
                break
    return roots


def resolve_sdk_dir() -> Path:
    """Resolve PS5 SDK directory via env var, bundled path, or AppImage ancestor dirs."""
    env_sdk = env_get("PS5_SDK_SRC") or os.environ.get("PS5_SDK_SRC", "").strip()
    if env_sdk:
        return Path(env_sdk).expanduser()
    if SDK_DIR.exists():
        return SDK_DIR
    if is_appimage_mode():
        for root in _appimage_search_roots():
            cand = root / "third_party" / "ps5-sdk"
            if _is_valid_sdk(cand) or cand.exists():
                return cand
    return SDK_DIR


def resolve_upstream_root() -> Path:
    """Resolve bundled third_party/upstream tree via env var, repo path, or AppImage roots."""
    env_upstream = env_get("UPSTREAM_SRC")
    if env_upstream:
        return Path(env_upstream).expanduser()
    if UPSTREAM_ROOT.exists():
        return UPSTREAM_ROOT
    if is_appimage_mode():
        for root in _appimage_search_roots():
            for cand in (
                root / "third_party" / UPSTREAM_REPO_NAME,
                root / UPSTREAM_REPO_NAME,
            ):
                if _is_valid_upstream(cand) or cand.exists():
                    return cand
    return UPSTREAM_ROOT


MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "check_header": f"{APP_NAME} v{__version__} ({TITLE_ID}) — Readiness Check",
        "sdk": "PS5 SDK (third_party/ps5-sdk)",
        "upstream": f"Bundled recomp core (third_party/{UPSTREAM_REPO_NAME})",
        "harness": "SPIR-V ShaderHarness (tools/bayo3_shader_harness)",
        "ufs2": "UFS2 .ffpkg packager (tools/ufs2tool)",
        "caps": "Locked Vulkan caps (docs/ps5_vk_caps.json)",
        "eboot": f"Signed FSELF (out/{TITLE_ID}/eboot.bin)",
        "dotnet": ".NET 10 runtime (shaders & UFS2Tool)",
        "spirv_val": "SPIRV-Tools validator (spirv-val)",
        "ninja": "Ninja build system (ninja)",
        "pyqt6": "PyQt6 (desktop GUI)",
        "ready": "READY",
        "missing": "MISSING",
        "external": "EXTERNAL",
        "built": "BUILT",
        "not_built": "NOT BUILT",
        "available": "AVAILABLE",
        "layout_header": f"PS5 Target Layout ({TITLE_ID}):",
        "need_game_dir": f"ERROR: --game-dir (or {ENV_PREFIX}_GAME_DIR env var) is required for --build.",
        "need_sdk_env": (
            f"ERROR: Valid PS5 SDK not found at {{path}}. "
            f"Set {ENV_PREFIX}_PS5_SDK_SRC=/path/to/ps5-sdk or run scripts/setup_ps5_sdk.py --download."
        ),
        "need_upstream_env": (
            f"ERROR: Valid bundled recomp core not found at {{path}}."
        ),
        "build_done": f"Build + artwork + {INI_NAME} completed:",
        "ffpkg_done": f"ShadowMountPlus .ffpkg created:",
        "deploy_done": "Deploy summary",
        "no_action": "Specify --check, --show-layout, --build, or --deploy-ftp <IP>. Use --help for options.",
    },
    "es": {
        "check_header": f"{APP_NAME} v{__version__} ({TITLE_ID}) — Verificación de Entorno",
        "sdk": "SDK de PS5 (third_party/ps5-sdk)",
        "upstream": f"Núcleo recomp integrado (third_party/{UPSTREAM_REPO_NAME})",
        "harness": "SPIR-V ShaderHarness (tools/bayo3_shader_harness)",
        "ufs2": "Empaquetador UFS2 .ffpkg (tools/ufs2tool)",
        "caps": "Capacidades Vulkan bloqueadas (docs/ps5_vk_caps.json)",
        "eboot": f"FSELF firmado (out/{TITLE_ID}/eboot.bin)",
        "dotnet": "Runtime .NET 10 (shaders y UFS2Tool)",
        "spirv_val": "Validador SPIRV-Tools (spirv-val)",
        "ninja": "Compilador Ninja (ninja)",
        "pyqt6": "PyQt6 (interfaz de escritorio)",
        "ready": "LISTO",
        "missing": "FALTA",
        "external": "EXTERNO",
        "built": "COMPILADO",
        "not_built": "SIN COMPILAR",
        "available": "DISPONIBLE",
        "layout_header": f"Estructura Destino PS5 ({TITLE_ID}):",
        "need_game_dir": f"ERROR: --game-dir (o {ENV_PREFIX}_GAME_DIR) es obligatorio para --build.",
        "need_sdk_env": (
            f"ERROR: No se encontró un SDK PS5 válido en {{path}}. "
            f"Define {ENV_PREFIX}_PS5_SDK_SRC=/ruta/ps5-sdk o ejecuta scripts/setup_ps5_sdk.py --download."
        ),
        "need_upstream_env": (
            f"ERROR: No se encontró el núcleo recomp en {{path}}."
        ),
        "build_done": f"Compilación + arte + {INI_NAME} completados:",
        "ffpkg_done": "Imagen ShadowMountPlus .ffpkg generada:",
        "deploy_done": "Resumen de despliegue",
        "no_action": "Indica --check, --show-layout, --build o --deploy-ftp <IP>. Usa --help para ver opciones.",
    },
}


def collect_readiness() -> dict[str, Any]:
    """Probe local PS5 toolchain, bundled upstream/harness/ufs2tool, and built artifacts."""
    appimage_mode = is_appimage_mode()
    sdk_dir = resolve_sdk_dir()
    upstream_root = resolve_upstream_root()

    sdk_ok = _is_valid_sdk(sdk_dir)
    headers_bundled = HEADERS_DIR.exists()
    headers_ok = (HEADERS_DIR / "vma" / "vk_mem_alloc.h").is_file() and (HEADERS_DIR / "zstd.h").is_file()
    upstream_ok = _is_valid_upstream(upstream_root)
    harness_ok = HARNESS_DLL.is_file()
    ufs2_ok = UFS2TOOL_DLL.is_file()

    caps_ok = CAPS_PATH.is_file()
    caps_summary = ""
    if caps_ok:
        try:
            caps = json.loads(CAPS_PATH.read_text(encoding="utf-8"))
            caps_summary = (
                f"{caps.get('gpu', 'RADV NAVI21')} | Vulkan {caps.get('vulkan_api', '?')} | "
                f"ext_mem_host={caps.get('ext_mem_host', {}).get('status', '?')}"
            )
        except (OSError, ValueError):
            caps_ok = False

    eboot_path = default_title_dir() / "eboot.bin"
    eboot_ok = eboot_path.is_file()
    eboot_size = eboot_path.stat().st_size if eboot_ok else 0

    dotnet_bin = shutil.which("dotnet")
    dotnet_version = ""
    if dotnet_bin:
        proc = subprocess.run([dotnet_bin, "--version"], capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            dotnet_version = proc.stdout.strip()

    spirv_val_ok = shutil.which("spirv-val") is not None
    ninja_ok = shutil.which("ninja") is not None
    pyqt6_ok = importlib.util.find_spec("PyQt6") is not None

    return {
        "appimage_mode": appimage_mode,
        "sdk_dir": str(sdk_dir),
        "sdk_ok": sdk_ok,
        "headers_bundled": headers_bundled,
        "headers_ok": headers_ok,
        "upstream_root": str(upstream_root),
        "upstream_ok": upstream_ok,
        "harness_ok": harness_ok,
        "ufs2_ok": ufs2_ok,
        "caps_ok": caps_ok,
        "caps_summary": caps_summary,
        "runtime_ok": eboot_ok,
        "runtime_size": eboot_size,
        "xlate_ok": harness_ok,
        "xlate_size": HARNESS_DLL.stat().st_size if harness_ok else 0,
        "eboot_path": str(eboot_path),
        "eboot_ok": eboot_ok,
        "eboot_size": eboot_size,
        "dotnet_ok": bool(dotnet_version),
        "dotnet_version": dotnet_version,
        "spirv_val_ok": spirv_val_ok,
        "ninja_ok": ninja_ok,
        "pyqt6_ok": pyqt6_ok,
    }


def format_check_report(info: dict[str, Any], lang: str = "en") -> tuple[str, int]:
    """Format bilingual readiness report and return ``(text, exit_code)``."""
    t = MESSAGES.get(lang, MESSAGES["en"])
    appimage_mode = bool(info.get("appimage_mode", False))
    lines = [t["check_header"], "=" * len(t["check_header"])]

    def _row(label: str, ok: bool, ok_txt: str, fail_txt: str, detail: str = "") -> None:
        tag = f"[{ok_txt}]" if ok else f"[{fail_txt}]"
        suffix = f" — {detail}" if detail else ""
        lines.append(f"  {tag:<14} {label}{suffix}")

    ext_fail_txt = t["external"] if appimage_mode else t["missing"]
    _row(t["sdk"], bool(info["sdk_ok"]), t["ready"], ext_fail_txt, info.get("sdk_dir", str(SDK_DIR)))
    _row(t["upstream"], bool(info["upstream_ok"]), t["ready"], t["missing"], info.get("upstream_root", str(UPSTREAM_ROOT)))
    _row(t["harness"], bool(info.get("harness_ok")), t["ready"], t["missing"], str(HARNESS_DLL))
    _row(t["ufs2"], bool(info.get("ufs2_ok")), t["ready"], t["missing"], str(UFS2TOOL_DLL))
    _row(t["caps"], bool(info["caps_ok"]), t["ready"], t["missing"], info.get("caps_summary", ""))
    _row(
        t["eboot"],
        bool(info["eboot_ok"]),
        t["built"],
        t["not_built"],
        f"{info['eboot_size']:,} B ({info['eboot_size'] / (1024 * 1024):.2f} MiB)"
        if info["eboot_ok"]
        else info.get("eboot_path", str(VULKAN_EBOOT)),
    )
    _row(t["dotnet"], bool(info["dotnet_ok"]), t["available"], t["missing"], info.get("dotnet_version") or "dotnet")
    _row(t["spirv_val"], bool(info.get("spirv_val_ok")), t["available"], t["missing"], "spirv-val")
    _row(t["ninja"], bool(info.get("ninja_ok")), t["available"], t["missing"], "ninja")
    _row(t["pyqt6"], bool(info["pyqt6_ok"]), t["available"], t["missing"])

    if appimage_mode:
        core_ok = bool(info["caps_ok"]) and bool(info["upstream_ok"]) and bool(info["harness_ok"]) and bool(info["ufs2_ok"])
    else:
        core_ok = bool(
            info["sdk_ok"]
            and info["upstream_ok"]
            and info["harness_ok"]
            and info["ufs2_ok"]
            and info["caps_ok"]
            and info["dotnet_ok"]
        )
    return "\n".join(lines), (0 if core_ok else 1)


def format_layout(lang: str = "en", storage_root: str = "/data") -> str:
    """Render target PS5 installation tree under ``<storage>/homebrew/<TITLE_ID>/`` and ``<storage>/<DATA_SLUG>/``."""
    t = MESSAGES.get(lang, MESSAGES["en"])
    title_root, data_root = storage_paths(storage_root)
    return "\n".join(
        [
            t["layout_header"],
            f"{title_root}/",
            "├── eboot.bin",
            f"├── {DATA_ROOT_MARKER_NAME}",
            "├── sce_module/libc.prx",
            "├── sce_sys/icon0.png              (512x512)",
            "├── sce_sys/pic0.dds               (3840x2160 4K BC7_UNORM logo hero)",
            "├── sce_sys/pic1.dds               (3840x2160 4K BC7_UNORM backdrop)",
            "└── sce_sys/param.json             (uploaded strictly LAST)",
            "",
            f"{data_root}/",
            f"├── {INI_NAME}                     (render_res, fps_cap, fps_hud, fps_hud_pos, audio_volume)",
            "├── analysis/*.bin                 (recomp symbol/reloc metadata)",
            "├── extract/romfs/*.pkz            (Bayonetta 3 RomFS archives)",
            "├── spirv/{results.tsv, *.spv}     (pre-translated Vulkan 1.2+ SPIR-V)",
            "├── mods/                          (writable GameBanana RomFS mods)",
            "├── logs/",
            "├── user/save*/ + saves/           (PROTECTED: never overwritten/deleted)",
            "└── (or /app0 inside ShadowMountPlus all-in-one PPSA99204.ffpkg)",
        ]
    )


def write_bayo3_ini(
    out_path: Path,
    *,
    res: str = DEFAULT_RES,
    fps_cap: int = DEFAULT_FPS_CAP,
    fps_hud: bool = True,
    fps_hud_pos: str = DEFAULT_HUD_POS,
    audio_volume: int = 100,
) -> Path:
    """Write flat bayo3.ini matching ps5/hud_menu_ps5.cpp & ps5/platform_ps5.cpp."""
    norm_res = res if res in SUPPORTED_RESOLUTIONS else DEFAULT_RES
    norm_cap = 30 if int(fps_cap) <= 30 else 60
    norm_pos = fps_hud_pos if fps_hud_pos in SUPPORTED_HUD_POSITIONS else DEFAULT_HUD_POS
    norm_vol = max(0, min(100, int(audio_volume)))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        f"fps_hud = {1 if fps_hud else 0}\n"
        f"fps_hud_pos = {norm_pos}\n"
        f"audio_volume = {norm_vol}\n"
        f"render_res = {norm_res}\n"
        f"fps_cap = {norm_cap}\n"
    )
    out_path.write_text(text, encoding="utf-8", newline="\n")
    return out_path


def _run_logged(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    log_cb=None,
) -> None:
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    tail: list[str] = []
    for line in proc.stdout:
        clean = line.rstrip("\r\n")
        tail.append(clean)
        if len(tail) > 40:
            tail.pop(0)
        if log_cb is not None:
            log_cb(clean)
    rc = proc.wait()
    if rc != 0:
        detail = "\n".join(tail[-12:])
        raise subprocess.CalledProcessError(rc, cmd, output=detail)


def _has_exefs(game_dir: Path) -> bool:
    if not game_dir.is_dir():
        return False
    for child in game_dir.iterdir():
        if child.is_dir() and child.name.lower() == "exefs":
            return True
    for child in game_dir.iterdir():
        if child.is_dir() and child.name.lower() == "updates":
            for upd in child.iterdir():
                if upd.is_dir() and any(s.is_dir() and s.name.lower() == "exefs" for s in upd.iterdir()):
                    return True
    return False


def _link_or_copy_file(src: Path, dst: Path) -> None:
    """Hardlink *src* to *dst* when on the same filesystem, falling back to shutil.copy2."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file():
        try:
            s_st, d_st = src.stat(), dst.stat()
            if s_st.st_ino == d_st.st_ino and s_st.st_dev == d_st.st_dev:
                return
            if s_st.st_size == d_st.st_size and int(s_st.st_mtime) == int(d_st.st_mtime):
                return
        except OSError:
            pass
        dst.unlink(missing_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _sync_tree_link_or_copy(src_dir: Path, dst_dir: Path) -> int:
    """Mirror all regular files from *src_dir* into *dst_dir* via hardlink-or-copy."""
    count = 0
    for fpath in sorted(src_dir.rglob("*")):
        if not fpath.is_file():
            continue
        rel = fpath.relative_to(src_dir)
        _link_or_copy_file(fpath, dst_dir / rel)
        count += 1
    return count


def stage_loose_data_dir(
    title_dir: Path,
    effective_game_dir: Path,
    resolved_shaders_dir: Path | None,
    *,
    include_shaders: bool = True,
    log_cb=None,
) -> Path:
    """Stage complete self-contained PS5 data payload under sibling ``data_<data_slug_underscored>/`` (Rule 12b)."""
    from scripts.bayo3_preflight_audit import locate_exefs_romfs

    data_dir = title_dir.parent / f"data_{DATA_SLUG.replace('-', '_')}"
    data_dir.mkdir(parents=True, exist_ok=True)

    _, romfs_src = locate_exefs_romfs(effective_game_dir)
    if romfs_src is not None and romfs_src.is_dir():
        n_rom = _sync_tree_link_or_copy(romfs_src, data_dir / "extract" / "romfs")
        if log_cb is not None:
            log_cb(f"[loose] Staged RomFS ({n_rom} files) -> {data_dir / 'extract' / 'romfs'}")

    analysis_src = title_dir / "analysis"
    if analysis_src.is_dir():
        n_an = _sync_tree_link_or_copy(analysis_src, data_dir / "analysis")
        if log_cb is not None:
            log_cb(f"[loose] Staged analysis ({n_an} files) -> {data_dir / 'analysis'}")

    if include_shaders and resolved_shaders_dir is not None and resolved_shaders_dir.is_dir():
        n_spv = _sync_tree_link_or_copy(resolved_shaders_dir, data_dir / "spirv")
        if log_cb is not None:
            log_cb(f"[loose] Staged SPIR-V shaders ({n_spv} files) -> {data_dir / 'spirv'}")

    mods_src = title_dir / "mods"
    if mods_src.is_dir() and any(mods_src.iterdir()):
        n_mods = _sync_tree_link_or_copy(mods_src, data_dir / "mods")
        if log_cb is not None:
            log_cb(f"[loose] Staged mods ({n_mods} files) -> {data_dir / 'mods'}")

    ini_src = title_dir / INI_NAME
    if ini_src.is_file():
        _link_or_copy_file(ini_src, data_dir / INI_NAME)

    return data_dir


def run_build_pipeline(
    *,
    game_dir: Path,
    title_dir: Path,
    res: str = DEFAULT_RES,
    hz: int = DEFAULT_FPS_CAP,
    frame_gen: str = "off",
    fps_hud: bool = True,
    fps_hud_pos: str = DEFAULT_HUD_POS,
    audio_volume: int = 100,
    storage_root: str = "/data",
    include_prompts: bool = True,
    prompts_layout: str = "western",
    prompts_dir: Path | None = None,
    include_shaders: bool = True,
    shaders_dir: Path | None = None,
    jobs: int | None = None,
    artwork_options: ArtworkOptions | None = None,
    keys_path: Path | None = None,
    build_ffpkg_out: Path | None = None,
    eboot_only: bool = False,
    log_cb=None,
) -> Path:
    """Build Bayonetta 3 PS5 FSELF, offline SPIR-V shaders, bayo3.ini, 4K BC7 artwork, and optional .ffpkg."""
    _ = frame_gen, prompts_layout, prompts_dir  # FrameGen intentionally removed for Bayo3

    def _log(msg: str) -> None:
        if log_cb is not None:
            log_cb(msg)

    using_custom_title = title_dir.resolve() != default_title_dir().resolve()
    sub_cwd = (title_dir / ".work") if using_custom_title else writable_work_root()
    sub_cwd.mkdir(parents=True, exist_ok=True)
    title_dir.mkdir(parents=True, exist_ok=True)

    resolved_shaders_dir = (
        shaders_dir
        if shaders_dir is not None
        else ((title_dir / "spirv") if using_custom_title else (title_dir / "spirv"))
    )
    upstream_root = resolve_upstream_root()
    sdk_dir = resolve_sdk_dir()

    env = os.environ.copy()
    py_entries = [str(PROJECT_ROOT)]
    pydeps_dir = PROJECT_ROOT / "_pydeps"
    if pydeps_dir.is_dir():
        py_entries.append(str(pydeps_dir))
    prev_py = env.get("PYTHONPATH", "")
    existing_parts = [p for p in prev_py.split(os.pathsep) if p]
    env["PYTHONPATH"] = os.pathsep.join(py_entries + [p for p in existing_parts if p not in py_entries])
    env[f"{ENV_PREFIX}_PS5_SDK_SRC"] = str(sdk_dir)
    env[f"{ENV_PREFIX}_UPSTREAM_SRC"] = str(upstream_root)
    env["PS5_SDK_SRC"] = str(sdk_dir)
    env["PS5_UPSTREAM_SRC"] = str(upstream_root)
    if using_custom_title:
        env[f"{ENV_PREFIX}_WORK_ROOT"] = str(sub_cwd)
        env["PORT_WORK_ROOT"] = str(sub_cwd)

    effective_game_dir = game_dir
    if game_dir.is_file() or not _has_exefs(game_dir):
        extract_work = (sub_cwd / "extracted-dumps") if using_custom_title else (title_dir.parent / "extracted-dumps")
        effective_game_dir = resolve_game_source(
            game_dir,
            work_dir=extract_work,
            upstream_root=upstream_root,
            keys_path=keys_path,
            log_cb=log_cb,
        )

    norm_storage = normalize_storage_root(storage_root)
    _, remote_data_root = storage_paths(norm_storage)
    build_script = PROJECT_ROOT / "scripts" / "build_bayo3_ps5.py"
    build_cmd = [
        sys.executable,
        str(build_script),
        "--game-dir",
        str(effective_game_dir),
        "--out-dir",
        str(title_dir),
        "--sdk-src",
        str(sdk_dir),
    ]
    if jobs:
        build_cmd.extend(["--jobs", str(jobs)])
    _run_logged(build_cmd, cwd=sub_cwd, env=env, log_cb=log_cb)

    if include_shaders and not eboot_only:
        _log(f"Preparing offline Bayonetta 3 SPIR-V shaders -> {resolved_shaders_dir}...")
        shader_cmd = [
            sys.executable,
            str(PROJECT_ROOT / "scripts" / "prepare_bayo3_shaders.py"),
            "--game-dir",
            str(effective_game_dir),
            "--out-dir",
            str(resolved_shaders_dir),
        ]
        if jobs:
            shader_cmd.extend(["--jobs", str(jobs)])
        _run_logged(shader_cmd, cwd=sub_cwd, env=env, log_cb=log_cb)

    write_bayo3_ini(
        title_dir / INI_NAME,
        res=res,
        fps_cap=hz,
        fps_hud=fps_hud,
        fps_hud_pos=fps_hud_pos,
        audio_volume=audio_volume,
    )
    (title_dir / DATA_ROOT_MARKER_NAME).write_text(f"{remote_data_root}\n", encoding="utf-8", newline="\n")

    generate_port_artwork(title_dir / "sce_sys", options=artwork_options)
    generate_ps5_home_dds(title_dir / "sce_sys", options=artwork_options)

    if not eboot_only and include_prompts and DEFAULT_PS_PROMPTS_MOD is not None:
        ensure_default_ps_prompts_mod(
            title_dir / "mods",
            spec=DEFAULT_PS_PROMPTS_MOD,
            progress_cb=lambda _pct, msg: _log(msg),
        )

    if not eboot_only and build_ffpkg_out is not None:
        _log(f"Packing ShadowMountPlus .ffpkg -> {build_ffpkg_out}...")
        build_ffpkg(
            title_dir,
            game_dir=effective_game_dir,
            shader_cache_dir=resolved_shaders_dir if include_shaders else None,
            out_ffpkg=build_ffpkg_out,
            progress_cb=log_cb,
        )
    elif not eboot_only:
        stage_loose_data_dir(
            title_dir,
            effective_game_dir,
            resolved_shaders_dir,
            include_shaders=include_shaders,
            log_cb=_log,
        )

    return title_dir / "eboot.bin"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m builder.cli",
        description=f"{APP_NAME} — Bilingual ES/EN CLI for {APP_TITLE} ({TITLE_ID}).",
    )
    parser.add_argument("--lang", choices=("en", "es"), default="en", help="UI language (en|es).")
    parser.add_argument("--check", action="store_true", help="Verify SDK, upstream, harness, ufs2tool, and caps.")
    parser.add_argument("--show-layout", action="store_true", help=f"Print <storage>/homebrew/{TITLE_ID}/ and <storage>/{DATA_SLUG}/ tree.")
    parser.add_argument("--build", action="store_true", help=f"Run full PS5 Vulkan build, {INI_NAME}, and artwork.")
    parser.add_argument("--eboot-only", action="store_true", help="Fast Update: compile eboot.bin + .ini + sce_sys only (skip shaders/RomFS/.ffpkg).")
    parser.add_argument("--build-ffpkg", action="store_true", help=f"Also pack {TITLE_ID}.ffpkg (ShadowMountPlus all-in-one).")
    parser.add_argument("--ffpkg-out", type=Path, default=None, help="Explicit output path for generated .ffpkg image.")
    parser.add_argument("--deploy-ftp", metavar="IP", default=None, help="Deploy bundle to PS5 IP over passive FTP.")
    parser.add_argument("--deploy-ffpkg", action="store_true", help=f"Upload {TITLE_ID}.ffpkg over passive FTP instead of loose folders.")
    parser.add_argument("--port", type=int, default=2121, help="PS5 ftpsrv port (default: 2121).")
    parser.add_argument("--dry-run", action="store_true", help="Plan FTP deploy without opening any connection.")
    parser.add_argument("--force", action="store_true", help="Re-upload files even if remote SIZE matches.")
    parser.add_argument("--include-shaders", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--include-game", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--include-prompts", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--prompts-layout", choices=("western", "nintendo"), default="western")
    parser.add_argument("--game-dir", type=Path, default=None, help="Game dump folder or container/archive file.")
    parser.add_argument("--game-file", type=Path, default=None, help="Alias for --game-dir when passing a file.")
    parser.add_argument("--keys", type=Path, default=None, help="Optional prod.keys path (for encrypted .xci/.nsp).")
    parser.add_argument("--title-dir", type=Path, default=None, help=f"Staged {TITLE_ID} output directory.")
    parser.add_argument("--prompts-dir", type=Path, default=None, help="Optional prompts directory.")
    parser.add_argument("--shaders-dir", type=Path, default=None, help="Prepared PS5 SPIR-V directory.")
    parser.add_argument("--res", choices=SUPPORTED_RESOLUTIONS, default=DEFAULT_RES)
    parser.add_argument("--hz", type=int, choices=(30, 60), default=DEFAULT_FPS_CAP, help="Target FPS cap (60 default or 30).")
    parser.add_argument("--frame-gen", choices=("off",), default="off", help=argparse.SUPPRESS)
    parser.add_argument("--fps-hud", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--hud-pos", choices=SUPPORTED_HUD_POSITIONS, default=DEFAULT_HUD_POS)
    parser.add_argument("--audio-volume", type=int, default=100)
    parser.add_argument("--storage", choices=SUPPORTED_STORAGE_ROOTS, default="/data")
    parser.add_argument("--jobs", type=int, default=None, help="Parallel compile jobs for --build.")
    parser.add_argument("--cover-image", type=Path, default=None, help="Optional user-supplied cover image.")
    parser.add_argument("--logo-image", type=Path, default=None, help="Optional user-supplied transparent logo image.")
    parser.add_argument("--generate-artwork", action="store_true", help="Generate/update sce_sys artwork without rebuilding eboot.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    t = MESSAGES[args.lang]

    title_dir = args.title_dir if args.title_dir is not None else default_title_dir()
    using_custom_title = title_dir.resolve() != default_title_dir().resolve()
    prompts_dir = (
        args.prompts_dir
        if args.prompts_dir is not None
        else ((title_dir / prompts_dir_name_for_layout(args.prompts_layout)) if using_custom_title else default_cli_prompts_dir(args.prompts_layout))
    )
    shaders_dir = args.shaders_dir if args.shaders_dir is not None else (title_dir / "spirv")
    ffpkg_target = args.ffpkg_out or ((title_dir.parent / f"{TITLE_ID}.ffpkg") if (args.build_ffpkg or args.deploy_ffpkg) else None)

    artwork_opts: ArtworkOptions | None = None
    if args.cover_image is not None or args.logo_image is not None:
        artwork_opts = ArtworkOptions(cover_image=args.cover_image, logo_image=args.logo_image)

    ran_action = False
    if args.generate_artwork:
        ran_action = True
        written = generate_port_artwork(title_dir / "sce_sys", options=artwork_opts)
        dds_written = generate_ps5_home_dds(title_dir / "sce_sys", options=artwork_opts)
        all_names = sorted(list(written.keys()) + list(dds_written.keys()))
        print(f"Artwork written to {title_dir / 'sce_sys'}: {', '.join(all_names)}")

    if args.check:
        ran_action = True
        report, rc = format_check_report(collect_readiness(), lang=args.lang)
        print(report)
        if rc != 0 and not (args.show_layout or args.build or args.deploy_ftp is not None):
            return rc

    if args.show_layout:
        ran_action = True
        print(format_layout(lang=args.lang, storage_root=args.storage))

    if args.build:
        ran_action = True
        env_game = env_get("GAME_DIR")
        game_dir = args.game_file or args.game_dir or (Path(env_game) if env_game else None)
        if game_dir is None:
            print(t["need_game_dir"], file=sys.stderr)
            return 2
        if is_appimage_mode():
            missing_env = False
            sdk_dir = resolve_sdk_dir()
            upstream_root = resolve_upstream_root()
            if not _is_valid_sdk(sdk_dir):
                print(t["need_sdk_env"].format(path=sdk_dir), file=sys.stderr)
                missing_env = True
            if not _is_valid_upstream(upstream_root):
                print(t["need_upstream_env"].format(path=upstream_root), file=sys.stderr)
                missing_env = True
            if missing_env:
                return 2
        eboot = run_build_pipeline(
            game_dir=game_dir,
            title_dir=title_dir,
            res=args.res,
            hz=args.hz,
            frame_gen="off",
            fps_hud=args.fps_hud,
            fps_hud_pos=args.hud_pos,
            audio_volume=args.audio_volume,
            storage_root=args.storage,
            include_prompts=args.include_prompts,
            prompts_layout=args.prompts_layout,
            prompts_dir=prompts_dir,
            include_shaders=args.include_shaders,
            shaders_dir=shaders_dir,
            jobs=args.jobs,
            artwork_options=artwork_opts,
            keys_path=args.keys,
            build_ffpkg_out=ffpkg_target if (args.build_ffpkg and not args.eboot_only) else None,
            eboot_only=args.eboot_only,
            log_cb=print,
        )
        print(f"{t['build_done']} {eboot}")
        if args.build_ffpkg and ffpkg_target is not None:
            print(f"{t['ffpkg_done']} {ffpkg_target}")

    if args.deploy_ftp is not None or args.dry_run:
        ran_action = True
        if args.deploy_ffpkg:
            result = deploy_ffpkg(
                host=args.deploy_ftp or "",
                port=args.port,
                ffpkg_path=ffpkg_target,
                storage_root=args.storage,
                dry_run=args.dry_run,
                progress_cb=print,
            )
        else:
            env_game = env_get("GAME_DIR")
            game_dir = args.game_file or args.game_dir or (Path(env_game) if env_game else None)
            result = deploy_full_title(
                host=args.deploy_ftp or "",
                port=args.port,
                title_dir=title_dir,
                storage_root=args.storage,
                prompts_dir=prompts_dir,
                prompts_layout=args.prompts_layout,
                shader_cache_dir=shaders_dir,
                game_dir=game_dir,
                include_shaders=args.include_shaders,
                include_prompts=args.include_prompts,
                include_game=args.include_game,
                force=args.force,
                dry_run=args.dry_run,
                progress_cb=print,
            )
        print(
            f"{t['deploy_done']}: dry_run={result.dry_run}, "
            f"uploaded={len(result.uploaded)}, skipped={len(result.skipped)}"
        )
        if args.include_prompts and DEFAULT_PS_PROMPTS_MOD is not None and not args.dry_run and args.deploy_ftp:
            prompts_mod_dir = title_dir / "mods" / str(DEFAULT_PS_PROMPTS_MOD.get("mod_name") or "")
            if (prompts_mod_dir / "romfs").is_dir():
                try:
                    upload_mod_folder(
                        args.deploy_ftp,
                        prompts_mod_dir,
                        mod_name=prompts_mod_dir.name,
                        port=args.port,
                        storage_root=args.storage,
                        progress_cb=print,
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"[warn] Optional PlayStation button prompts FTP upload skipped: {exc}")

    if not ran_action:
        print(t["no_action"], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
