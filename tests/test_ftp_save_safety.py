# bayo3-ps5-recomp — Tests for PS5 FTP save protection across all 4 drives & Mods CRUD.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ensure saves/, user/save*, users.txt are never writable/deletable and Mods CRUD stays in mods/."""

from __future__ import annotations

import ftplib
from pathlib import Path

import pytest

from builder import DATA_SLUG, ftp_deploy


class _FakeModFtp:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/", "/data", "/mnt", "/mnt/ext1", "/mnt/ext0", "/mnt/usb0"}
        self.deleted: list[str] = []
        self.rmds: list[str] = []

    def connect(self, host: str, port: int, timeout: float | None = None) -> None:
        pass

    def login(self, user: str = "", passwd: str = "") -> None:
        pass

    def set_pasv(self, val: bool) -> None:
        pass

    def quit(self) -> None:
        pass

    def close(self) -> None:
        pass

    def mkd(self, d: str) -> str:
        self.dirs.add(d)
        return d

    def cwd(self, d: str) -> None:
        if d not in self.dirs:
            raise ftplib.error_perm(f"550 No dir: {d}")

    def storbinary(self, cmd: str, fp: object, blocksize: int = 8192) -> None:
        remote = cmd[5:]
        self.files[remote] = fp.read()  # type: ignore[attr-defined]

    def delete(self, path: str) -> None:
        if path in self.files:
            self.files.pop(path)
            self.deleted.append(path)
        else:
            raise ftplib.error_perm(f"550 Not file: {path}")

    def rmd(self, d: str) -> None:
        self.dirs.discard(d)
        self.rmds.append(d)

    def sendcmd(self, cmd: str) -> str:
        return "200 OK"

    def retrlines(self, cmd: str, cb: object) -> None:
        target = cmd[len("LIST ") :].rstrip("/")
        seen_sub: set[str] = set()
        for fpath in sorted(self.files):
            if fpath.startswith(target + "/"):
                rest = fpath[len(target) + 1 :]
                head = rest.split("/", 1)[0]
                if "/" in rest and head not in seen_sub:
                    seen_sub.add(head)
                    cb(f"drwxr-xr-x 1 root wheel 0 Jan 1 00:00 {head}")  # type: ignore[operator]
                elif "/" not in rest:
                    cb(f"-rw-r--r-- 1 root wheel {len(self.files[fpath])} Jan 1 00:00 {head}")  # type: ignore[operator]
        for d in sorted(self.dirs):
            if d.startswith(target + "/"):
                rest = d[len(target) + 1 :]
                head = rest.split("/", 1)[0]
                if "/" not in rest and head not in seen_sub:
                    seen_sub.add(head)
                    cb(f"drwxr-xr-x 1 root wheel 0 Jan 1 00:00 {head}")  # type: ignore[operator]


@pytest.mark.parametrize("root", ftp_deploy.SUPPORTED_STORAGE_ROOTS)
@pytest.mark.parametrize(
    "rel_protected",
    [
        "saves",
        "saves/slot0.bin",
        "user/save",
        "user/save/SaveData00.dat",
        "user/save_backup/data",
        "user/users.txt",
        "users.txt",
    ],
)
def test_protected_save_and_user_paths_blocked_on_all_drives(root: str, rel_protected: str) -> None:
    remote = f"{root}/{DATA_SLUG}/{rel_protected}"
    assert ftp_deploy.is_protected_save_path(remote) is True
    with pytest.raises(ftp_deploy.ProtectedSavePathError):
        ftp_deploy._assert_writable_remote(remote)


def test_ftp_mods_crud_upload_list_delete_strictly_in_mods_dir(tmp_path: Path) -> None:
    local_mod = tmp_path / "CoolMod"
    (local_mod / "romfs" / "pl").mkdir(parents=True)
    (local_mod / "romfs" / "pl" / "pl0000.dat").write_bytes(b"MODDAT")

    fake_ftp = _FakeModFtp()
    uploaded = ftp_deploy.upload_mod_folder(
        "10.0.0.195",
        local_mod,
        storage_root="/mnt/ext1",
        ftp_factory=lambda: fake_ftp,
    )
    assert uploaded == [f"/mnt/ext1/{DATA_SLUG}/mods/CoolMod/romfs/pl/pl0000.dat"]

    mods = ftp_deploy.list_remote_mods("10.0.0.195", storage_root="/mnt/ext1", ftp_factory=lambda: fake_ftp)
    assert [m["name"] for m in mods] == ["CoolMod"]
    assert mods[0]["is_dir"] is True

    removed = ftp_deploy.delete_remote_mod("10.0.0.195", "CoolMod", storage_root="/mnt/ext1", ftp_factory=lambda: fake_ftp)
    assert removed >= 1
    assert f"/mnt/ext1/{DATA_SLUG}/mods/CoolMod/romfs/pl/pl0000.dat" not in fake_ftp.files

    for bad_name in ("", ".", "..", "../user/save", "foo/bar"):
        with pytest.raises(ValueError):
            ftp_deploy.delete_remote_mod("10.0.0.195", bad_name, storage_root="/mnt/ext1", ftp_factory=lambda: fake_ftp)
