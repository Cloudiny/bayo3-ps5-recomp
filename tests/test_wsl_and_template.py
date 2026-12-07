# bayo3-ps5-recomp — Tests for WSL2 supervisor, Windows builder ZIP layout & Docker stripper.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate dynamic WSL supervisor actions, rootfs resolution, tar cleaning, and Windows LIEF."""

from __future__ import annotations

import json
import tarfile
from pathlib import Path
from unittest import mock

import pytest

from builder import TITLE_ID, bundled_sdk, wsl_backend, wsl_supervisor
from scripts import make_windows_builder, prepare_private_wsl_image


def test_wsl_backend_rejects_foreign_unc_and_forwards_action() -> None:
    wsl_backend.validate_host_path(f"\\\\wsl$\\{wsl_backend.DISTRO}\\tmp\\out")
    with pytest.raises(ValueError):
        wsl_backend.validate_host_path("\\\\wsl.localhost\\Ubuntu-24.04\\home\\user\\dump")

    sup_src = (Path(__file__).resolve().parent.parent / "builder" / "wsl_supervisor.py").read_text(encoding="utf-8")
    assert 'data.get("action", "build")' in sup_src
    assert 'if action not in ("build", "ffpkg")' in sup_src


def test_wsl_supervisor_forwards_ffpkg_action(tmp_path: Path) -> None:
    out_root = tmp_path / "Out"
    title_dir = out_root / TITLE_ID
    title_dir.mkdir(parents=True)
    cancel_file = tmp_path / "cancel.txt"
    seen_cmd: list[str] = []

    def _fake_popen(cmd: list[str], **_kwargs: object) -> mock.Mock:
        seen_cmd.extend(cmd)
        m = mock.Mock()
        m.stdin = mock.Mock()
        m.poll.return_value = 0
        m.wait.return_value = 0
        return m

    with mock.patch("subprocess.Popen", side_effect=_fake_popen):
        rc = wsl_supervisor.supervise(
            {"title_dir": str(title_dir)},
            cancel_file,
            convert=lambda p: Path(p),
            action="ffpkg",
        )
    assert rc == 0
    assert seen_cmd[-1] == "ffpkg"


def test_docker_export_stripper_removes_dockerenv_and_hosts(tmp_path: Path) -> None:
    raw = tmp_path / "raw.tar"
    clean = tmp_path / "clean.tar"
    with tarfile.open(raw, "w") as tf:
        for name in (".dockerenv", "etc/hosts", "etc/resolv.conf", "etc/bayo3-builder-image"):
            ti = tarfile.TarInfo(name)
            data = b"bayo3-builder-image-v2\n"
            ti.size = len(data)
            tf.addfile(ti, fileobj=__import__("io").BytesIO(data))

    prepare_private_wsl_image._strip_docker_export(raw, clean)
    with tarfile.open(clean, "r") as tf:
        names = tf.getnames()
    assert ".dockerenv" not in names
    assert "etc/hosts" not in names
    assert "etc/resolv.conf" not in names
    assert "etc/bayo3-builder-image" in names


def test_bundled_sdk_default_url_uses_v0_1_0() -> None:
    assert "releases/download/v0.1.0/ps5-kit-v1.tar.zst" in bundled_sdk.default_sdk_url()


def test_make_windows_builder_guards_win32_version_write() -> None:
    src = (Path(__file__).resolve().parent.parent / "scripts" / "make_windows_builder.py").read_text(encoding="utf-8")
    assert 'if sys.platform == "win32":' in src
    assert "lief.PE.parse" in src
