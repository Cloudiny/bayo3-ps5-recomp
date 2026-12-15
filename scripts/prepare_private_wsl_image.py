#!/usr/bin/env python3
# bayo3-ps5-recomp — Build a clean, isolated Ubuntu 24.04 WSL2 rootfs image for Windows releases.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare `wsl-rootfs.tar`, `.sha256`, and `wsl-rootfs-packages.txt` without touching user distros."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from builder import APP_NAME, PORT_SLUG  # noqa: E402

WSL_USER = re.sub(r"[^a-z0-9_-]", "", PORT_SLUG.lower()) or "ps5builder"
MARKER = f"{WSL_USER}-builder-image-v2"
MARKER_PATH = f"/etc/{WSL_USER}-builder-image"
FACTORY_DISTRO = f"{APP_NAME}-Factory-v2"
DOCKER_BASE_IMAGE = "ubuntu:24.04"
VULKAN_HEADERS_TAG = "v1.4.363"
VULKAN_HEADERS_REPO = "https://github.com/KhronosGroup/Vulkan-Headers.git"
UBUNTU_WSL_URL = "https://cloud-images.ubuntu.com/wsl/releases/24.04/current/ubuntu-noble-wsl-amd64-24.04lts.rootfs.tar.gz"
UBUNTU_WSL_SUMS = "https://cloud-images.ubuntu.com/wsl/releases/24.04/current/SHA256SUMS"

STRIP_TAR_MEMBERS: frozenset[str] = frozenset(
    {
        ".dockerenv",
        "etc/hostname",
        "etc/hosts",
        "etc/resolv.conf",
    }
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(cmd: list[str], *, check: bool = True, **kwargs) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=check, text=True, **kwargs)


def _strip_docker_export(raw_tar: Path, clean_tar: Path) -> None:
    """Copy exported rootfs tar while stripping /.dockerenv, /etc/hosts, /etc/resolv.conf."""
    clean_tar.parent.mkdir(parents=True, exist_ok=True)
    tmp_tar = clean_tar.with_name(f".{clean_tar.name}.tmp.{os.getpid()}")
    with tarfile.open(raw_tar, "r:") as src, tarfile.open(tmp_tar, "w:") as dst:
        for member in src.getmembers():
            norm = member.name
            while norm.startswith("./"):
                norm = norm[2:]
            norm = norm.lstrip("/")
            if norm in STRIP_TAR_MEMBERS:
                continue
            fileobj = src.extractfile(member) if member.isfile() else None
            try:
                dst.addfile(member, fileobj=fileobj)
            finally:
                if fileobj is not None:
                    fileobj.close()
    os.replace(tmp_tar, clean_tar)


def _container_provision_script() -> str:
    return f"""set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \\
  build-essential clang lld ninja-build git curl ca-certificates \\
  tar zstd xz-utils unzip python3 python3-pip python3-venv python3-pil \\
  libvulkan-dev glslang-tools spirv-tools p7zip-full

if apt-cache show dotnet-sdk-10.0 >/dev/null 2>&1; then
  apt-get install -y --no-install-recommends dotnet-sdk-10.0
else
  curl -fsSL https://dot.net/v1/dotnet-install.sh -o /tmp/dotnet-install.sh
  chmod +x /tmp/dotnet-install.sh
  /tmp/dotnet-install.sh --channel 10.0 --install-dir /usr/share/dotnet
  ln -sf /usr/share/dotnet/dotnet /usr/bin/dotnet
  rm -f /tmp/dotnet-install.sh
fi

python3 -m pip install --no-cache-dir --break-system-packages \\
  capstone==5.0.6 lz4==4.4.4 zstandard Pillow

vk_checkout=$(mktemp -d /tmp/ps5-vulkan.XXXXXX)
git clone --depth 1 --branch {VULKAN_HEADERS_TAG} {VULKAN_HEADERS_REPO} "$vk_checkout"
rm -rf /usr/local/include/vulkan /usr/local/include/vk_video
cp -a "$vk_checkout/include/vulkan" /usr/local/include/
if [ -d "$vk_checkout/include/vk_video" ]; then
  cp -a "$vk_checkout/include/vk_video" /usr/local/include/
fi
mkdir -p /usr/local/share/doc/ps5-vulkan-headers
cp -a "$vk_checkout"/LICENSES "$vk_checkout"/README* /usr/local/share/doc/ps5-vulkan-headers/ || true
rm -rf "$vk_checkout"

python3 /tmp/ksrc/nxs_kraken.py --out /opt/bayo3-deps --source /tmp/ksrc/kraken/kraken.cpp
cat <<'CPP' >/tmp/vk_smoke.c
#include <vulkan/vulkan.h>
int main(void) {{ return 0; }}
CPP
gcc -I/usr/local/include /tmp/vk_smoke.c -o /tmp/vk_smoke && /tmp/vk_smoke
rm -f /tmp/vk_smoke.c /tmp/vk_smoke
python3 -c "import ctypes, capstone, lz4, zstandard, PIL; ctypes.CDLL('/opt/bayo3-deps/libooz_kraken.so'); print('deps ok')"

for tool in gcc g++ clang clang++ lld ninja tar zstd glslangValidator spirv-val spirv-opt dotnet; do
  command -v "$tool"
done
dotnet --list-runtimes | grep -q 'Microsoft.NETCore.App 10\\.'

if ! id -u {WSL_USER} >/dev/null 2>&1; then
  useradd -m -s /bin/bash {WSL_USER}
fi
printf '[user]\\ndefault={WSL_USER}\\n[automount]\\nenabled=true\\n' >/etc/wsl.conf
printf '%s\\n' '{MARKER}' >'{MARKER_PATH}'

dpkg-query -W -f='${{Package}}\\t${{Version}}\\n' | sort >/tmp/wsl-rootfs-packages.txt

rm -rf /tmp/ksrc /var/lib/apt/lists/* /var/cache/apt/archives/*.deb /root/.cache || true
truncate -s 0 /etc/machine-id
rm -f /etc/hostname /etc/hosts /etc/resolv.conf /root/.bash_history /home/{WSL_USER}/.bash_history || true
"""


def build_via_docker(*, out_dir: Path, work_dir: Path) -> tuple[Path, Path, Path]:
    if not shutil.which("docker"):
        raise RuntimeError("docker CLI not found on PATH.")
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    cname = f"bayo3_wsl_factory_{os.getpid()}"
    raw_tar = work_dir / "docker-raw-export.tar"
    clean_tar = out_dir / "wsl-rootfs.tar"
    sum_path = out_dir / "wsl-rootfs.tar.sha256"
    manifest_path = out_dir / "wsl-rootfs-packages.txt"

    try:
        _run(["docker", "run", "-d", "--name", cname, DOCKER_BASE_IMAGE, "sleep", "infinity"])
        _run(["docker", "exec", cname, "mkdir", "-p", "/tmp/ksrc/kraken"])
        _run(["docker", "cp", str(ROOT / "tools" / "nxshader" / "nxs_kraken.py"), f"{cname}:/tmp/ksrc/nxs_kraken.py"])
        for fname in ("kraken.cpp", "kraken_shim.cpp", "ooz_compat.h"):
            _run(["docker", "cp", str(ROOT / "tools" / "nxshader" / "kraken" / fname), f"{cname}:/tmp/ksrc/kraken/{fname}"])

        script_path = work_dir / "provision.sh"
        script_path.write_text(_container_provision_script(), encoding="utf-8", newline="\n")
        _run(["docker", "cp", str(script_path), f"{cname}:/tmp/provision.sh"])
        _run(["docker", "exec", cname, "bash", "/tmp/provision.sh"])
        _run(["docker", "cp", f"{cname}:/tmp/wsl-rootfs-packages.txt", str(manifest_path)])
        _run(["docker", "exec", cname, "rm", "-f", "/tmp/provision.sh", "/tmp/wsl-rootfs-packages.txt"])

        print(f"+ docker export {cname} -> {raw_tar}", flush=True)
        with raw_tar.open("wb") as fp:
            subprocess.run(["docker", "export", cname], stdout=fp, check=True)

        _strip_docker_export(raw_tar, clean_tar)
        raw_tar.unlink(missing_ok=True)
        digest = sha256_file(clean_tar)
        sum_path.write_text(f"{digest}  {clean_tar.name}\n", encoding="ascii")
        print(f"[wsl-rootfs] Ready: {clean_tar} ({clean_tar.stat().st_size / (1024**2):.1f} MiB, sha256={digest})")
        return clean_tar, sum_path, manifest_path
    finally:
        subprocess.run(["docker", "rm", "-f", cname], capture_output=True, text=True)


def build_via_wsl_native(*, out_dir: Path, work_dir: Path) -> tuple[Path, Path, Path]:
    if os.name != "nt":
        raise RuntimeError("Native WSL factory mode is Windows-only; pass --docker on Linux.")
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    base_tgz = work_dir / "ubuntu-noble-wsl.tar.gz"
    if not base_tgz.is_file():
        sums_txt = urllib.request.urlopen(UBUNTU_WSL_SUMS, timeout=30).read().decode("utf-8")
        expected = ""
        for line in sums_txt.splitlines():
            if "ubuntu-noble-wsl-amd64-24.04lts.rootfs.tar.gz" in line:
                expected = line.split()[0].lower()
                break
        if len(expected) != 64:
            raise RuntimeError("Could not resolve official Ubuntu 24.04 WSL SHA256SUMS entry.")
        print(f"[wsl-factory] Downloading Ubuntu 24.04 WSL base -> {base_tgz}")
        urllib.request.urlretrieve(UBUNTU_WSL_URL, base_tgz)
        if sha256_file(base_tgz) != expected:
            base_tgz.unlink(missing_ok=True)
            raise RuntimeError("Ubuntu 24.04 WSL base SHA-256 mismatch.")

    factory_root = work_dir / "factory-distro"
    factory_root.mkdir(parents=True, exist_ok=True)
    _run(["wsl.exe", "--import", FACTORY_DISTRO, str(factory_root), str(base_tgz), "--version", "2"])

    ksrc_win = subprocess.check_output(["wsl.exe", "-d", FACTORY_DISTRO, "--exec", "wslpath", "-u", str(ROOT / "tools" / "nxshader")], text=True).strip()
    prov = _container_provision_script().replace("/tmp/ksrc", ksrc_win)
    script_file = work_dir / "provision.sh"
    script_file.write_text(prov, encoding="utf-8", newline="\n")
    script_wsl = subprocess.check_output(["wsl.exe", "-d", FACTORY_DISTRO, "--exec", "wslpath", "-u", str(script_file)], text=True).strip()
    _run(["wsl.exe", "-d", FACTORY_DISTRO, "-u", "root", "--cd", "/", "--exec", "bash", script_wsl])
    _run(["wsl.exe", "--terminate", FACTORY_DISTRO])

    clean_tar = out_dir / "wsl-rootfs.tar"
    _run(["wsl.exe", "--export", FACTORY_DISTRO, str(clean_tar)])
    digest = sha256_file(clean_tar)
    sum_path = out_dir / "wsl-rootfs.tar.sha256"
    sum_path.write_text(f"{digest}  {clean_tar.name}\n", encoding="ascii")
    manifest_path = out_dir / "wsl-rootfs-packages.txt"
    pkg_txt = subprocess.check_output(["wsl.exe", "-d", FACTORY_DISTRO, "--exec", "dpkg-query", "-W", "-f=${Package}\\t${Version}\\n"], text=True)
    manifest_path.write_text(pkg_txt, encoding="utf-8")
    return clean_tar, sum_path, manifest_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "out", help="Output directory for wsl-rootfs.tar")
    parser.add_argument("--work", type=Path, default=None, help="Temporary staging directory")
    parser.add_argument(
        "--docker",
        action="store_true",
        default=(os.name != "nt"),
        help="Use Docker ubuntu:24.04 factory (default on Linux)",
    )
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="bayo3_wsl_work_") as td:
        work_dir = args.work or Path(td)
        if args.docker:
            build_via_docker(out_dir=args.out.resolve(), work_dir=work_dir)
        else:
            build_via_wsl_native(out_dir=args.out.resolve(), work_dir=work_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
