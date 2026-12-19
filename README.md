# Bayonetta 3 PS5 Recomp (`bayo3-ps5-recomp`)

[![License: GPL-3.0-or-later](https://img.shields.io/badge/License-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Upstream: aoxzh/bayo3-recomp](https://img.shields.io/badge/Upstream-aoxzh%2Fbayo3--recomp-9b5de5.svg)](https://github.com/aoxzh/bayo3-recomp)
[![Target: PlayStation 5 (RADV NAVI21)](https://img.shields.io/badge/Target-PS5%20Fat%2FSlim%2FPro%20(RADV%20NAVI21)-00439C.svg)](docs/ps5_vk_caps.json)
[![Title ID: PPSA99204](https://img.shields.io/badge/PS5%20Title%20ID-PPSA99204-d9a441.svg)](port_config.json)
[![Buy Me a Coffee](https://img.shields.io/badge/Support-Buy%20Me%20a%20Coffee-FFDD00?logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/Cloudiny)

Native PlayStation 5 (Fat / Slim / Pro) static recompilation port and cross-platform Desktop Builder (**Linux `.AppImage` & Windows 10/11 via [`PS5RecompHub`](https://github.com/Cloudiny/ps5-recomp-windows)**) for **Bayonetta 3 (Nintendo Switch v1.2.0, `01004a4010fea000`)**, built on [`aoxzh/bayo3-recomp`](https://github.com/aoxzh/bayo3-recomp) and `ps5-switch-recomp-template`.

> **Legal Notice:** This repository contains **zero** copyrighted game files, NSO binaries, RomFS archives, encryption keys (`prod.keys` / `title.keys`), pre-compiled shaders, `eboot.bin`, or copyrighted artwork. You must supply your own legally obtained, **decrypted** Bayonetta 3 v1.2.0 (`exefs/` + `romfs/`) dump.

---

## Quick Start — Desktop Builder (Windows 10/11 & Linux)

- **Windows 10 / 11:** Download and launch **[`PS5RecompHub` (`Cloudiny/ps5-recomp-windows`)](https://github.com/Cloudiny/ps5-recomp-windows/releases)** (one universal offline WSL2 + `ps5-kit-v1` hub for all Cloudiny PS5 ports), select **`PPSA99204` — Bayonetta 3**, and click **Launch →**.
- **Linux (`x86_64`):** Use **[`PS5RecompHub`](https://github.com/Cloudiny/ps5-recomp-windows/releases)** (recommended) or download the headless **`PS5Bayo3Builder-v0.1.4-linux-x64.AppImage`** directly from [Releases](https://github.com/Cloudiny/bayo3-ps5-recomp/releases).

> **ES:** En **Windows 10/11**, usa el hub universal **[`PS5RecompHub`](https://github.com/Cloudiny/ps5-recomp-windows/releases)**, elige **`PPSA99204` — Bayonetta 3** y haz clic en **Launch →** (descarga y verifica por SHA-256 el `.AppImage` de este repositorio automáticamente). En **Linux**, ejecuta directamente el `.AppImage` de [Releases](https://github.com/Cloudiny/bayo3-ps5-recomp/releases) o ábrelo desde el mismo hub.

---

## Release Highlights

- **100% Self-Contained Pipeline:** Fresh clones bundle `third_party/upstream/`, framework-dependent MIT `.NET 10` `tools/bayo3_shader_harness/`, `tools/ufs2tool/`, `tools/nxshader/` Kraken source builder, and procedural Umbran Triple-Moon 4K `BC7_UNORM` artwork. Only the open-source `ps5-kit-v1` SDK (`ps5-kit-v1.tar.zst`) is shipped separately in the same `v0.1.0` release.
- **Native 1440p–4K @ 60 FPS (No FrameGen):**
  - Runs at **1440p–4K native 60 FPS without FrameGen** (`FrameGen 2X` disabled), with calibrated HDMI mode selection (`BAYO3_DISPLAY_HEIGHT`).
  - **`1440p` (`2560x1440`) Standard (Default)**, **`4K` (`3840x2160`)**, and **`1080p` (`1920x1080`) Minimum**, selectable live in the in-game Umbran Menu (`L1+R1+Options` or `L3+R3`) and builder presets.
  - **Tested Hardware:** Extensively tested on a **jailbroken PlayStation 5 Fat (Firmware 13.40)**.
  - **Configurable 5-Position + OFF FPS HUD:** Defaults to **Top-Right** (`top_right`, keeping Bayonetta 3's top-left HP bar clear), switchable live to Top-Center, Top-Left, Bottom-Left, Bottom-Right, or OFF (`bayo3.ini` `fps_hud` / `fps_hud_pos`).
- **Synchronized Cutscene Audio & Video:** Hardware-paced `NX_PRESENT_QUEUE=3`, `NX_COPY_BEHIND=3`, FFmpeg `AVFrame.pts` frame timestamping (`movie_ps5.cpp`), 8-pixel UV interleave conversion, and automatic `audio_pause()` while the in-game Umbran Menu is open.
- **4-Page Umbran Builder (`△ / □ / ○ / ✕`) + GameBanana `○ Mods`:**
  - `△` **Build & Shaders:** Decrypted dump selector, resolution/FPS/HUD presets, offline SPIR-V translation, ShadowMountPlus `.ffpkg` packer (dynamic UFS2 `-i` inodes).
  - `□` **PS5 Layout & Art:** Custom cover/logo 4K `BC7_UNORM` DDS generator (`pic0.dds` / `pic1.dds` + `icon0.png`) and live `/app0` / `/data` folder tree preview.
  - `○` **Mods (GameBanana ID `17404`):** Browse, inspect screenshot carousel, validate/filter non-RomFS mods, stage cleanly to `<mod>/romfs/`, and push or remove mods over FTP.
  - `✕` **Deploy to PS5:** Passive FTP upload across `/mnt/ext1`, `/data`, `/mnt/ext0`, and `/mnt/usb0` with strict save protection locking `user/save*`, `users.txt`, and `saves/`.

---

## Disk Space Requirements

| Component | Location | Approximate Size |
|---|---|---|
| Decrypted Bayonetta 3 v1.2.0 dump (`exefs/` + `romfs/`) | Host PC (user-supplied) | ~15.5 GB |
| Recompiled C++20 codegen + objects (`<out_dir>/.work`) | Host PC (temporary build work dir) | ~8–12 GB |
| Loose PS5 title output (`out/PPSA99204/`) | Host PC | ~16 GB |
| Optional all-in-one UFS2 `PPSA99204.ffpkg` | Host PC (if ShadowMountPlus `.ffpkg` enabled) | ~16 GB |
| Installed game + SPIR-V cache + saves | PS5 (`/mnt/ext1`, `/mnt/ext0`, `/mnt/usb0`, or `/data`) | ~17 GB |

---

## Install & Configure the PS5 Homebrew SDK (`ps5-kit-v1`)

Only the open-source **PS5 Homebrew SDK (`ps5-kit-v1`)** is external — no proprietary Sony SDK is required or supported.

### 1. Install Linux Host Dependencies

- **Arch Linux / CachyOS / SteamOS / EndeavourOS:**
  ```bash
  sudo pacman -S --needed base-devel git python python-pip ninja zstd opus tar squashfs-tools curl vulkan-headers spirv-tools dotnet-sdk 7zip
  ```
- **Ubuntu 24.04+ / Debian / Linux Mint:**
  ```bash
  sudo apt update
  sudo apt install -y build-essential clang lld git python3 python3-venv python3-pip ninja-build zstd libzstd-dev libopus-dev tar squashfs-tools curl libvulkan-dev spirv-tools p7zip-full libxcb-cursor0 libegl1 libxkbcommon-x11-0
  # Install .NET 10 SDK (via apt if available or official dotnet-install.sh --channel 10.0)
  ```
- **Fedora:**
  ```bash
  sudo dnf install -y @development-tools clang lld git python3 python3-pip ninja-build zstd libzstd-devel opus-devel tar squashfs-tools curl vulkan-headers spirv-tools p7zip-plugins dotnet-sdk-10.0
  ```

### 2. Download & Extract `ps5-kit-v1` (NO `--strip-components=1`)

Download `ps5-kit-v1.tar.zst` and its `.sha256` sidecar from the **`v0.1.0` release**:

```bash
mkdir -p ~/ps5-kit
curl -L -o ps5-kit-v1.tar.zst "https://github.com/Cloudiny/bayo3-ps5-recomp/releases/download/v0.1.0/ps5-kit-v1.tar.zst"
curl -L -o ps5-kit-v1.tar.zst.sha256 "https://github.com/Cloudiny/bayo3-ps5-recomp/releases/download/v0.1.0/ps5-kit-v1.tar.zst.sha256"
sha256sum -c ps5-kit-v1.tar.zst.sha256
tar --zstd -xf ps5-kit-v1.tar.zst -C ~/ps5-kit
export BAYO3_PS5_SDK_SRC=~/ps5-kit
```

Or run the automatic downloader:

```bash
python3 scripts/setup_ps5_sdk.py --download
```

---

## Quickstart (From a Clean Clone)

### 1. Clone, Create Python Virtual Environment & Build the Linux AppImage

Make sure `ps5-kit-v1` is extracted to `~/ps5-kit` first (step 2 above — verify `~/ps5-kit/kit/kit.json` and `~/ps5-kit/tools/bin/clang` exist):

```bash
git clone https://github.com/Cloudiny/bayo3-ps5-recomp.git
cd bayo3-ps5-recomp

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Build the Linux AppImage (out/PS5Bayo3Builder-v0.1.0-linux-x64.AppImage)
.venv/bin/python scripts/make_appimage.py

# Launch PS5Bayo3Builder (auto-detects ~/ps5-kit, or override via BAYO3_PS5_SDK_SRC)
BAYO3_PS5_SDK_SRC=~/ps5-kit ./out/PS5Bayo3Builder-v0.1.0-linux-x64.AppImage
```

> **Note:** On Arch/CachyOS/Ubuntu, `scripts/make_appimage.py` requires `appimagetool` on `PATH` (or `~/.local/bin/appimagetool`). You can also launch the GUI directly without packaging via `.venv/bin/python -m builder.gui`.

### 2. Optional: CLI Build & Verify PS5 C++20 Cross-Compilation

```bash
.venv/bin/python scripts/build_bayo3_ps5.py --check-toolchain
.venv/bin/python scripts/bayo3_preflight_audit.py /path/to/bayo3_1.2.0_decrypted
.venv/bin/python -m builder.cli --build --build-ffpkg --game-dir /path/to/bayo3_1.2.0_decrypted --storage /mnt/ext1
```

---

## Windows 10/11 Setup & Usage (via Universal `PS5RecompHub`)

This port ships **one lightweight Linux `.AppImage`** (`~6 MB`) that powers **both Linux and Windows 10/11** with 100% feature parity — per-game `~720 MB` Windows builder ZIPs are deprecated in favor of the single shared hub **[`Cloudiny/ps5-recomp-windows`](https://github.com/Cloudiny/ps5-recomp-windows)** (`PS5RecompHub`).

1. Enable **WSL2** on Windows 10 (2004+) / Windows 11 64-bit by running in **PowerShell as Administrator**:
   ```powershell
   wsl --install --no-distribution
   ```
   Reboot if prompted and verify `wsl --status` reports Default Version `2` (Intel VT-x / AMD-V enabled in BIOS).
2. Download and install **[`PS5RecompHub` (`Cloudiny/ps5-recomp-windows`)](https://github.com/Cloudiny/ps5-recomp-windows/releases)** once (bundles the shared `PS5RecompHub-v2` Ubuntu 24.04 WSL2 distro, `ps5-kit-v1` SDK, and embedded Python/PyQt6).
3. Launch **`PS5RecompHub.exe`**, select **`PPSA99204` — Bayonetta 3**, and click **Launch →**. The hub automatically downloads and SHA-256-verifies this repository's `.AppImage` and opens the native Bayonetta 3 PS5 Builder GUI.
   - **Updating to a new release:** The green `✓ vX.Y.Z` badge on the card displays your **locally cached** `.AppImage` version. To pull a newly published release, simply click **Launch →** — `PS5RecompHub` automatically queries GitHub Releases, downloads and verifies the newest `.AppImage`, and updates the badge.

> **ES:** En **Windows 10/11** ya no se sube un ZIP pesado por juego: instala una sola vez **[`PS5RecompHub`](https://github.com/Cloudiny/ps5-recomp-windows/releases)**, elige **`PPSA99204` — Bayonetta 3** y haz clic en **Launch →**. La etiqueta verde `✓ vX.Y.Z` en la tarjeta muestra la versión **en caché local**; al presionar **Launch →**, el hub consulta GitHub automáticamente, descarga la versión más reciente del `.AppImage` y actualiza la etiqueta.

---

## Licensing & Attribution

- PS5 platform layer, Builder GUI, GameBanana integration, and packaging scripts are licensed under **GPL-3.0-or-later** ([LICENSE](LICENSE)) with **GPLv3 Section 7(b) Author Attribution** ([NOTICE](NOTICE)): the brief PS5 startup boot toast, in-game Umbran Menu credit (`GITHUB.COM/CLOUDINY`), and Builder repo attribution are designated as *Appropriate Legal Notices* and must be preserved in redistributed or modified builds.
- Vendored upstream components from [`aoxzh/bayo3-recomp`](https://github.com/aoxzh/bayo3-recomp), `SuperMarioWonderRecomp`, and `Witch-Time` preserve their original **MIT** ([LICENSE-MIT](LICENSE-MIT)) and **GPL-3.0-or-later** notices; bundled MIT SPIR-V translator notices live under `tools/bayo3_shader_harness/LICENSE.*`; see [CREDITS.md](CREDITS.md) and `third_party/upstream/docs/LICENSING.md`.

---

## Support (Optional)

All PS5 static recompilations and `PS5RecompHub` are 100% free and open-source. If you enjoy these ports and want to support ongoing hardware testing and development: [Buy Me a Coffee](https://buymeacoffee.com/Cloudiny).
