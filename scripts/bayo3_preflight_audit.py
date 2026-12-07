#!/usr/bin/env python3
# bayo3-ps5-recomp — Bayonetta 3 v1.2.0 Decrypted Dump Preflight Auditor (PPSA99204).
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify a decrypted Bayonetta 3 v1.2.0 Switch dump (ExeFS + RomFS) before PS5 codegen/build."""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_CONFIG = PROJECT_ROOT / "third_party" / "upstream" / "config" / "bayonetta3-1.2.0.json"

# Expected root_000.pkz SHA-256 for Bayonetta 3 v1.2.0 main program (01004a4010fea000)
EXPECTED_ROOT_PKZ_SHA256 = "87e7d717d1ced64d155d07e0b5197b2b24c08317b03c89d7ad49671699b2ce88"

PS5_VA_LAYOUT: dict[str, dict[str, str | int]] = {
    "modules": {"base": "0x2400000000", "size_mib": 512},
    "heap": {"base": "0x2500000000", "size_mib": 6144},
    "alias": {"base": "0x2800000000", "size_mib": 16384},
    "stack": {"base": "0x2C00000000", "size_mib": 4096},
    "kernel": {"base": "0x2E00000000", "size_mib": 4096},
    "thunk": {"base": "0x2F80000000", "size_mib": 1},
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(4 * 1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def load_upstream_manifest(config_path: Path = UPSTREAM_CONFIG) -> dict[str, Any]:
    if not config_path.is_file():
        raise FileNotFoundError(f"Missing vendored upstream manifest: {config_path}")
    return json.loads(config_path.read_text(encoding="utf-8"))


def verify_pkz_header(pkz_path: Path) -> dict[str, Any]:
    size = pkz_path.stat().st_size
    if size < 32:
        return {"ok": False, "error": "file smaller than 32-byte pkzl header"}
    with pkz_path.open("rb") as f:
        magic, version, declared, count, off, strings, alignment = struct.unpack("<4sIQ4I", f.read(32))
    ok = magic == b"pkzl" and version == 0x20000 and declared == size
    return {
        "ok": ok,
        "magic": magic.decode("ascii", errors="replace"),
        "version": hex(version),
        "declared_size": declared,
        "actual_size": size,
        "member_count": count,
        "alignment": alignment,
    }


def _find_dir_ci(parent: Path, name_lower: str) -> Path | None:
    if not parent.is_dir():
        return None
    exact = parent / name_lower
    if exact.is_dir():
        return exact
    try:
        for child in sorted(parent.iterdir()):
            if child.is_dir() and child.name.lower() == name_lower:
                return child
    except OSError:
        pass
    return None


def locate_exefs_romfs(dump_root: Path) -> tuple[Path | None, Path | None]:
    """Locate decrypted exefs/ and romfs/ directories (case-insensitive, prioritizing highest numeric update)."""
    candidates_exefs: list[tuple[int, Path]] = []
    candidates_romfs: list[tuple[int, Path]] = []

    if (ex := _find_dir_ci(dump_root, "exefs")) is not None:
        candidates_exefs.append((0, ex))
    if (rm := _find_dir_ci(dump_root, "romfs")) is not None:
        candidates_romfs.append((0, rm))

    for base_name in ("base", "01004a4010fea000"):
        sub = _find_dir_ci(dump_root, base_name)
        if sub is None:
            continue
        if (ex := _find_dir_ci(sub, "exefs")) is not None:
            candidates_exefs.append((1, ex))
        if (rm := _find_dir_ci(sub, "romfs")) is not None:
            candidates_romfs.append((1, rm))

    updates = _find_dir_ci(dump_root, "updates")
    if updates is not None:
        for child in updates.iterdir():
            if not child.is_dir():
                continue
            digits = "".join(ch for ch in child.name if ch.isdigit())
            ver = int(digits) if digits else 2
            if (ex := _find_dir_ci(child, "exefs")) is not None:
                candidates_exefs.append((10 + ver, ex))
            if (rm := _find_dir_ci(child, "romfs")) is not None:
                candidates_romfs.append((10 + ver, rm))

    exefs = max(candidates_exefs, key=lambda x: x[0])[1] if candidates_exefs else None
    romfs = max(candidates_romfs, key=lambda x: x[0])[1] if candidates_romfs else None
    return exefs, romfs


def audit_bayo3_dump(dump_root: Path, *, check_hashes: bool = True) -> dict[str, Any]:
    manifest = load_upstream_manifest()
    exefs, romfs = locate_exefs_romfs(dump_root)
    report: dict[str, Any] = {
        "title": "Bayonetta 3",
        "switch_title_id": manifest["title_id"],
        "ps5_title_id": "PPSA99204",
        "expected_version": manifest["version"],
        "exefs": str(exefs) if exefs else None,
        "romfs": str(romfs) if romfs else None,
        "modules": {},
        "romfs_checks": {},
        "ps5_va_layout": PS5_VA_LAYOUT,
        "errors": [],
        "ok": False,
    }

    if exefs is None:
        report["errors"].append("Missing decrypted exefs/ directory (encrypted .xci/.nsp inputs are not accepted)")
    if romfs is None:
        report["errors"].append("Missing decrypted romfs/ directory")

    if exefs is not None:
        for mod_name, mod_meta in manifest["modules"].items():
            mod_path = exefs / mod_name
            if not mod_path.is_file() or mod_path.stat().st_size == 0:
                report["modules"][mod_name] = {"present": False, "sha256_ok": False}
                report["errors"].append(f"Missing or empty ExeFS module: {mod_name}")
                continue
            actual_sha = sha256_file(mod_path) if check_hashes else mod_meta["sha256"]
            sha_ok = actual_sha.lower() == mod_meta["sha256"].lower()
            report["modules"][mod_name] = {
                "present": True,
                "size": mod_path.stat().st_size,
                "sha256": actual_sha,
                "expected_sha256": mod_meta["sha256"],
                "sha256_ok": sha_ok,
            }
            if not sha_ok:
                report["errors"].append(
                    f"ExeFS/{mod_name} SHA-256 mismatch (expected Bayonetta 3 v1.2.0: {mod_meta['sha256'][:16]}...)"
                )

    if romfs is not None:
        marker = romfs / manifest.get("romfs_marker", "core_000.pkz")
        root_pkz = romfs / "root_000.pkz"
        report["romfs_checks"]["core_000.pkz"] = {"present": marker.is_file()}
        if not marker.is_file():
            report["errors"].append(f"Missing RomFS marker: {marker.name}")
        if root_pkz.is_file():
            hdr = verify_pkz_header(root_pkz)
            if check_hashes and hdr["ok"]:
                hdr["sha256"] = sha256_file(root_pkz)
                hdr["sha256_ok"] = hdr["sha256"].lower() == EXPECTED_ROOT_PKZ_SHA256
                if not hdr["sha256_ok"]:
                    report["errors"].append("RomFS/root_000.pkz SHA-256 does not match Bayonetta 3 v1.2.0")
            report["romfs_checks"]["root_000.pkz"] = hdr
            if not hdr["ok"]:
                report["errors"].append(f"Invalid PKZ header in root_000.pkz: {hdr}")
        else:
            report["romfs_checks"]["root_000.pkz"] = {"present": False}
            report["errors"].append("Missing RomFS shader archive: root_000.pkz")

    report["ok"] = len(report["errors"]) == 0
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Audit a decrypted Bayonetta 3 v1.2.0 Switch dump for PS5 porting.")
    ap.add_argument("dump_dir", type=Path, help="Path to decrypted Bayonetta 3 dump folder (containing exefs/ and romfs/)")
    ap.add_argument("--no-hash", action="store_true", help="Skip SHA-256 verification (faster structural check)")
    ap.add_argument("--json", action="store_true", help="Print machine-readable JSON report")
    args = ap.parse_args(argv)

    rep = audit_bayo3_dump(args.dump_dir.expanduser().resolve(), check_hashes=not args.no_hash)
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        status = "PASS" if rep["ok"] else "FAIL"
        print(f"[bayo3-preflight] {status} — {rep['title']} ({rep['switch_title_id']} -> {rep['ps5_title_id']})")
        print(f"  ExeFS: {rep['exefs']}")
        print(f"  RomFS: {rep['romfs']}")
        for mod, info in rep["modules"].items():
            print(f"  Module {mod:8s}: present={info.get('present')} sha256_ok={info.get('sha256_ok')}")
        for err in rep["errors"]:
            print(f"  ERROR: {err}", file=sys.stderr)
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
