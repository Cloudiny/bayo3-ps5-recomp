# Bayonetta 3 PS5 Recomp (`bayo3-ps5-recomp`)

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Upstream: aoxzh/bayo3-recomp](https://img.shields.io/badge/Upstream-aoxzh%2Fbayo3--recomp-9b5de5.svg)](https://github.com/aoxzh/bayo3-recomp)
[![Target: PlayStation 5 (RADV NAVI21)](https://img.shields.io/badge/Target-PS5%20Fat%2FSlim%2FPro%20(RADV%20NAVI21)-00439C.svg)](docs/ps5_vk_caps.json)
[![Title ID: PPSA99204](https://img.shields.io/badge/PS5%20Title%20ID-PPSA99204-d9a441.svg)](port_config.json)

Native PlayStation 5 (Fat / Slim / Pro) static recompilation port and Linux Desktop Builder for **Bayonetta 3 (Nintendo Switch v1.2.0, `01004a4010fea000`)**, built on top of [`aoxzh/bayo3-recomp`](https://github.com/aoxzh/bayo3-recomp) (AArch64 → C++20 static lifter + Horizon OS runtime + NVN → Vulkan 1.3 backend) and the `ps5-switch-recomp-template` PS5 native layer.

> **Legal Notice:** This repository contains **zero** copyrighted game files, NSO binaries, RomFS archives, encryption keys (`prod.keys` / `title.keys`), pre-compiled shaders, `eboot.bin`, or copyrighted artwork. You must supply your own legally obtained, **decrypted** Bayonetta 3 v1.2.0 (`exefs/` + `romfs/`) dump.

---

## Architecture Highlights

- **100% Static AArch64 → C++20 Lifting:** Vendored immutable subset of `aoxzh/bayo3-recomp` (`third_party/upstream/`) lifts `main`, `subsdk0`, and `sdk` into native `x86_64-sie-ps5` C++20 code compiled by `clang` (`-Os` base + `-O3 -mavx2` hot chunks, `-fno-unwind-tables`, `-DNDEBUG`).
- **PS5 FW 13.59 39-bit Guest VA Map (`ps5/bayo3_ps5_va.h`):** Places all Bayonetta 3 guest regions (`modules` 512 MiB @ `0x24_0000_0000`, `heap` 6 GiB, `alias` 16 GiB, `stack` 4 GiB, `kernel` 4 GiB, `thunk` 1 MiB) inside the verified PS5 W3 `[144 GiB, 256 GiB)` window with every contiguous reservation `<= 16 GiB` (avoiding `sceKernelReserveVirtualRange` `0x80ff0101` and OS/RADV `[2,64)G` / `[80,144)G` ranges).
- **Native PS5 `nx::plat::*` Layer (`ps5/platform_ps5.cpp`, `vk_wsi_ps5.cpp`, `memguard_ps5.cpp`, `movie_ps5.cpp`):**
  - Lazy 64 KiB DMEM demand-commit with race-free private-VA zeroing (`ps5/port_mem_ps5.c`).
  - Calibrated `sceKernelReadTsc()` monotonic clock (~11.8 ns).
  - `VK_KHR_display` surface (60 Hz / 119.88 Hz) + `VK_EXT_external_memory_host` UMA zero-copy + RADV ASTC decode.
  - DualSense (`libScePad`) + 48 kHz s16 stereo `libSceAudioOut` (`240↔256` ring, prio 600 with 5333 µs error pacing).
  - Multi-drive discovery (`/mnt/ext1`, `/mnt/ext0`, `/mnt/usb0`, `/data`), per-user saves (`saves/user_<uid>/`), clean `LoadExec("exit")`, and silent `stderr` by default.
- **Offline Shaders & All-in-One `.ffpkg`:** Extracts and validates Maxwell → SPIR-V shaders offline into `shader-cache.pack` (`pread()` O(log N)) and packages read-only titles into FreeBSD UFS2 `PPSA99204.ffpkg` for ShadowMountPlus via bundled `tools/ufs2tool/UFS2Tool.dll`.

---

## Disk Space Requirements

| Component | Location | Approximate Size |
|---|---|---|
| Decrypted Bayonetta 3 v1.2.0 dump (`exefs/` + `romfs/`) | Host PC (user-supplied) | ~15.5 GB |
| Recompiled C++20 codegen + objects (`<out_dir>/.work`) | Host PC (temporary build work dir) | ~8–12 GB |
| Loose PS5 title output (`out/PPSA99204/`) | Host PC | ~16 GB |
| Optional all-in-one UFS2 `PPSA99204.ffpkg` | Host PC (if ShadowMountPlus `.ffpkg` enabled) | ~16 GB |
| Installed game + shader cache + saves | PS5 (`/mnt/ext1`, `/mnt/ext0`, `/mnt/usb0`, or `/data`) | ~17 GB |

---

## Install & Configure the PS5 Homebrew SDK (`ps5-kit`)

Only the open-source **PS5 Homebrew SDK (`ps5-kit`)** is external — no proprietary Sony SDK is required or supported.

`ps5-kit` is assembled exclusively from open-source community projects:
- `ps5-payload-dev/sdk`, `pacbrew-repo`, `mihawk-99/PS5_PayloadSDK`, `PS5_Vulkan`, `PS5_Mesa` (RADV NAVI21), and LLVM/Clang (`clang`, `ld.lld`, `llvm-nm`, `ps5-native-tool`).

### 1. Install Linux Host Dependencies

- **Arch Linux / CachyOS / SteamOS / EndeavourOS:**
  ```bash
  sudo pacman -S --needed base-devel git python python-pip ninja zstd opus tar squashfs-tools curl vulkan-headers dotnet-sdk
  ```
- **Ubuntu 24.04+ / Debian / Linux Mint:**
  ```bash
  sudo apt update
  sudo apt install -y build-essential git python3 python3-venv python3-pip ninja-build zstd libzstd-dev libopus-dev tar squashfs-tools curl libvulkan-dev libxcb-cursor0 libegl1 libxkbcommon-x11-0 dotnet-sdk-8.0
  ```
- **Fedora:**
  ```bash
  sudo dnf install -y @development-tools git python3 python3-pip ninja-build zstd libzstd-devel opus-devel tar squashfs-tools curl vulkan-headers dotnet-sdk-8.0
  ```

### 2. Download & Extract `ps5-kit-v1` (NO `--strip-components=1`)

Download `ps5-kit-v1.tar.zst` and its `.sha256` sidecar from **this repository's own `ps5-kit-v1` release**:

```bash
mkdir -p ~/ps5-kit
curl -L -o ps5-kit-v1.tar.zst "https://github.com/Cloudiny/bayo3-ps5-recomp/releases/download/ps5-kit-v1/ps5-kit-v1.tar.zst"
curl -L -o ps5-kit-v1.tar.zst.sha256 "https://github.com/Cloudiny/bayo3-ps5-recomp/releases/download/ps5-kit-v1/ps5-kit-v1.tar.zst.sha256"
sha256sum -c ps5-kit-v1.tar.zst.sha256
tar --zstd -xf ps5-kit-v1.tar.zst -C ~/ps5-kit
ls ~/ps5-kit
```

> **IMPORTANT:** Do **not** pass `--strip-components=1` — `ps5-kit-v1.tar.zst` stores `kit/` and `tools/` directly at the archive root. Verify that `ls ~/ps5-kit` shows:
> - `kit/kit.json`
> - `kit/lib/libvulkan_radeon.ps5.a`
> - `kit/sdk/target/lib/libps5platform.a`
> - `tools/bin/{clang, ld.lld, llvm-nm, ps5-native-tool}`

### 3. Configure the SDK Path (Choose Any One Method)

1. **Desktop Builder GUI (`PS5Bayo3Builder` AppImage):** Click **Browse** in the PS5 SDK row and select `~/ps5-kit`, then click **Verify Kit** (should report `clang`, `ld.lld`, `ps5-native-tool`, and `kit.json` OK).
2. **Environment Variable:**
   ```bash
   export BAYO3_PS5_SDK_SRC=~/ps5-kit
   ```
3. **Git Checkout Setup Script:**
   ```bash
   python3 scripts/setup_ps5_sdk.py --sdk-src ~/ps5-kit
   ```

---

## Quickstart

### Phase 0: Build & Run the Hardware Smoke Test (`PPSA99204`)

Validates `param.json` (`FMEM = 1 GiB`), RADV `NAVI21` caps, `VK_EXT_external_memory_host`, and all 5 Bayonetta 3 FW 13.59 VA reservations (`BAYO3_VA_LAYOUT_OK`) on real PS5 hardware in `< 10 s`:

```bash
python3 scripts/build_smoke_ps5.py
python3 scripts/ps5_test_harness.py \
  --host <PS5_IP> \
  --data-root /mnt/ext1/bayo3-ps5 \
  --exit --shadowmount-remount --launch PPSA99204 --wake --logs ./logs
```

### Verify PS5 C++20 Bridge Cross-Compilation (No Game Dump Needed)

```bash
python3 scripts/build_bayo3_ps5.py --check-toolchain
```

### Audit & Build From Your Decrypted Bayonetta 3 v1.2.0 Dump

```bash
python3 scripts/bayo3_preflight_audit.py /path/to/bayo3_1.2.0_decrypted
python3 scripts/build_bayo3_ps5.py --game-dir /path/to/bayo3_1.2.0_decrypted --out-dir /path/to/Out-PS5
python3 scripts/prepare_bayo3_shaders.py --romfs /path/to/bayo3_1.2.0_decrypted/romfs --out-pack /path/to/Out-PS5/shader-cache/shader-cache.pack
```

### Build the Reproducible Linux Desktop Builder AppImage

```bash
./scripts/build_reproducible_appimage.sh
```

### Windows 10/11 Setup & Usage (WSL2 / Offline Windows Builder)

1. Enable **WSL2** on Windows 10 (2004+) / Windows 11 64-bit by running in **PowerShell as Administrator**:
   ```powershell
   wsl --install --no-distribution
   ```
   Reboot if prompted, verify `wsl --status` shows Default Version `2`, and confirm Intel VT-x / AMD-V virtualization is enabled in BIOS.
2. When using a pre-built offline Windows release ZIP (`PS5Bayo3Builder-v<version>-windows-x64.zip`), **extract the entire archive** to a short local folder (e.g., `C:\PS5Bayo3Builder\`) and run **`PS5Bayo3Builder.exe`**. On first build/verify, it automatically imports its own private WSL2 environment (`PS5Bayo3Builder-v2` under `%LOCALAPPDATA%`) and bundled `ps5-kit-v1` SDK without modifying personal WSL distros.
3. **Troubleshooting:** If you see `The offline WSL filesystem is missing. Extract the complete release ZIP.`, verify you extracted the complete offline release archive (`PS5Bayo3Builder.exe`, `runtime/`, and `project/` including `wsl-rootfs.tar`). For `0x80370102`, enable BIOS virtualization and run `wsl --update` as Administrator. Alternatively, clone and build directly inside WSL2 Ubuntu 24.04 (`wsl --install -d Ubuntu-24.04`).

---

## Licensing & Attribution

- PS5 platform layer, Builder GUI, and packaging scripts are licensed under **GPL-3.0-or-later** ([LICENSE](LICENSE)).
- Vendored upstream components from [`aoxzh/bayo3-recomp`](https://github.com/aoxzh/bayo3-recomp), `SuperMarioWonderRecomp`, and `Witch-Time` preserve their original **MIT** ([LICENSE-MIT](LICENSE-MIT)) and **GPL-3.0-or-later** notices; see [CREDITS.md](CREDITS.md) and `third_party/upstream/docs/LICENSING.md`.
