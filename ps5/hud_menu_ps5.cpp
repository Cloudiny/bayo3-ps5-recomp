/*
 * bayo3-ps5-recomp — Bayonetta 3 Umbran Violet & Moonlit Gold PS5 HUD + Essential Menu.
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Minimalist PS5-only overlay rendered via the runtime's native settings_panel() RGBA8 seam:
 *   - Compact top-left FPS / frame-time pill when menu is closed (toggleable).
 *   - Centered Essential PS5 Menu (toggle: L1+R1+Options or L3+R3) with Bayonetta 3 styling:
 *       Midnight Indigo (#0c0814), Umbran Violet (#c77dff), Moonlit Gold (#f5d380),
 *       Crimson Umbra (#e03e7d).
 */
#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

#include "port_plat_ps5.h"

extern "C" {
uint64_t sceKernelReadTsc(void);
uint64_t sceKernelGetTscFrequency(void);
}

namespace nx::plat {

[[noreturn]] void exit_process(int code);
void log_line(const char *line);

/* Live PS5 menu settings consumed by platform_ps5.cpp */
std::atomic<int> g_ps5_audio_volume_pct{100};
std::atomic<bool> g_ps5_swap_confirm{false}; /* false: Circle=A (Switch), true: Cross=A (PS5) */
std::atomic<float> g_ps5_render_scale{1.0f};

namespace {

/* PS5 ScePad button masks */
constexpr uint32_t kBtnL3 = 0x00000002u;
constexpr uint32_t kBtnR3 = 0x00000004u;
constexpr uint32_t kBtnOptions = 0x00000008u;
constexpr uint32_t kBtnUp = 0x00000010u;
constexpr uint32_t kBtnRight = 0x00000020u;
constexpr uint32_t kBtnDown = 0x00000040u;
constexpr uint32_t kBtnLeft = 0x00000080u;
constexpr uint32_t kBtnL1 = 0x00000400u;
constexpr uint32_t kBtnR1 = 0x00000800u;
constexpr uint32_t kBtnCircle = 0x00002000u;
constexpr uint32_t kBtnCross = 0x00004000u;

/* Bayonetta 3 Umbran palette (RGBA8) */
struct Rgba {
    uint8_t r, g, b, a;
};
constexpr Rgba kBgDeep{0x0c, 0x08, 0x14, 0xeb};       /* Midnight Indigo #0c0814 */
constexpr Rgba kBgPanel{0x16, 0x0e, 0x26, 0xf2};      /* Deep Umbra #160e26 */
constexpr Rgba kBgRowSel{0x2b, 0x18, 0x48, 0xff};     /* Selected Violet #2b1848 */
constexpr Rgba kViolet{0xc7, 0x7d, 0xff, 0xff};       /* Umbran Violet #c77dff */
constexpr Rgba kVioletDim{0x7b, 0x4b, 0xa8, 0xff};    /* Muted Violet #7b4ba8 */
constexpr Rgba kGold{0xf5, 0xd3, 0x80, 0xff};         /* Moonlit Gold #f5d380 */
constexpr Rgba kCrimson{0xe0, 0x3e, 0x7d, 0xff};      /* Crimson Umbra #e03e7d */
constexpr Rgba kTextMain{0xf4, 0xee, 0xff, 0xff};     /* Starlight White */
constexpr Rgba kTextMuted{0xa9, 0x98, 0xc4, 0xff};    /* Soft Lavender */

/* Compact 5x7 uppercase + digit + symbol bitmap font */
struct Glyph {
    char ch;
    uint8_t rows[7];
};

constexpr Glyph kFont[] = {
    {' ', {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00}},
    {'A', {0x0e, 0x11, 0x11, 0x1f, 0x11, 0x11, 0x11}},
    {'B', {0x1e, 0x11, 0x11, 0x1e, 0x11, 0x11, 0x1e}},
    {'C', {0x0e, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0e}},
    {'D', {0x1c, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1c}},
    {'E', {0x1f, 0x10, 0x10, 0x1e, 0x10, 0x10, 0x1f}},
    {'F', {0x1f, 0x10, 0x10, 0x1e, 0x10, 0x10, 0x10}},
    {'G', {0x0e, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0f}},
    {'H', {0x11, 0x11, 0x11, 0x1f, 0x11, 0x11, 0x11}},
    {'I', {0x0e, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0e}},
    {'J', {0x07, 0x02, 0x02, 0x02, 0x12, 0x12, 0x0c}},
    {'K', {0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11}},
    {'L', {0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1f}},
    {'M', {0x11, 0x1b, 0x15, 0x15, 0x11, 0x11, 0x11}},
    {'N', {0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11}},
    {'O', {0x0e, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0e}},
    {'P', {0x1e, 0x11, 0x11, 0x1e, 0x10, 0x10, 0x10}},
    {'Q', {0x0e, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0d}},
    {'R', {0x1e, 0x11, 0x11, 0x1e, 0x14, 0x12, 0x11}},
    {'S', {0x0f, 0x10, 0x10, 0x0e, 0x01, 0x01, 0x1e}},
    {'T', {0x1f, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04}},
    {'U', {0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0e}},
    {'V', {0x11, 0x11, 0x11, 0x11, 0x11, 0x0a, 0x04}},
    {'W', {0x11, 0x11, 0x11, 0x15, 0x15, 0x1b, 0x11}},
    {'X', {0x11, 0x11, 0x0a, 0x04, 0x0a, 0x11, 0x11}},
    {'Y', {0x11, 0x11, 0x0a, 0x04, 0x04, 0x04, 0x04}},
    {'Z', {0x1f, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1f}},
    {'0', {0x0e, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0e}},
    {'1', {0x04, 0x0c, 0x04, 0x04, 0x04, 0x04, 0x0e}},
    {'2', {0x0e, 0x11, 0x01, 0x06, 0x08, 0x10, 0x1f}},
    {'3', {0x1e, 0x01, 0x01, 0x0e, 0x01, 0x01, 0x1e}},
    {'4', {0x02, 0x06, 0x0a, 0x12, 0x1f, 0x02, 0x02}},
    {'5', {0x1f, 0x10, 0x1e, 0x01, 0x01, 0x11, 0x0e}},
    {'6', {0x06, 0x08, 0x10, 0x1e, 0x11, 0x11, 0x0e}},
    {'7', {0x1f, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08}},
    {'8', {0x0e, 0x11, 0x11, 0x0e, 0x11, 0x11, 0x0e}},
    {'9', {0x0e, 0x11, 0x11, 0x0f, 0x01, 0x02, 0x0c}},
    {'.', {0x00, 0x00, 0x00, 0x00, 0x00, 0x0c, 0x0c}},
    {':', {0x00, 0x0c, 0x0c, 0x00, 0x0c, 0x0c, 0x00}},
    {'-', {0x00, 0x00, 0x00, 0x1f, 0x00, 0x00, 0x00}},
    {'+', {0x00, 0x04, 0x04, 0x1f, 0x04, 0x04, 0x00}},
    {'/', {0x01, 0x02, 0x02, 0x04, 0x08, 0x08, 0x10}},
    {'%', {0x18, 0x19, 0x02, 0x04, 0x08, 0x13, 0x03}},
    {'|', {0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04}},
    {'(', {0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02}},
    {')', {0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08}},
    {'>', {0x10, 0x08, 0x04, 0x02, 0x04, 0x08, 0x10}},
    {'<', {0x02, 0x04, 0x08, 0x10, 0x08, 0x04, 0x02}},
    {'=', {0x00, 0x00, 0x1f, 0x00, 0x1f, 0x00, 0x00}},
    {'&', {0x0c, 0x12, 0x14, 0x08, 0x15, 0x12, 0x0d}},
};

const uint8_t *find_glyph(char c) {
    if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
    for (const auto &g : kFont) {
        if (g.ch == c) return g.rows;
    }
    return kFont[0].rows;
}

void fill_rect(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
               int x0, int y0, int w, int h, Rgba col) {
    int x1 = std::min<int>(static_cast<int>(bw), x0 + w);
    int y1 = std::min<int>(static_cast<int>(bh), y0 + h);
    x0 = std::max(0, x0);
    y0 = std::max(0, y0);
    for (int y = y0; y < y1; ++y) {
        uint8_t *row = &buf[(static_cast<size_t>(y) * bw + static_cast<size_t>(x0)) * 4u];
        for (int x = x0; x < x1; ++x) {
            row[0] = col.r;
            row[1] = col.g;
            row[2] = col.b;
            row[3] = col.a;
            row += 4;
        }
    }
}

void draw_border(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
                 int x, int y, int w, int h, int t, Rgba col) {
    fill_rect(buf, bw, bh, x, y, w, t, col);
    fill_rect(buf, bw, bh, x, y + h - t, w, t, col);
    fill_rect(buf, bw, bh, x, y, t, h, col);
    fill_rect(buf, bw, bh, x + w - t, y, t, h, col);
}

void draw_text(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
               int x, int y, int scale, const char *text, Rgba col) {
    int cx = x;
    for (const char *p = text; *p; ++p) {
        const uint8_t *rows = find_glyph(*p);
        for (int ry = 0; ry < 7; ++ry) {
            uint8_t bits = rows[ry];
            for (int rx = 0; rx < 5; ++rx) {
                if (bits & (0x10u >> rx)) {
                    fill_rect(buf, bw, bh, cx + rx * scale, y + ry * scale, scale, scale, col);
                }
            }
        }
        cx += 6 * scale;
    }
}

/* Menu & HUD state */
std::mutex g_ui_mtx;
bool g_menu_open = false;
bool g_hud_enabled = true;
int g_selected_row = 0;
constexpr int kMenuRows = 6;

const int kVolSteps[] = {100, 75, 50, 25, 0};
int g_vol_idx = 0;
const float kScaleSteps[] = {1.0f, 0.85f, 0.75f, 0.67f};
int g_scale_idx = 0;

uint32_t g_prev_btns = 0;
uint64_t g_ui_version = 1;
std::vector<uint8_t> g_rgba;
uint32_t g_rgba_w = 0;
uint32_t g_rgba_h = 0;

/* Live FPS measurement updated in settings_panel() each present */
uint64_t g_fps_last_tsc = 0;
uint64_t g_fps_frames = 0;
float g_fps_value = 0.0f;
float g_ms_value = 0.0f;
uint64_t g_tsc_freq_cached = 0;

void save_ps5_ini_locked() {
    char path[300];
    std::snprintf(path, sizeof(path), "%s/bayo3.ini", port_ps5_data_root());
    FILE *f = std::fopen(path, "wb");
    if (!f) return;
    std::fprintf(f, "# Bayonetta 3 PS5 (PPSA99204) settings\n");
    std::fprintf(f, "fps_hud = %d\n", g_hud_enabled ? 1 : 0);
    std::fprintf(f, "audio_volume = %d\n", kVolSteps[g_vol_idx]);
    std::fprintf(f, "render_scale = %.2f\n", kScaleSteps[g_scale_idx]);
    std::fprintf(f, "swap_confirm = %d\n", g_ps5_swap_confirm.load() ? 1 : 0);
    std::fclose(f);
}

void render_hud_locked() {
    constexpr uint32_t W = 340;
    constexpr uint32_t H = 44;
    g_rgba.assign(static_cast<size_t>(W) * H * 4u, 0);
    g_rgba_w = W;
    g_rgba_h = H;

    fill_rect(g_rgba, W, H, 0, 0, W, H, kBgDeep);
    draw_border(g_rgba, W, H, 0, 0, W, H, 2, kViolet);
    /* Accent Umbran gold bar on left */
    fill_rect(g_rgba, W, H, 2, 2, 5, H - 4, kGold);

    char line[64];
    std::snprintf(line, sizeof(line), "BAYO3 PS5 | %4.1f FPS  %4.1f MS", g_fps_value, g_ms_value);
    draw_text(g_rgba, W, H, 16, 15, 2, line, kGold);
    /* Highlight FPS text in Umbran Violet if < 25 fps */
    if (g_fps_value > 0.1f && g_fps_value < 25.0f) {
        char ftxt[24];
        std::snprintf(ftxt, sizeof(ftxt), "%4.1f FPS", g_fps_value);
        draw_text(g_rgba, W, H, 16 + 12 * 12, 15, 2, ftxt, kCrimson);
    }
    ++g_ui_version;
}

void render_menu_locked() {
    constexpr uint32_t W = 580;
    constexpr uint32_t H = 416;
    g_rgba.assign(static_cast<size_t>(W) * H * 4u, 0);
    g_rgba_w = W;
    g_rgba_h = H;

    /* Outer Midnight Indigo frame + double Umbran Violet / Moonlit Gold border */
    fill_rect(g_rgba, W, H, 0, 0, W, H, kBgDeep);
    draw_border(g_rgba, W, H, 0, 0, W, H, 3, kViolet);
    draw_border(g_rgba, W, H, 6, 6, W - 12, H - 12, 1, kGold);

    /* Header banner */
    fill_rect(g_rgba, W, H, 8, 8, W - 16, 66, kBgPanel);
    fill_rect(g_rgba, W, H, 8, 72, W - 16, 2, kVioletDim);
    draw_text(g_rgba, W, H, 26, 16, 3, "BAYONETTA 3  PS5", kGold);
    draw_text(g_rgba, W, H, 26, 48, 2, "PORT BY GITHUB.COM/CLOUDINY", kViolet);

    char perf[48];
    std::snprintf(perf, sizeof(perf), "%.1f FPS", g_fps_value);
    draw_text(g_rgba, W, H, W - 135, 22, 2, perf, kGold);

    const char *labels[kMenuRows] = {
        "FPS HUD",
        "AUDIO VOLUME",
        "RENDER SCALE",
        "CONFIRM BUTTON",
        "SAVE & RESUME",
        "EXIT TO PS5 HOME",
    };

    char vals[kMenuRows][32];
    std::snprintf(vals[0], sizeof(vals[0]), "%s", g_hud_enabled ? "ON" : "OFF");
    if (kVolSteps[g_vol_idx] == 0) {
        std::snprintf(vals[1], sizeof(vals[1]), "MUTE");
    } else {
        std::snprintf(vals[1], sizeof(vals[1]), "%d%%", kVolSteps[g_vol_idx]);
    }
    std::snprintf(vals[2], sizeof(vals[2]), "%d%%", static_cast<int>(kScaleSteps[g_scale_idx] * 100.0f + 0.5f));
    std::snprintf(vals[3], sizeof(vals[3]), "%s", g_ps5_swap_confirm.load() ? "CROSS (PS5)" : "CIRCLE (NX)");
    std::snprintf(vals[4], sizeof(vals[4]), "PRESS X / O");
    std::snprintf(vals[5], sizeof(vals[5]), "CLEAN EXIT");

    for (int i = 0; i < kMenuRows; ++i) {
        int ry = 88 + i * 44;
        bool sel = (i == g_selected_row);
        if (sel) {
            fill_rect(g_rgba, W, H, 18, ry, W - 36, 38, kBgRowSel);
            fill_rect(g_rgba, W, H, 18, ry, 5, 38, kGold);
            draw_border(g_rgba, W, H, 18, ry, W - 36, 38, 1, kViolet);
        }
        Rgba lcol = (i == 5) ? (sel ? kCrimson : kTextMuted) : (sel ? kGold : kTextMain);
        Rgba vcol = sel ? kViolet : kTextMuted;
        draw_text(g_rgba, W, H, 34, ry + 12, 2, labels[i], lcol);
        draw_text(g_rgba, W, H, 330, ry + 12, 2, vals[i], vcol);
    }

    /* Footer hint bar */
    fill_rect(g_rgba, W, H, 8, H - 40, W - 16, 32, kBgPanel);
    fill_rect(g_rgba, W, H, 8, H - 40, W - 16, 1, kVioletDim);
    draw_text(g_rgba, W, H, 22, H - 30, 2, "L1+R1+OPT / L3+R3: MENU   D-PAD: MOVE", kTextMuted);

    ++g_ui_version;
}

}  // namespace

/* Called from read_pad() with raw PS5 ScePad buttons; returns true if menu consumed input */
bool ps5_hud_process_pad(uint32_t buttons) {
    std::lock_guard<std::mutex> lk(g_ui_mtx);
    const uint32_t pressed = buttons & ~g_prev_btns;
    g_prev_btns = buttons;

    const bool combo_opt = ((buttons & (kBtnL1 | kBtnR1 | kBtnOptions)) == (kBtnL1 | kBtnR1 | kBtnOptions)) &&
                           ((pressed & (kBtnL1 | kBtnR1 | kBtnOptions)) != 0);
    const bool combo_l3r3 = ((buttons & (kBtnL3 | kBtnR3)) == (kBtnL3 | kBtnR3)) &&
                            ((pressed & (kBtnL3 | kBtnR3)) != 0);
    if (combo_opt || combo_l3r3) {
        g_menu_open = !g_menu_open;
        if (g_menu_open) {
            render_menu_locked();
        } else if (g_hud_enabled) {
            render_hud_locked();
        }
        return true;
    }

    if (!g_menu_open) {
        return false;
    }

    bool dirty = false;
    if (pressed & kBtnUp) {
        g_selected_row = (g_selected_row + kMenuRows - 1) % kMenuRows;
        dirty = true;
    } else if (pressed & kBtnDown) {
        g_selected_row = (g_selected_row + 1) % kMenuRows;
        dirty = true;
    } else if (pressed & (kBtnLeft | kBtnRight | kBtnCross | kBtnCircle)) {
        const int dir = (pressed & kBtnLeft) ? -1 : 1;
        switch (g_selected_row) {
            case 0:
                g_hud_enabled = !g_hud_enabled;
                dirty = true;
                break;
            case 1:
                g_vol_idx = (g_vol_idx + (dir > 0 ? 1 : 4)) % 5;
                g_ps5_audio_volume_pct.store(kVolSteps[g_vol_idx], std::memory_order_release);
                dirty = true;
                break;
            case 2:
                g_scale_idx = (g_scale_idx + (dir > 0 ? 1 : 3)) % 4;
                g_ps5_render_scale.store(kScaleSteps[g_scale_idx], std::memory_order_release);
                dirty = true;
                break;
            case 3:
                g_ps5_swap_confirm.store(!g_ps5_swap_confirm.load(std::memory_order_relaxed),
                                         std::memory_order_release);
                dirty = true;
                break;
            case 4:
                if (pressed & (kBtnCross | kBtnCircle)) {
                    save_ps5_ini_locked();
                    g_menu_open = false;
                    if (g_hud_enabled) render_hud_locked();
                    return true;
                }
                break;
            case 5:
                if (pressed & (kBtnCross | kBtnCircle)) {
                    save_ps5_ini_locked();
                    log_line("[bayo3-ps5] Exit to PS5 Home selected from Umbran Menu");
                    exit_process(0);
                }
                break;
            default:
                break;
        }
    }

    if (dirty) {
        render_menu_locked();
    }
    return true;
}

const uint8_t *settings_panel(uint32_t /*target_h*/, uint32_t &w, uint32_t &h, uint64_t &version) {
    std::lock_guard<std::mutex> lk(g_ui_mtx);

    /* Update live FPS every ~0.5 s using calibrated PS5 TSC */
    if (g_tsc_freq_cached == 0) {
        g_tsc_freq_cached = sceKernelGetTscFrequency();
        if (g_tsc_freq_cached == 0) g_tsc_freq_cached = 1000000000ULL;
    }
    uint64_t now_tsc = sceKernelReadTsc();
    ++g_fps_frames;
    if (g_fps_last_tsc == 0) {
        g_fps_last_tsc = now_tsc;
    } else if (now_tsc - g_fps_last_tsc >= g_tsc_freq_cached / 2u) {
        double secs = static_cast<double>(now_tsc - g_fps_last_tsc) / static_cast<double>(g_tsc_freq_cached);
        g_fps_value = static_cast<float>(static_cast<double>(g_fps_frames) / secs);
        g_ms_value = g_fps_value > 0.01f ? (1000.0f / g_fps_value) : 0.0f;
        g_fps_last_tsc = now_tsc;
        g_fps_frames = 0;
        if (g_menu_open) {
            render_menu_locked();
        } else if (g_hud_enabled) {
            render_hud_locked();
        }
    }

    if (!g_menu_open && !g_hud_enabled) {
        w = 0;
        h = 0;
        version = 0;
        return nullptr;
    }
    if (g_rgba.empty()) {
        if (g_menu_open) render_menu_locked();
        else render_hud_locked();
    }
    w = g_rgba_w;
    h = g_rgba_h;
    version = g_ui_version;
    return g_rgba.data();
}

bool settings_panel_open() {
    std::lock_guard<std::mutex> lk(g_ui_mtx);
    return g_menu_open;
}

}  // namespace nx::plat
