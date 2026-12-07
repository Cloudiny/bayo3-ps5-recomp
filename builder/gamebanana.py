# bayo3-ps5-recomp — GameBanana API v11 mod browser, archive validator & RomFS stager.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Browse, preview, download, validate, and stage GameBanana RomFS mods (ID 16474 by default)."""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from builder import APP_NAME, GAMEBANANA_GAME_ID, __version__

GB_API_ROOT = "https://gamebanana.com/apiv11"
DEFAULT_GAMEBANANA_GAME_ID = GAMEBANANA_GAME_ID or 17404
USER_AGENT = f"{APP_NAME}/{__version__}"

SORT_OPTIONS: tuple[str, ...] = (
    "default",
    "new",
    "updated",
)
_SORT_ALIASES: dict[str, str] = {
    "default": "default",
    "new": "new",
    "updated": "updated",
    "generic_mostdownloaded": "default",
    "generic_mostliked": "default",
    "generic_newest": "new",
}

FORBIDDEN_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".exe",
        ".dll",
        ".asi",
        ".so",
        ".prx",
        ".pchtxt",
        ".ips",
        ".nso",
        ".nro",
        ".nsp",
        ".xci",
        ".fx",
        ".hlsl",
    }
)
FORBIDDEN_FILENAMES: frozenset[str] = frozenset(
    {
        "main",
        "main.npdm",
        "sdk",
        "rtld",
        "subsdk0",
        "subsdk1",
        "subsdk2",
        "dxgi.ini",
        "reshade.ini",
        "reshadepreset.ini",
    }
)
BAYO3_ROMFS_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pkz",
        ".dat",
        ".dtt",
        ".wmb",
        ".wtb",
        ".bnk",
        ".wem",
        ".bxm",
        ".eff",
        ".est",
        ".mot",
        ".bin",
        ".tex",
        ".dds",
        ".webm",
    }
)
BAYO3_ROMFS_DIR_MARKERS: frozenset[str] = frozenset(
    {"romfs", "effect", "model", "sound", "movie", "font", "shader", "stage"}
)

_TAG_RE = re.compile(r"<[^>]+>")


class IncompatibleModError(ValueError):
    """Raised when a mod contains Switch ExeFS patches, Windows DLLs, ReShade, or unsafe paths."""


@dataclass
class GameBananaMod:
    mod_id: int
    name: str
    submitter: str = ""
    category: str = ""
    downloads: int = 0
    likes: int = 0
    views: int = 0
    thumb_url: str = ""
    profile_url: str = ""
    date_updated: int = 0


@dataclass
class GameBananaFile:
    file_id: int
    filename: str
    filesize: int
    download_url: str
    description: str = ""
    md5: str = ""


@dataclass
class GameBananaModDetail:
    mod: GameBananaMod
    description_html: str = ""
    description_text: str = ""
    preview_urls: list[str] = field(default_factory=list)
    files: list[GameBananaFile] = field(default_factory=list)


def _http_get_bytes(url: str, *, timeout: float = 20.0) -> bytes:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def _http_get_json(url: str, *, timeout: float = 20.0) -> Any:
    raw = _http_get_bytes(url, timeout=timeout)
    return json.loads(raw.decode("utf-8", errors="replace"))


def _strip_html(raw_html: str) -> str:
    text = raw_html.replace("<br>", "\n").replace("<br/>", "\n").replace("<br />", "\n")
    text = text.replace("</p>", "\n\n").replace("</li>", "\n")
    text = _TAG_RE.sub("", text)
    return html.unescape(text).strip()


def _extract_preview_images(media_obj: Any) -> list[str]:
    if not isinstance(media_obj, dict):
        return []
    images = media_obj.get("_aImages")
    if not isinstance(images, list):
        return []
    urls: list[str] = []
    for item in images:
        if not isinstance(item, dict):
            continue
        base = str(item.get("_sBaseUrl", "")).rstrip("/")
        fname = str(item.get("_sFile", "")).lstrip("/")
        if not fname:
            fname = str(item.get("_sFile530", "") or item.get("_sFile220", "")).lstrip("/")
        if base and fname:
            urls.append(f"{base}/{fname}")
    return urls


def _extract_thumb_url(record: dict[str, Any]) -> str:
    media = record.get("_aPreviewMedia")
    if isinstance(media, dict):
        imgs = media.get("_aImages")
        if isinstance(imgs, list) and imgs:
            first = imgs[0]
            if isinstance(first, dict):
                base = str(first.get("_sBaseUrl", "")).rstrip("/")
                fname = (
                    str(first.get("_sFile530", ""))
                    or str(first.get("_sFile220", ""))
                    or str(first.get("_sFile", ""))
                ).lstrip("/")
                if base and fname:
                    return f"{base}/{fname}"
    return ""


def _parse_mod_record(record: dict[str, Any]) -> GameBananaMod:
    sub = record.get("_aSubmitter")
    sub_name = str(sub.get("_sName", "")) if isinstance(sub, dict) else ""
    cat = record.get("_aRootCategory") or record.get("_aCategory")
    cat_name = str(cat.get("_sName", "")) if isinstance(cat, dict) else ""
    return GameBananaMod(
        mod_id=int(record.get("_idRow", 0) or 0),
        name=str(record.get("_sName", "Untitled Mod")),
        submitter=sub_name,
        category=cat_name,
        downloads=int(record.get("_nDownloadCount", 0) or 0),
        likes=int(record.get("_nLikeCount", 0) or 0),
        views=int(record.get("_nViewCount", 0) or 0),
        thumb_url=_extract_thumb_url(record),
        profile_url=str(record.get("_sProfileUrl", "")),
        date_updated=int(record.get("_tsDateUpdated", record.get("_tsDateModified", 0)) or 0),
    )


def fetch_mods(
    game_id: int = DEFAULT_GAMEBANANA_GAME_ID,
    *,
    search: str = "",
    sort: str = "default",
    page: int = 1,
    per_page: int = 24,
) -> list[GameBananaMod]:
    """Query GameBanana API v11 Subfeed or Search for *game_id* mods."""
    del per_page
    gid = int(game_id or 0)
    if gid <= 0:
        raise ValueError("GameBanana Game ID is not configured.")
    norm_sort = _SORT_ALIASES.get((sort or "").strip().lower(), "default")
    clean_query = (search or "").strip()
    if clean_query:
        params: dict[str, str] = {
            "_sModelName": "Mod",
            "_idGameRow": str(gid),
            "_sOrder": "best_match",
            "_nPage": str(max(1, int(page))),
            "_sSearchString": clean_query,
        }
        url = f"{GB_API_ROOT}/Util/Search/Results?{urllib.parse.urlencode(params)}"
    else:
        params = {
            "_nPage": str(max(1, int(page))),
            "_sSort": norm_sort,
            "_csvModelInclusions": "Mod",
        }
        url = f"{GB_API_ROOT}/Game/{gid}/Subfeed?{urllib.parse.urlencode(params)}"

    payload = _http_get_json(url)
    records = payload.get("_aRecords", []) if isinstance(payload, dict) else []
    mods: list[GameBananaMod] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        mod = _parse_mod_record(rec)
        if mod.mod_id > 0:
            mods.append(mod)
    return mods


def fetch_mod_detail(mod_id: int) -> GameBananaModDetail:
    """Fetch full description, screenshot gallery URLs, and files for *mod_id*."""
    url = f"{GB_API_ROOT}/Mod/{int(mod_id)}/ProfilePage"
    data = _http_get_json(url)
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected GameBanana response for mod {mod_id}")

    mod = _parse_mod_record(data)
    if mod.mod_id <= 0:
        mod.mod_id = int(mod_id)

    desc_html = str(data.get("_sText", "") or data.get("_sDescription", ""))
    previews = _extract_preview_images(data.get("_aPreviewMedia"))
    if not previews and mod.thumb_url:
        previews = [mod.thumb_url]

    files: list[GameBananaFile] = []
    raw_files = data.get("_aFiles")
    if isinstance(raw_files, list):
        for item in raw_files:
            if not isinstance(item, dict):
                continue
            dl_url = str(item.get("_sDownloadUrl", "")).strip()
            if not dl_url:
                continue
            files.append(
                GameBananaFile(
                    file_id=int(item.get("_idRow", 0) or 0),
                    filename=str(item.get("_sFile", "mod.zip")),
                    filesize=int(item.get("_nFilesize", 0) or 0),
                    download_url=dl_url,
                    description=str(item.get("_sDescription", "")),
                    md5=str(item.get("_sMd5Checksum", "")),
                )
            )

    return GameBananaModDetail(
        mod=mod,
        description_html=desc_html,
        description_text=_strip_html(desc_html),
        preview_urls=previews,
        files=files,
    )


def fetch_image_bytes(url: str) -> bytes:
    """Download preview/thumbnail image bytes cleanly over HTTP(S)."""
    return _http_get_bytes(url, timeout=15.0)


def _sanitize_mod_slug(name: str) -> str:
    slug = "".join(ch if (ch.isalnum() or ch in "-_ ") else "_" for ch in (name or "").strip())
    slug = "_".join(slug.split()).strip("_.")
    return (slug[:64] or "gb_mod")


def _safe_extract_zip(archive: Path, dest: Path) -> None:
    dest_resolved = dest.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "r") as zf:
        for info in zf.infolist():
            member_name = info.filename.replace("\\", "/")
            if member_name.startswith("/") or "\x00" in member_name:
                raise IncompatibleModError(f"Unsafe archive entry path: {info.filename!r}")
            # Reject Unix symlink mode bits in Zip external attributes
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise IncompatibleModError(f"Symlink entries are not permitted in mods: {info.filename!r}")
            target = (dest_resolved / member_name).resolve()
            if target != dest_resolved and dest_resolved not in target.parents:
                raise IncompatibleModError(f"Zip Slip traversal blocked: {info.filename!r}")
        zf.extractall(dest_resolved)


def _extract_archive(archive: Path, dest: Path) -> None:
    low = archive.name.lower()
    if low.endswith(".zip"):
        _safe_extract_zip(archive, dest)
        return

    tool = shutil.which("7z") or shutil.which("7za") or shutil.which("bsdtar")
    if not tool:
        raise IncompatibleModError(
            f"Archive {archive.name!r} requires 7z or bsdtar on PATH to unpack."
        )
    dest.mkdir(parents=True, exist_ok=True)
    if Path(tool).name.startswith("7z"):
        proc = subprocess.run(
            [tool, "x", "-y", "-snld", f"-o{dest}", str(archive)],
            capture_output=True,
            text=True,
        )
    else:
        proc = subprocess.run(
            [tool, "-xf", str(archive), "-C", str(dest)],
            capture_output=True,
            text=True,
        )
    if proc.returncode != 0:
        raise IncompatibleModError(
            f"Failed unpacking {archive.name}: {(proc.stderr or proc.stdout).strip()}"
        )


def _strip_single_wrappers(root: Path) -> Path:
    cur = root
    for _ in range(4):
        if not cur.is_dir():
            break
        entries = [p for p in cur.iterdir() if p.name not in ("__MACOSX", ".DS_Store")]
        if len(entries) == 1 and entries[0].is_dir():
            name_low = entries[0].name.lower()
            if name_low in ("romfs", "extract"):
                break
            cur = entries[0]
            continue
        break
    return cur


def _validate_extracted_mod_tree(root: Path) -> None:
    root_resolved = root.resolve()
    has_files = False
    for path in root.rglob("*"):
        if path.is_symlink():
            raise IncompatibleModError(f"Symbolic links are not allowed in PS5 mods: {path.name}")
        if path.is_dir():
            if path.name.lower() == "exefs":
                raise IncompatibleModError(
                    "ExeFS code mods cannot run on PS5 static recompilation; only RomFS mods are supported."
                )
            continue
        if not path.is_file():
            continue
        real_p = path.resolve()
        if root_resolved not in real_p.parents:
            raise IncompatibleModError(f"Path escapes extraction sandbox: {path.name}")

        rel_low = path.relative_to(root).as_posix().lower()
        if rel_low.startswith("exefs/") or "/exefs/" in rel_low:
            raise IncompatibleModError(
                "ExeFS code mods cannot run on PS5 static recompilation; only RomFS mods are supported."
            )
        fname_low = path.name.lower()
        if fname_low in FORBIDDEN_FILENAMES or path.suffix.lower() in FORBIDDEN_EXTENSIONS:
            raise IncompatibleModError(
                f"Incompatible binary/code/ReShade file detected ({path.name}). Only RomFS asset mods are supported."
            )
        if fname_low in (".ds_store", "thumbs.db"):
            continue
        has_files = True

    if not has_files:
        raise IncompatibleModError("Archive contains no installable RomFS files.")


def _find_romfs_roots(root: Path) -> list[Path]:
    """Locate explicit ``extract/romfs`` or ``romfs`` directories inside an unpacked mod tree."""
    found: list[Path] = []
    for p in sorted(root.rglob("*")):
        if not p.is_dir():
            continue
        if p.name.lower() == "romfs":
            if not any(parent in found for parent in p.parents):
                found.append(p)
    return found


def _looks_like_bayo3_romfs(root: Path) -> bool:
    for p in root.rglob("*"):
        if p.is_dir() and p.name.lower() in BAYO3_ROMFS_DIR_MARKERS:
            return True
        if p.is_file() and p.suffix.lower() in BAYO3_ROMFS_EXTENSIONS:
            return True
    return False


def stage_unpacked_mod_tree(
    unpacked_root: Path,
    dest_mods_dir: Path,
    *,
    mod_name: str,
    meta: dict[str, Any] | None = None,
) -> Path:
    """Validate and stage an already-extracted mod folder into ``<dest_mods_dir>/<slug>/romfs/...``."""
    _validate_extracted_mod_tree(unpacked_root)
    payload_root = _strip_single_wrappers(unpacked_root)
    if not _looks_like_bayo3_romfs(payload_root):
        # Still allow general asset mods (textures/models/archives) while skipping readme-only archives
        non_doc = [
            p
            for p in payload_root.rglob("*")
            if p.is_file() and p.suffix.lower() not in (".txt", ".md", ".url", ".html")
        ]
        if not non_doc:
            raise IncompatibleModError(
                "No Bayonetta 3 RomFS files (.pkz/.dat/.dtt/.wmb/.wtb/.bnk/.wem/.bxm) found in archive."
            )

    slug = _sanitize_mod_slug(mod_name)
    dest_mods_dir = Path(dest_mods_dir)
    dest_mods_dir.mkdir(parents=True, exist_ok=True)
    mod_out = dest_mods_dir / slug
    tmp_out = dest_mods_dir / f".{slug}.staging.{os.getpid()}"
    if tmp_out.exists():
        shutil.rmtree(tmp_out)
    romfs_out = tmp_out / "romfs"
    romfs_out.mkdir(parents=True, exist_ok=True)

    romfs_roots = _find_romfs_roots(payload_root)
    copied = 0
    if romfs_roots:
        for rr in romfs_roots:
            for item in sorted(rr.rglob("*")):
                if not item.is_file():
                    continue
                rel = item.relative_to(rr)
                dst = romfs_out / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dst)
                copied += 1
    else:
        for item in sorted(payload_root.rglob("*")):
            if not item.is_file():
                continue
            if item.name.lower() in (".ds_store", "thumbs.db"):
                continue
            if "__MACOSX" in item.parts:
                continue
            rel = item.relative_to(payload_root)
            dst = romfs_out / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst)
            copied += 1

    if copied == 0:
        shutil.rmtree(tmp_out, ignore_errors=True)
        raise IncompatibleModError("Archive produced zero installable mod files.")

    if meta:
        (tmp_out / ".gb_meta.json").write_text(
            json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    if mod_out.exists():
        shutil.rmtree(mod_out)
    os.replace(tmp_out, mod_out)
    return mod_out


def download_and_stage_mod(
    mod_file: GameBananaFile,
    dest_mods_dir: Path,
    *,
    mod_name: str,
    mod_id: int = 0,
    progress_cb: Callable[[int, str], None] | None = None,
) -> Path:
    """Download *mod_file*, validate against ExeFS/ReShade/Zip Slip, and stage for ``hle_fs::scan_mods``."""
    emit = progress_cb or (lambda _p, _m: None)
    parsed = urllib.parse.urlparse(mod_file.download_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported download URL: {mod_file.download_url!r}")

    with tempfile.TemporaryDirectory(prefix="gb_mod_") as td:
        td_path = Path(td)
        safe_fname = Path(mod_file.filename or "mod.zip").name
        archive_path = td_path / safe_fname
        emit(15, f"[mods] Downloading {safe_fname} ...")

        req = urllib.request.Request(
            mod_file.download_url, headers={"User-Agent": USER_AGENT}
        )
        with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310
            total = int(resp.headers.get("Content-Length", "0") or mod_file.filesize or 0)
            downloaded = 0
            with archive_path.open("wb") as fp:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fp.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = 15 + min(50, int(downloaded * 50 / total))
                        emit(pct, f"[mods] Downloading {safe_fname} ({downloaded / (1024**2):.1f} MiB)...")

        emit(70, f"[mods] Validating and unpacking {safe_fname} ...")
        unpack_dir = td_path / "unpacked"
        _extract_archive(archive_path, unpack_dir)

        emit(85, f"[mods] Staging RomFS overlay -> {mod_name} ...")
        return stage_unpacked_mod_tree(
            unpack_dir,
            dest_mods_dir,
            mod_name=mod_name,
            meta={
                "mod_id": mod_id,
                "name": mod_name,
                "filename": safe_fname,
                "game_id": DEFAULT_GAMEBANANA_GAME_ID,
            },
        )
