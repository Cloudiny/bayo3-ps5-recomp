# Windows Desktop Builder & Offline WSL2 Release Guide (`PS5Bayo3Builder`)

This guide explains how to build and run the completely self-contained portable Windows x64 Desktop Builder (`PS5Bayo3Builder-v0.1.0-windows-x64.zip` + `.sha256`) for **Bayonetta 3** (`bayo3-ps5-recomp`, `PPSA99204`).

---

## Included Offline Components

The complete Windows release ZIP contains everything needed to build `eboot.bin`, offline SPIR-V shaders, 4K BC7 cover/logo artwork, and ShadowMountPlus `.ffpkg` images without cloning any sibling repository:

- `PS5Bayo3Builder.exe` — Portable CPython 3.14 + PyQt6 + Pillow desktop launcher branded with the Umbran Triple-Moon icon.
- `runtime/` — Embedded CPython 3.14.10 + PyQt6 6.12.1 + Pillow 13.0.0.
- `project/` — Complete `bayo3-ps5-recomp` builder & PS5 bridge source, `tools/bayo3_shader_harness/` (MIT .NET 10 SPIR-V translator), and `tools/ufs2tool/` (BSD-2-Clause `.ffpkg` creator).
- `project/wsl-rootfs.tar` (+ `.sha256` & `wsl-rootfs-packages.txt`) — Private isolated Ubuntu 24.04 WSL2 filesystem pre-provisioned with `clang`/`lld`, `ninja-build`, `.NET 10 SDK`, `spirv-tools`, `capstone==5.0.6`, `lz4==4.4.4`, `zstandard`, Khronos `Vulkan-Headers v1.4.321`, and precompiled `/opt/bayo3-deps/libooz_kraken.so`.
- `project/ps5-kit-v1.tar.zst` (+ `.sha256`) — Open-source PS5 Homebrew SDK (`SHA-256: 57f1c2a98b915eae28435387452bb91979a6b14847ffc9cc42a94903a4596081`).

---

## Rebuilding the Offline WSL2 Image & Windows ZIP

1. Prepare the isolated Ubuntu 24.04 WSL2 rootfs via Docker (Linux or WSL2 host):
   ```bash
   python3 scripts/prepare_private_wsl_image.py --docker --out out
   ```
   - Produces `out/wsl-rootfs.tar`, `out/wsl-rootfs.tar.sha256`, and `out/wsl-rootfs-packages.txt`.
   - Never exports or touches personal Ubuntu/Docker distributions and removes `/.dockerenv` automatically.

2. Package the full offline Windows x64 ZIP (runs on Linux or Windows with `lief==0.17.6` + `Pillow`):
   ```bash
   python3 scripts/make_windows_builder.py \
     --rootfs out/wsl-rootfs.tar \
     --rootfs-sha256 out/wsl-rootfs.tar.sha256 \
     --package-manifest out/wsl-rootfs-packages.txt \
     --sdk-archive out/ps5-kit-v1.tar.zst \
     --out out/PS5Bayo3Builder-v0.1.0-windows-x64.zip
   ```

---

## Windows 10 / 11 First-Time User Setup

1. Enable **WSL2** if not already installed (`wsl --install --no-distribution` in an elevated PowerShell window, then reboot if requested).
2. Extract **all files** from `PS5Bayo3Builder-v0.1.0-windows-x64.zip` into a short writable folder (for example `C:\PS5Bayo3Builder\`).
3. Double-click `PS5Bayo3Builder.exe`. On first build, the builder automatically imports its private `PS5Bayo3Builder-v2` WSL2 distro under `%LOCALAPPDATA%\PS5Bayo3Builder\wsl\` without modifying any existing WSL distributions.

---

## Redistribution & Release Checklist

- Verify `ps5-kit-v1.tar.zst` matches SHA-256 `57f1c2a98b915eae28435387452bb91979a6b14847ffc9cc42a94903a4596081`.
- Preserve `RUNTIME-NOTICES.txt`, `distlib-LICENSE.txt`, `LICENSE`, `LICENSE-MIT`, `CREDITS.md`, and `tools/bayo3_shader_harness/LICENSE.*`.
- Never bundle copyrighted game dumps, `prod.keys`, `eboot.bin`, or generated `.spv`/`.ffpkg` artifacts.
