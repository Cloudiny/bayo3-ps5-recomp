/*
 * bayo3-ps5-recomp — Premium Bayonetta 3 Umbran Triple-Moon PS5 HUD + Essential Menu.
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Rendered natively via the runtime's settings_panel() RGBA8 alpha-blended overlay seam:
 *   - Compact chamfered Umbran glass FPS HUD pill (top-right default, 5 positions + OFF).
 *   - Centered Premium Bayonetta 3 PS5 Menu (toggle: L1+R1+Options or L3+R3):
 *       * Triple-Moon Umbran Seal emblem + subtle radial amethyst/magenta nebula glow
 *       * Beveled gothic double-frame border with moonlit gold filigree & corner jewels
 *       * Visual toggle pills, gradient volume slider bar, render scale meter
 *       * Discreet bottom-right port signature (github.com/Cloudiny)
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
void audio_pause(bool paused);

/* Live PS5 menu settings consumed by platform_ps5.cpp & nvn_queue.cpp */
std::atomic<int> g_ps5_audio_volume_pct{100};
std::atomic<bool> g_ps5_swap_confirm{false}; /* false: Circle=A (Switch), true: Cross=A (PS5) */
std::atomic<float> g_ps5_render_scale{1.33f}; /* Default 1440P standard */
std::atomic<int> g_ps5_fps_cap{60};        /* 60 = unlocked native (default), 30 = locked 30 FPS */
std::atomic<int> g_ps5_framegen_mode{0}; /* 0=OFF (FrameGen 2X removed for Bayo3) */
std::atomic<int> g_ps5_hud_pos{0};       /* 0=top_right (default), 1=top_center, 2=top_left, 3=bottom_left, 4=bottom_right */
std::atomic<bool> g_ps5_request_native_pause{false};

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

constexpr Rgba kObsidianTop{0x13, 0x08, 0x24, 0xec};
constexpr Rgba kObsidianBot{0x07, 0x03, 0x0f, 0xf2};
constexpr Rgba kVioletBright{0xc7, 0x7d, 0xff, 0xff};
constexpr Rgba kVioletCore{0x9d, 0x4e, 0xdd, 0xff};
constexpr Rgba kVioletDeep{0x4b, 0x1d, 0x7a, 0xff};
constexpr Rgba kMagentaGlow{0xe0, 0x40, 0xfb, 0xff};
constexpr Rgba kGoldBright{0xf6, 0xd8, 0x89, 0xff};
constexpr Rgba kGoldAntique{0xc4, 0x9b, 0x45, 0xff};
constexpr Rgba kCrimson{0xe8, 0x3f, 0x7f, 0xff};
constexpr Rgba kStarlight{0xf7, 0xf1, 0xff, 0xff};
constexpr Rgba kLavender{0xb6, 0xa3, 0xd4, 0xff};
constexpr Rgba kMutedSig{0x8e, 0x7a, 0xb0, 0xd0};

inline float clamp01(float v) { return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v); }

inline Rgba lerp_rgba(Rgba a, Rgba b, float t) {
    t = clamp01(t);
    return {
        static_cast<uint8_t>(a.r + (b.r - a.r) * t + 0.5f),
        static_cast<uint8_t>(a.g + (b.g - a.g) * t + 0.5f),
        static_cast<uint8_t>(a.b + (b.b - a.b) * t + 0.5f),
        static_cast<uint8_t>(a.a + (b.a - a.a) * t + 0.5f),
    };
}

/* Porter-Duff source-over alpha blending onto RGBA8 canvas */
inline void blend_px(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh, int x, int y, Rgba src) {
    if (x < 0 || y < 0 || x >= static_cast<int>(bw) || y >= static_cast<int>(bh) || src.a == 0) return;
    uint8_t *dst = &buf[(static_cast<size_t>(y) * bw + static_cast<size_t>(x)) * 4u];
    if (src.a == 255) {
        dst[0] = src.r;
        dst[1] = src.g;
        dst[2] = src.b;
        dst[3] = 255;
        return;
    }
    const float sa = src.a / 255.0f;
    const float da = dst[3] / 255.0f;
    const float oa = sa + da * (1.0f - sa);
    if (oa <= 1e-5f) return;
    const float inv_oa = 1.0f / oa;
    dst[0] = static_cast<uint8_t>(std::min(255.0f, (src.r * sa + dst[0] * da * (1.0f - sa)) * inv_oa + 0.5f));
    dst[1] = static_cast<uint8_t>(std::min(255.0f, (src.g * sa + dst[1] * da * (1.0f - sa)) * inv_oa + 0.5f));
    dst[2] = static_cast<uint8_t>(std::min(255.0f, (src.b * sa + dst[2] * da * (1.0f - sa)) * inv_oa + 0.5f));
    dst[3] = static_cast<uint8_t>(std::min(255.0f, oa * 255.0f + 0.5f));
}

/* Additive luminous glow blend */
inline void add_glow_px(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh, int x, int y, Rgba src, float intensity) {
    if (x < 0 || y < 0 || x >= static_cast<int>(bw) || y >= static_cast<int>(bh) || intensity <= 0.0f) return;
    uint8_t *dst = &buf[(static_cast<size_t>(y) * bw + static_cast<size_t>(x)) * 4u];
    const float k = clamp01(intensity) * (src.a / 255.0f);
    dst[0] = static_cast<uint8_t>(std::min(255.0f, dst[0] + src.r * k));
    dst[1] = static_cast<uint8_t>(std::min(255.0f, dst[1] + src.g * k));
    dst[2] = static_cast<uint8_t>(std::min(255.0f, dst[2] + src.b * k));
    dst[3] = static_cast<uint8_t>(std::min(255.0f, dst[3] + src.a * k * 0.65f));
}

/* Signed distance to a chamfered (beveled-corner) rectangle centered at (cx, cy) */
inline float sd_chamfer_box(float px, float py, float cx, float cy, float hw, float hh, float ch) {
    float dx = std::fabs(px - cx) - hw;
    float dy = std::fabs(py - cy) - hh;
    float d_box = std::max(dx, dy);
    float d_ch = (std::fabs(px - cx) + std::fabs(py - cy) - (hw + hh - ch)) * 0.70710678f;
    return std::max(d_box, d_ch);
}

/* Signed distance to a rounded pill/box */
inline float sd_round_box(float px, float py, float cx, float cy, float hw, float hh, float r) {
    float qx = std::fabs(px - cx) - (hw - r);
    float qy = std::fabs(py - cy) - (hh - r);
    float ox = std::max(qx, 0.0f);
    float oy = std::max(qy, 0.0f);
    return std::sqrt(ox * ox + oy * oy) + std::min(std::max(qx, qy), 0.0f) - r;
}

/* Signed distance to a line segment */
inline float sd_segment(float px, float py, float ax, float ay, float bx, float by) {
    float pax = px - ax, pay = py - ay;
    float bax = bx - ax, bay = by - ay;
    float denom = bax * bax + bay * bay;
    float h = denom > 1e-6f ? clamp01((pax * bax + pay * bay) / denom) : 0.0f;
    float dx = pax - bax * h;
    float dy = pay - bay * h;
    return std::sqrt(dx * dx + dy * dy);
}

void fill_rect_blend(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
                     int x0, int y0, int w, int h, Rgba col) {
    int x1 = std::min<int>(static_cast<int>(bw), x0 + w);
    int y1 = std::min<int>(static_cast<int>(bh), y0 + h);
    x0 = std::max(0, x0);
    y0 = std::max(0, y0);
    for (int y = y0; y < y1; ++y) {
        for (int x = x0; x < x1; ++x) {
            blend_px(buf, bw, bh, x, y, col);
        }
    }
}

void draw_round_pill(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
                     float x0, float y0, float w, float h, float r,
                     Rgba fill_l, Rgba fill_r, Rgba border, float border_w) {
    const float cx = x0 + w * 0.5f;
    const float cy = y0 + h * 0.5f;
    const float hw = w * 0.5f;
    const float hh = h * 0.5f;
    int ix0 = std::max(0, static_cast<int>(std::floor(x0 - 2.0f)));
    int iy0 = std::max(0, static_cast<int>(std::floor(y0 - 2.0f)));
    int ix1 = std::min<int>(static_cast<int>(bw), static_cast<int>(std::ceil(x0 + w + 2.0f)));
    int iy1 = std::min<int>(static_cast<int>(bh), static_cast<int>(std::ceil(y0 + h + 2.0f)));
    for (int y = iy0; y < iy1; ++y) {
        for (int x = ix0; x < ix1; ++x) {
            float d = sd_round_box(x + 0.5f, y + 0.5f, cx, cy, hw, hh, r);
            if (d > 1.2f) continue;
            float cov = clamp01(0.5f - d);
            if (cov > 0.0f) {
                float t = clamp01((x + 0.5f - x0) / std::max(1.0f, w));
                Rgba f = lerp_rgba(fill_l, fill_r, t);
                f.a = static_cast<uint8_t>(f.a * cov);
                blend_px(buf, bw, bh, x, y, f);
            }
            if (border_w > 0.0f && border.a > 0) {
                float bd = std::fabs(d + border_w * 0.5f) - border_w * 0.5f;
                float bcov = clamp01(0.6f - bd);
                if (bcov > 0.0f) {
                    Rgba b = border;
                    b.a = static_cast<uint8_t>(b.a * bcov);
                    blend_px(buf, bw, bh, x, y, b);
                }
            }
        }
    }
}

void draw_diamond(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
                  float cx, float cy, float radius, Rgba fill, Rgba glow) {
    int ix0 = std::max(0, static_cast<int>(std::floor(cx - radius - 5.0f)));
    int iy0 = std::max(0, static_cast<int>(std::floor(cy - radius - 5.0f)));
    int ix1 = std::min<int>(static_cast<int>(bw), static_cast<int>(std::ceil(cx + radius + 5.0f)));
    int iy1 = std::min<int>(static_cast<int>(bh), static_cast<int>(std::ceil(cy + radius + 5.0f)));
    for (int y = iy0; y < iy1; ++y) {
        for (int x = ix0; x < ix1; ++x) {
            float d = (std::fabs(x + 0.5f - cx) + std::fabs(y + 0.5f - cy)) - radius;
            if (d < 4.0f && glow.a > 0) {
                float g = std::exp(-std::max(0.0f, d) * 0.55f) * 0.55f;
                add_glow_px(buf, bw, bh, x, y, glow, g);
            }
            float cov = clamp01(0.55f - d);
            if (cov > 0.0f) {
                Rgba c = fill;
                c.a = static_cast<uint8_t>(c.a * cov);
                blend_px(buf, bw, bh, x, y, c);
            }
        }
    }
}

/* Signature Bayonetta 3 Triple-Moon Umbran Seal (central runic moon + flanking crescents + glowing '3' slash) */
void draw_umbran_triple_moon(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
                             float cx, float cy, float R, float alpha_scale) {
    const float span_x = R * 2.45f;
    const float span_y = R * 1.45f;
    int ix0 = std::max(0, static_cast<int>(std::floor(cx - span_x)));
    int iy0 = std::max(0, static_cast<int>(std::floor(cy - span_y)));
    int ix1 = std::min<int>(static_cast<int>(bw), static_cast<int>(std::ceil(cx + span_x)));
    int iy1 = std::min<int>(static_cast<int>(bh), static_cast<int>(std::ceil(cy + span_y)));

    const float side_dx = R * 1.18f;
    const float side_r = R * 0.72f;
    const float cut_off = R * 0.42f;
    const float cut_r = R * 0.62f;

    /* Stylized luminous '3' slash segments inspired by Bayonetta 3 emblem */
    const float s0x = cx - R * 0.28f, s0y = cy - R * 0.56f;
    const float s1x = cx + R * 0.34f, s1y = cy - R * 0.68f;
    const float s2x = cx - R * 0.14f, s2y = cy - R * 0.04f;
    const float s3x = cx + R * 0.26f, s3y = cy + R * 0.20f;
    const float s4x = cx - R * 0.22f, s4y = cy + R * 0.74f;

    for (int y = iy0; y < iy1; ++y) {
        for (int x = ix0; x < ix1; ++x) {
            const float px = x + 0.5f;
            const float py = y + 0.5f;
            const float dx = px - cx;
            const float dy = py - cy;
            const float dist = std::sqrt(dx * dx + dy * dy);
            const float ang = std::atan2(dy, dx);

            /* Soft violet/magenta aura behind seal */
            if (dist < R * 1.65f) {
                float aura = std::exp(-(dist * dist) / (R * R * 1.35f)) * 0.32f * alpha_scale;
                Rgba glow = lerp_rgba(kVioletCore, kMagentaGlow, clamp01(0.5f + dy / (2.0f * R)));
                add_glow_px(buf, bw, bh, x, y, glow, aura);
            }

            /* Left & Right flanking Umbran crescents */
            for (int side : {-1, 1}) {
                float sx = cx + side * side_dx;
                float d_outer = std::hypot(px - sx, py - cy) - side_r;
                float d_cut = std::hypot(px - (sx + side * cut_off), py - cy) - cut_r;
                float d_cresc = std::max(d_outer, -d_cut);
                if (d_cresc < 1.2f) {
                    /* Dark etched interior + glowing violet rim */
                    float cov = clamp01(0.5f - d_cresc);
                    float rim = clamp01(1.35f - std::fabs(d_cresc));
                    Rgba fill = {0x3d, 0x1e, 0x68, static_cast<uint8_t>(110 * cov * alpha_scale)};
                    blend_px(buf, bw, bh, x, y, fill);
                    if (rim > 0.0f) {
                        Rgba edge = lerp_rgba(kVioletBright, kMagentaGlow, clamp01(0.5f + dy / (2.0f * side_r)));
                        edge.a = static_cast<uint8_t>(220 * rim * alpha_scale);
                        blend_px(buf, bw, bh, x, y, edge);
                    }
                    /* Subtle inner runic arc inside crescent */
                    float arc_d = std::fabs(std::hypot(px - sx, py - cy) - side_r * 0.80f);
                    if (d_cresc < -1.0f && arc_d < 0.85f) {
                        Rgba rune = kVioletBright;
                        rune.a = static_cast<uint8_t>(115 * (1.0f - arc_d / 0.85f) * alpha_scale);
                        blend_px(buf, bw, bh, x, y, rune);
                    }
                }
            }

            /* Central Umbran Moon Disc & Concentric Runic Rings */
            if (dist <= R + 1.5f) {
                float disc_cov = clamp01(0.5f - (dist - R));
                if (disc_cov > 0.0f) {
                    Rgba disc = lerp_rgba({0x2a, 0x13, 0x4b, 175}, {0x15, 0x09, 0x2a, 200}, clamp01(dist / R));
                    disc.a = static_cast<uint8_t>(disc.a * disc_cov * alpha_scale);
                    blend_px(buf, bw, bh, x, y, disc);
                }

                /* Outer bright moon ring */
                float r_out = std::fabs(dist - R);
                if (r_out < 1.6f) {
                    Rgba ring = lerp_rgba(kVioletBright, kMagentaGlow, clamp01(0.5f + dy / (2.0f * R)));
                    ring.a = static_cast<uint8_t>(240 * clamp01(1.0f - r_out / 1.6f) * alpha_scale);
                    blend_px(buf, bw, bh, x, y, ring);
                }

                /* Inner concentric ring + clockwork runic ticks */
                float r_mid = std::fabs(dist - R * 0.78f);
                if (r_mid < 1.0f) {
                    Rgba ring = kVioletBright;
                    ring.a = static_cast<uint8_t>(150 * (1.0f - r_mid) * alpha_scale);
                    blend_px(buf, bw, bh, x, y, ring);
                }
                if (dist > R * 0.81f && dist < R * 0.96f) {
                    float sector = std::fmod((ang + 3.14159265f) * (24.0f / 6.2831853f), 1.0f);
                    if (sector < 0.24f) {
                        Rgba tick = kGoldBright;
                        tick.a = static_cast<uint8_t>(120 * alpha_scale);
                        blend_px(buf, bw, bh, x, y, tick);
                    }
                }

                /* Offset inner sub-moon circle (authentic Bayo3 clockwork motif) */
                float sub_d = std::fabs(std::hypot(dx + R * 0.26f, dy + R * 0.22f) - R * 0.34f);
                if (sub_d < 1.0f) {
                    Rgba sub = kVioletBright;
                    sub.a = static_cast<uint8_t>(135 * (1.0f - sub_d) * alpha_scale);
                    blend_px(buf, bw, bh, x, y, sub);
                }
            }

            /* Radiant Bayonetta 3 lightning-slash '3' centerpiece */
            float d_sl = std::min({
                sd_segment(px, py, s0x, s0y, s1x, s1y),
                sd_segment(px, py, s1x, s1y, s2x, s2y),
                sd_segment(px, py, s2x, s2y, s3x, s3y),
                sd_segment(px, py, s3x, s3y, s4x, s4y),
            });
            if (d_sl < 6.0f) {
                float glow = std::exp(-d_sl * 0.55f) * 0.85f * alpha_scale;
                add_glow_px(buf, bw, bh, x, y, kMagentaGlow, glow);
                float core = clamp01(1.35f - d_sl);
                if (core > 0.0f) {
                    Rgba w = kStarlight;
                    w.a = static_cast<uint8_t>(255 * core * alpha_scale);
                    blend_px(buf, bw, bh, x, y, w);
                }
            }
        }
    }
}

/* Crisp 5x7 uppercase + digit + symbol bitmap font */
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

int measure_text(const char *text, int scale, int letter_gap) {
    if (!text || !*text) return 0;
    int len = static_cast<int>(std::strlen(text));
    return len * (5 * scale + letter_gap) - letter_gap;
}

void draw_text(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
               int x, int y, int scale, const char *text, Rgba col,
               int letter_gap = -1, bool shadow = true) {
    if (letter_gap < 0) letter_gap = scale;
    int cx = x;
    const Rgba sh{0x05, 0x02, 0x0c, static_cast<uint8_t>(col.a * 0.72f)};
    for (const char *p = text; *p; ++p) {
        const uint8_t *rows = find_glyph(*p);
        for (int ry = 0; ry < 7; ++ry) {
            uint8_t bits = rows[ry];
            for (int rx = 0; rx < 5; ++rx) {
                if (bits & (0x10u >> rx)) {
                    if (shadow) {
                        fill_rect_blend(buf, bw, bh, cx + rx * scale + 1, y + ry * scale + 1, scale, scale, sh);
                    }
                    fill_rect_blend(buf, bw, bh, cx + rx * scale, y + ry * scale, scale, scale, col);
                }
            }
        }
        cx += 5 * scale + letter_gap;
    }
}

void draw_filigree_divider(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
                           int x0, int x1, int y, bool center_jewel) {
    const int mid = (x0 + x1) / 2;
    const float half = std::max(1.0f, static_cast<float>(x1 - x0) * 0.5f);
    for (int x = x0; x <= x1; ++x) {
        float t = 1.0f - std::fabs(static_cast<float>(x - mid)) / half;
        float fade = t * t;
        Rgba c = lerp_rgba(kVioletCore, kGoldBright, fade);
        c.a = static_cast<uint8_t>(210.0f * fade);
        blend_px(buf, bw, bh, x, y, c);
        if (fade > 0.35f) {
            Rgba c2 = kVioletBright;
            c2.a = static_cast<uint8_t>(70.0f * fade);
            blend_px(buf, bw, bh, x, y + 1, c2);
        }
    }
    if (center_jewel) {
        draw_diamond(buf, bw, bh, static_cast<float>(mid), static_cast<float>(y) + 0.5f, 4.5f, kGoldBright, kMagentaGlow);
    }
}

int measure_text_f(const char *text, float scale, int letter_gap) {
    if (!text || !*text) return 0;
    int len = static_cast<int>(std::strlen(text));
    int gw = static_cast<int>(std::round(5.0f * scale));
    return len * (gw + letter_gap) - letter_gap;
}

void draw_text_f(std::vector<uint8_t> &buf, uint32_t bw, uint32_t bh,
                 int x, int y, float scale, const char *text, Rgba col,
                 int letter_gap = 1, bool shadow = true) {
    int cx = x;
    int gw = static_cast<int>(std::round(5.0f * scale));
    int gh = static_cast<int>(std::round(7.0f * scale));
    const Rgba sh{0x05, 0x02, 0x0c, static_cast<uint8_t>(col.a * 0.72f)};
    for (const char *p = text; *p; ++p) {
        const uint8_t *rows = find_glyph(*p);
        for (int py = 0; py < gh; ++py) {
            int ry = std::min(6, static_cast<int>(py / scale));
            uint8_t bits = rows[ry];
            for (int px = 0; px < gw; ++px) {
                int rx = std::min(4, static_cast<int>(px / scale));
                if (bits & (0x10u >> rx)) {
                    if (shadow) blend_px(buf, bw, bh, cx + px + 1, y + py + 1, sh);
                    blend_px(buf, bw, bh, cx + px, y + py, col);
                }
            }
        }
        cx += gw + letter_gap;
    }
}

/* Menu & HUD state */
std::mutex g_ui_mtx;
bool g_menu_open = false;
bool g_hud_enabled = true;
bool g_ini_synced = false;
int g_selected_row = 0;
constexpr int kMenuRows = 8;

const int kVolSteps[] = {100, 75, 50, 25, 0};
int g_vol_idx = 0;

struct ResOpt {
    const char *label;
    const char *hud_label;
    const char *value;
    float scale;
};
constexpr ResOpt kResOpts[] = {
    {"4K (EXP)", "4K", "3840x2160", 2.00f},   /* 3 bars (Experimental) */
    {"1440P", "1440P", "2560x1440", 1.33f},   /* 2 bars (Standard Default) */
    {"1080P", "1080P", "1920x1080", 1.00f},   /* 1 bar (Minimum) */
};
constexpr int kResCount = 3;
int g_res_idx = 1;      /* default 1440P (standard) */
int g_boot_res_idx = 1; /* resolution active at boot for RESTART badge */

constexpr const char *kHudPosKeys[5] = {
    "top_right", "top_center", "top_left", "bottom_left", "bottom_right",
};
constexpr const char *kHudPosLabels[6] = {
    "TOP-RIGHT", "TOP-CENTER", "TOP-LEFT", "BOT-LEFT", "BOT-RIGHT", "OFF",
};

struct LangOpt {
    const char *label;
    const char *code;
};
constexpr LangOpt kLangOpts[] = {
    {"ESPANOL", "es"},
    {"EN-US", "en-US"},
    {"JA-JP", "ja"},
    {"FR-FR", "fr"},
    {"DE-DE", "de"},
    {"IT-IT", "it"},
    {"KO-KR", "ko"},
    {"ZH-CN", "zh-Hans"},
};
constexpr int kLangCount = 8;
int g_lang_idx = 1; /* default EN-US ("en-US") */

uint32_t g_prev_btns = 0;
uint64_t g_ui_version = 1;
std::vector<uint8_t> g_rgba;
uint32_t g_rgba_w = 0;
uint32_t g_rgba_h = 0;

int g_fps_mode_idx = 0; /* 0 = 60 FPS (default unlocked), 1 = 30 FPS (locked) */
constexpr const char *kFpsModeLabels[2] = {"60 FPS", "30 FPS"};
uint64_t g_fps_last_tsc = 0;
uint64_t g_fps_frames = 0;
std::atomic<uint64_t> g_fg_extra_frames{0};
float g_fps_value = 0.0f;
float g_ms_value = 0.0f;
uint64_t g_tsc_freq_cached = 0;

void load_ps5_ini_once_locked() {
    if (g_ini_synced) return;
    g_ini_synced = true;
    int loaded_cap = 60;
    char path[300];
    std::snprintf(path, sizeof(path), "%s/bayo3.ini", port_ps5_data_root());
    FILE *f = std::fopen(path, "rb");
    if (!f) {
        f = std::fopen("/app0/bayo3.ini", "rb");
    }
    if (f) {
        char line[256];
        while (std::fgets(line, sizeof(line), f)) {
            char key[64] = {0}, val[128] = {0};
            if (std::sscanf(line, " %63[^= \t] = %127s", key, val) != 2) continue;
            if (std::strcmp(key, "fps_hud") == 0) {
                g_hud_enabled = (std::atoi(val) != 0);
            } else if (std::strcmp(key, "fps_hud_pos") == 0) {
                if (std::strcmp(val, "off") == 0) {
                    g_hud_enabled = false;
                } else {
                    for (int i = 0; i < 5; ++i) {
                        if (std::strcmp(kHudPosKeys[i], val) == 0) {
                            g_ps5_hud_pos.store(i, std::memory_order_release);
                            break;
                        }
                    }
                }
            } else if (std::strcmp(key, "audio_volume") == 0) {
                int v = std::atoi(val);
                for (int i = 0; i < 5; ++i) {
                    if (kVolSteps[i] == v) {
                        g_vol_idx = i;
                        g_ps5_audio_volume_pct.store(v, std::memory_order_release);
                        break;
                    }
                }
            } else if (std::strcmp(key, "render_res") == 0) {
                for (int i = 0; i < kResCount; ++i) {
                    if (std::strcmp(kResOpts[i].value, val) == 0) {
                        g_res_idx = i;
                        g_ps5_render_scale.store(kResOpts[i].scale, std::memory_order_release);
                        break;
                    }
                }
            } else if (std::strcmp(key, "language") == 0) {
                for (int i = 0; i < kLangCount; ++i) {
                    if (std::strcmp(kLangOpts[i].code, val) == 0) {
                        g_lang_idx = i;
                        break;
                    }
                }
            } else if (std::strcmp(key, "swap_confirm") == 0) {
                g_ps5_swap_confirm.store(std::atoi(val) != 0, std::memory_order_release);
            } else if (std::strcmp(key, "fps_cap") == 0) {
                loaded_cap = (std::atoi(val) == 30) ? 30 : 60;
            }
        }
        std::fclose(f);
    }
    g_fps_mode_idx = (loaded_cap == 30) ? 1 : 0;
    g_ps5_fps_cap.store(loaded_cap, std::memory_order_release);
    g_ps5_framegen_mode.store(0, std::memory_order_release);
    g_boot_res_idx = g_res_idx;

    /* Also check language.txt (<data_root> -> /app0 fallback) */
    std::snprintf(path, sizeof(path), "%s/language.txt", port_ps5_data_root());
    FILE *lf = std::fopen(path, "rb");
    if (!lf) {
        lf = std::fopen("/app0/language.txt", "rb");
    }
    if (lf) {
        char lbuf[64] = {0};
        if (std::fscanf(lf, " %63s", lbuf) == 1) {
            for (int i = 0; i < kLangCount; ++i) {
                if (std::strcmp(kLangOpts[i].code, lbuf) == 0) {
                    g_lang_idx = i;
                    break;
                }
            }
        }
        std::fclose(lf);
    }
}

void save_ps5_ini_locked() {
    char path[300];
    std::snprintf(path, sizeof(path), "%s/bayo3.ini", port_ps5_data_root());
    const int hud_pos = std::clamp(g_ps5_hud_pos.load(std::memory_order_relaxed), 0, 4);
    if (FILE *f = std::fopen(path, "wb")) {
        std::fprintf(f, "# Bayonetta 3 PS5 (PPSA99204) settings\n");
        std::fprintf(f, "fps_hud = %d\n", g_hud_enabled ? 1 : 0);
        std::fprintf(f, "fps_hud_pos = %s\n", kHudPosKeys[hud_pos]);
        std::fprintf(f, "audio_volume = %d\n", kVolSteps[g_vol_idx]);
        std::fprintf(f, "render_res = %s\n", kResOpts[g_res_idx].value);
        std::fprintf(f, "language = %s\n", kLangOpts[g_lang_idx].code);
        std::fprintf(f, "fps_cap = %d\n", (g_fps_mode_idx == 0) ? 60 : 30);
        std::fprintf(f, "frame_gen = 0\n");
        std::fprintf(f, "swap_confirm = %d\n", g_ps5_swap_confirm.load() ? 1 : 0);
        std::fclose(f);
    }
    /* Write <data_root>/language.txt so upstream desired_language() picks it up immediately on boot */
    std::snprintf(path, sizeof(path), "%s/language.txt", port_ps5_data_root());
    if (FILE *lf = std::fopen(path, "wb")) {
        std::fprintf(lf, "%s\n", kLangOpts[g_lang_idx].code);
        std::fclose(lf);
    }
}

void render_hud_locked() {
    constexpr uint32_t W = 440;
    constexpr uint32_t H = 44;
    g_rgba.assign(static_cast<size_t>(W) * H * 4u, 0);
    g_rgba_w = W;
    g_rgba_h = H;

    const float cx = W * 0.5f;
    const float cy = H * 0.5f;
    const float hw = (W - 6.0f) * 0.5f;
    const float hh = (H - 6.0f) * 0.5f;
    const float ch = 10.0f;

    /* Chamfered obsidian glass HUD pill with subtle amethyst-to-gold rim */
    for (uint32_t y = 0; y < H; ++y) {
        const float ty = static_cast<float>(y) / static_cast<float>(H);
        for (uint32_t x = 0; x < W; ++x) {
            const float px = x + 0.5f;
            const float py = y + 0.5f;
            const float d = sd_chamfer_box(px, py, cx, cy, hw, hh, ch);
            if (d > 2.5f) continue;
            if (d > 0.0f) {
                float aura = std::exp(-d * 1.1f) * 0.35f;
                add_glow_px(g_rgba, W, H, static_cast<int>(x), static_cast<int>(y), kVioletCore, aura);
            }
            float cov = clamp01(0.5f - d);
            if (cov > 0.0f) {
                Rgba bg = lerp_rgba(kObsidianTop, kObsidianBot, ty);
                bg.a = static_cast<uint8_t>(224.0f * cov);
                blend_px(g_rgba, W, H, static_cast<int>(x), static_cast<int>(y), bg);
            }
            float bd = std::fabs(d + 0.8f) - 0.8f;
            float bcov = clamp01(0.55f - bd);
            if (bcov > 0.0f) {
                float tx = static_cast<float>(x) / static_cast<float>(W);
                Rgba edge = lerp_rgba(kGoldBright, kVioletBright, clamp01(tx * 1.3f));
                edge.a = static_cast<uint8_t>(235.0f * bcov);
                blend_px(g_rgba, W, H, static_cast<int>(x), static_cast<int>(y), edge);
            }
        }
    }

    /* Mini glowing Umbran Moon & gold diamond emblem on left */
    draw_diamond(g_rgba, W, H, 20.0f, cy, 5.5f, kGoldBright, kMagentaGlow);

    draw_text(g_rgba, W, H, 34, 15, 2, "BAYO3", kGoldBright, 2);
    fill_rect_blend(g_rgba, W, H, 104, 12, 1, 20, {0xc7, 0x7d, 0xff, 0x88});

    const char *res_tag = kResOpts[std::clamp(g_boot_res_idx, 0, kResCount - 1)].hud_label;
    draw_text(g_rgba, W, H, 114, 15, 2, res_tag, kLavender, 2);
    fill_rect_blend(g_rgba, W, H, 184, 12, 1, 20, {0xc7, 0x7d, 0xff, 0x88});

    char ftxt[24];
    std::snprintf(ftxt, sizeof(ftxt), "%4.1f FPS", g_fps_value);
    Rgba fcol = (g_fps_value > 0.1f && g_fps_value < 25.0f) ? kCrimson : kStarlight;
    draw_text(g_rgba, W, H, 196, 15, 2, ftxt, fcol, 2);

    char mtxt[24];
    std::snprintf(mtxt, sizeof(mtxt), "%4.1f MS", g_ms_value);
    draw_text(g_rgba, W, H, 314, 15, 2, mtxt, kLavender, 1);

    ++g_ui_version;
}

void render_menu_locked() {
    load_ps5_ini_once_locked();
    constexpr uint32_t W = 680;
    constexpr uint32_t H = 626;
    g_rgba.assign(static_cast<size_t>(W) * H * 4u, 0);
    g_rgba_w = W;
    g_rgba_h = H;

    const float cx = W * 0.5f;
    const float cy = H * 0.5f;
    const float pad = 14.0f;
    const float hw = (W - pad * 2.0f) * 0.5f;
    const float hh = (H - pad * 2.0f) * 0.5f;
    const float ch = 22.0f;

    /* 1. Outer soft amethyst/magenta aura + chamfered obsidian glass panel + double gothic frame */
    for (uint32_t y = 0; y < H; ++y) {
        const float py = y + 0.5f;
        const float ty = clamp01((py - pad) / (H - pad * 2.0f));
        for (uint32_t x = 0; x < W; ++x) {
            const float px = x + 0.5f;
            const float tx = clamp01((px - pad) / (W - pad * 2.0f));
            const float d = sd_chamfer_box(px, py, cx, cy, hw, hh, ch);

            if (d > 14.0f) continue;

            /* Luminous outer Umbran shadow/glow */
            if (d > 0.0f) {
                float glow = std::exp(-d * 0.24f) * 0.52f;
                Rgba aura = lerp_rgba(kVioletCore, kMagentaGlow, std::fabs(tx - 0.5f) * 1.6f);
                add_glow_px(g_rgba, W, H, static_cast<int>(x), static_cast<int>(y), aura, glow);
                continue;
            }

            /* Deep midnight-obsidian vertical gradient interior */
            float cov = clamp01(0.5f - d);
            Rgba bg = lerp_rgba(kObsidianTop, kObsidianBot, ty);
            /* Subtle radial amethyst nebula bloom centered behind the header crest */
            float nd = std::hypot((px - cx) / 260.0f, (py - 84.0f) / 110.0f);
            float neb = std::exp(-nd * nd * 1.8f) * 0.42f;
            bg = lerp_rgba(bg, {0x3c, 0x16, 0x69, 0xf0}, neb);
            bg.a = static_cast<uint8_t>(bg.a * cov);
            blend_px(g_rgba, W, H, static_cast<int>(x), static_cast<int>(y), bg);

            /* Outer glowing violet-to-magenta chamfered rim (2.2 px) */
            float r_out = std::fabs(d + 1.1f) - 1.1f;
            if (r_out < 0.8f) {
                float rcov = clamp01(0.6f - r_out);
                Rgba rim = lerp_rgba(kVioletBright, kMagentaGlow, 0.5f + 0.5f * std::sin((tx + ty) * 3.14159f));
                rim.a = static_cast<uint8_t>(245.0f * rcov);
                blend_px(g_rgba, W, H, static_cast<int>(x), static_cast<int>(y), rim);
            }

            /* Inner antique moonlit-gold filigree frame inset by 8 px */
            const float d_in = sd_chamfer_box(px, py, cx, cy, hw - 8.0f, hh - 8.0f, ch - 4.0f);
            float r_in = std::fabs(d_in + 0.55f) - 0.55f;
            if (r_in < 0.7f) {
                float icov = clamp01(0.55f - r_in);
                Rgba gold = lerp_rgba(kGoldAntique, kGoldBright, 1.0f - std::fabs(tx - 0.5f) * 1.4f);
                gold.a = static_cast<uint8_t>(185.0f * icov);
                blend_px(g_rgba, W, H, static_cast<int>(x), static_cast<int>(y), gold);
            }
        }
    }

    /* Corner filigree jewels */
    draw_diamond(g_rgba, W, H, pad + 20.0f, pad + 20.0f, 3.8f, kGoldBright, kVioletBright);
    draw_diamond(g_rgba, W, H, W - pad - 20.0f, pad + 20.0f, 3.8f, kGoldBright, kVioletBright);
    draw_diamond(g_rgba, W, H, pad + 20.0f, H - pad - 20.0f, 3.8f, kGoldBright, kVioletBright);
    draw_diamond(g_rgba, W, H, W - pad - 20.0f, H - pad - 20.0f, 3.8f, kGoldBright, kVioletBright);

    /* 2. Signature Bayonetta 3 Triple-Moon Umbran Seal Header Crest */
    draw_umbran_triple_moon(g_rgba, W, H, cx, 72.0f, 36.0f, 0.92f);

    /* Centered Spaced Title: B A Y O N E T T A  3 */
    const char *title = "BAYONETTA 3";
    int tw = measure_text(title, 3, 6);
    draw_text(g_rgba, W, H, static_cast<int>(cx) - tw / 2, 114, 3, title, kGoldBright, 6, true);

    /* Subtle subtitle badge */
    const char *sub = "UMBRAN PS5 MENU";
    int sw = measure_text(sub, 1, 3);
    draw_text(g_rgba, W, H, static_cast<int>(cx) - sw / 2, 142, 1, sub, kLavender, 3, true);

    /* Top-right compact FPS telemetry pill inside header */
    char perf[24];
    std::snprintf(perf, sizeof(perf), "%.1f FPS", g_fps_value);
    draw_round_pill(g_rgba, W, H, W - 134.0f, 32.0f, 98.0f, 24.0f, 11.0f,
                    {0x22, 0x0e, 0x3b, 0xcc}, {0x32, 0x14, 0x54, 0xcc}, kGoldAntique, 1.0f);
    int pw = measure_text(perf, 1, 2);
    draw_text(g_rgba, W, H, static_cast<int>(W - 134.0f + (98.0f - pw) * 0.5f), 40, 1, perf, kGoldBright, 2, false);

    /* Gold filigree header divider */
    draw_filigree_divider(g_rgba, W, H, 44, static_cast<int>(W) - 44, 158, true);

    /* 3. Interactive Essential PS5 Option Rows (localized EN / ES) */
    const bool es_ui = (g_lang_idx == 0);
    const char *labels_en[kMenuRows] = {
        "FPS HUD",
        "AUDIO VOLUME",
        "RESOLUTION",
        "FPS MODE",
        "LANGUAGE",
        "CONFIRM BUTTON",
        "SAVE & RESUME",
        "EXIT TO PS5 HOME",
    };
    const char *labels_es[kMenuRows] = {
        "HUD DE FPS",
        "VOLUMEN AUDIO",
        "RESOLUCION",
        "MODO DE FPS",
        "IDIOMA",
        "BOTON ACEPTAR",
        "GUARDAR Y SEGUIR",
        "SALIR AL INICIO",
    };
    const char *const *labels = es_ui ? labels_es : labels_en;

    for (int i = 0; i < kMenuRows; ++i) {
        const int ry = 172 + i * 48;
        const bool sel = (i == g_selected_row);
        const bool is_exit = (i == 7);
        const bool is_save = (i == 6);

        if (sel) {
            Rgba row_l = is_exit ? Rgba{0x4b, 0x10, 0x2a, 0xd8} : Rgba{0x3c, 0x17, 0x66, 0xdc};
            Rgba row_r = is_exit ? Rgba{0x22, 0x08, 0x16, 0x90} : Rgba{0x1c, 0x0b, 0x33, 0x90};
            Rgba row_b = is_exit ? kCrimson : kVioletBright;
            draw_round_pill(g_rgba, W, H, 38.0f, static_cast<float>(ry), static_cast<float>(W - 76), 40.0f, 8.0f,
                            row_l, row_r, row_b, 1.2f);
            /* Glowing left gold/crimson indicator jewel */
            draw_diamond(g_rgba, W, H, 52.0f, static_cast<float>(ry + 20), 4.8f,
                         is_exit ? kCrimson : kGoldBright, is_exit ? kCrimson : kMagentaGlow);
        } else {
            /* Subtle dark glass resting row */
            draw_round_pill(g_rgba, W, H, 38.0f, static_cast<float>(ry), static_cast<float>(W - 76), 40.0f, 8.0f,
                            {0x14, 0x09, 0x24, 0x66}, {0x0e, 0x06, 0x1a, 0x44}, {0x7b, 0x4b, 0xa8, 0x38}, 1.0f);
        }

        Rgba lcol = is_exit ? (sel ? kCrimson : kLavender)
                            : (is_save && sel ? kGoldBright : (sel ? kGoldBright : kStarlight));
        draw_text(g_rgba, W, H, 68, ry + 13, 2, labels[i], lcol, 2, true);

        /* Right-side bespoke visual controls */
        const float ctrl_x = 396.0f;
        if (i == 0) {
            /* FPS HUD 5-Position + OFF Cycle Pill */
            const int cur_slot = g_hud_enabled ? std::clamp(g_ps5_hud_pos.load(std::memory_order_relaxed), 0, 4) : 5;
            const bool on = (cur_slot < 5);
            char htxt[32];
            std::snprintf(htxt, sizeof(htxt), "< %s >", kHudPosLabels[cur_slot]);
            draw_round_pill(g_rgba, W, H, ctrl_x + 24.0f, static_cast<float>(ry + 8), 184.0f, 24.0f, 11.0f,
                            on ? Rgba{0x5a, 0x22, 0x99, 0xee} : Rgba{0x1a, 0x12, 0x29, 0xdd},
                            on ? Rgba{0xa3, 0x35, 0xd8, 0xee} : Rgba{0x24, 0x19, 0x36, 0xdd},
                            sel ? kGoldBright : (on ? kGoldAntique : kVioletDeep), 1.0f);
            int hw_t = measure_text(htxt, 2, 1);
            draw_text(g_rgba, W, H, static_cast<int>(ctrl_x + 24.0f + (184.0f - hw_t) * 0.5f), ry + 13, 2, htxt,
                      on ? kStarlight : kLavender, 1, false);
        } else if (i == 1) {
            /* Audio Volume Gradient Bar + Percentage */
            const int vol = kVolSteps[g_vol_idx];
            const float bar_x = ctrl_x;
            const float bar_w = 136.0f;
            const float bar_y = static_cast<float>(ry + 14);
            draw_round_pill(g_rgba, W, H, bar_x, bar_y, bar_w, 12.0f, 6.0f,
                            {0x16, 0x0b, 0x28, 0xe0}, {0x1c, 0x0e, 0x32, 0xe0}, kVioletDeep, 1.0f);
            if (vol > 0) {
                float fw = std::max(12.0f, bar_w * (vol / 100.0f));
                draw_round_pill(g_rgba, W, H, bar_x, bar_y, fw, 12.0f, 6.0f,
                                kVioletCore, kMagentaGlow, kGoldBright, 0.8f);
                draw_diamond(g_rgba, W, H, bar_x + fw - 4.0f, bar_y + 6.0f, 4.5f, kGoldBright, kMagentaGlow);
            }
            char vtxt[16];
            if (vol == 0) std::snprintf(vtxt, sizeof(vtxt), "MUTE");
            else std::snprintf(vtxt, sizeof(vtxt), "%3d%%", vol);
            draw_text(g_rgba, W, H, static_cast<int>(bar_x + bar_w + 14.0f), ry + 13, 2, vtxt,
                      sel ? kGoldBright : kLavender, 2, false);
        } else if (i == 2) {
            /* Resolution 3-Step Meter (4K (EXP) / 1440P / 1080P) + Non-Clipping RESTART Pill */
            const int active_segs = kResCount - g_res_idx;
            const float bar_x = ctrl_x;
            for (int s = 0; s < 3; ++s) {
                bool lit = (s < active_segs);
                draw_round_pill(g_rgba, W, H, bar_x + s * 24.0f, static_cast<float>(ry + 14), 20.0f, 12.0f, 5.0f,
                                lit ? kVioletCore : Rgba{0x16, 0x0b, 0x28, 0xd0},
                                lit ? kMagentaGlow : Rgba{0x1a, 0x0d, 0x2e, 0xd0},
                                lit ? kGoldBright : kVioletDeep, 0.9f);
            }
            const char *rtxt = kResOpts[g_res_idx].label;
            draw_text(g_rgba, W, H, static_cast<int>(bar_x + 76.0f), ry + 13, 2, rtxt,
                      sel ? kGoldBright : kLavender, 1, false);
            if (g_res_idx != g_boot_res_idx) {
                const float rpx = 568.0f;
                const float rpw = 56.0f;
                draw_round_pill(g_rgba, W, H, rpx, static_cast<float>(ry + 11), rpw, 18.0f, 8.0f,
                                {0x5b, 0x16, 0x35, 0xe8}, {0x8a, 0x22, 0x4f, 0xe8}, kGoldBright, 1.0f);
                const char *rst = "RESTART";
                int rsw = measure_text(rst, 1, 1);
                draw_text(g_rgba, W, H, static_cast<int>(rpx + (rpw - rsw) * 0.5f), ry + 17, 1, rst, kGoldBright, 1, false);
            }
        } else if (i == 3) {
            /* FPS Mode Pill (< 60 FPS > / < 30 FPS >) */
            char mtxt[32];
            std::snprintf(mtxt, sizeof(mtxt), "< %s >", kFpsModeLabels[g_fps_mode_idx]);
            draw_round_pill(g_rgba, W, H, ctrl_x + 24.0f, static_cast<float>(ry + 8), 184.0f, 24.0f, 11.0f,
                            Rgba{0x24, 0x10, 0x42, 0xd8}, Rgba{0x38, 0x18, 0x62, 0xd8},
                            sel ? kGoldBright : kVioletCore, 1.0f);
            int mw_t = measure_text(mtxt, 2, 1);
            draw_text(g_rgba, W, H, static_cast<int>(ctrl_x + 24.0f + (184.0f - mw_t) * 0.5f), ry + 13, 2, mtxt,
                      sel ? kStarlight : kLavender, 1, false);
        } else if (i == 4) {
            /* Language Selector Pill (writes bayo3.ini + language.txt) */
            char ltxt[32];
            std::snprintf(ltxt, sizeof(ltxt), "< %s >", kLangOpts[g_lang_idx].label);
            draw_round_pill(g_rgba, W, H, ctrl_x + 48.0f, static_cast<float>(ry + 8), 160.0f, 24.0f, 11.0f,
                            {0x24, 0x10, 0x42, 0xd8}, {0x38, 0x18, 0x62, 0xd8},
                            sel ? kGoldBright : kVioletCore, 1.0f);
            int lw_t = measure_text(ltxt, 2, 1);
            draw_text(g_rgba, W, H, static_cast<int>(ctrl_x + 48.0f + (160.0f - lw_t) * 0.5f), ry + 13, 2, ltxt,
                      sel ? kStarlight : kLavender, 1, false);
        } else if (i == 5) {
            /* Confirm Button Pill */
            const bool swap = g_ps5_swap_confirm.load();
            const char *btxt = swap ? "CROSS (PS5)" : "CIRCLE (NX)";
            draw_round_pill(g_rgba, W, H, ctrl_x + 48.0f, static_cast<float>(ry + 8), 160.0f, 24.0f, 11.0f,
                            {0x24, 0x10, 0x42, 0xd8}, {0x38, 0x18, 0x62, 0xd8},
                            sel ? kGoldBright : kVioletCore, 1.0f);
            int bw_t = measure_text(btxt, 2, 1);
            draw_text(g_rgba, W, H, static_cast<int>(ctrl_x + 48.0f + (160.0f - bw_t) * 0.5f), ry + 13, 2, btxt,
                      sel ? kStarlight : kLavender, 1, false);
        } else if (i == 6) {
            /* Save & Resume Action Pill */
            draw_round_pill(g_rgba, W, H, ctrl_x + 80.0f, static_cast<float>(ry + 8), 128.0f, 24.0f, 11.0f,
                            sel ? Rgba{0x6b, 0x4b, 0x18, 0xe8} : Rgba{0x22, 0x14, 0x35, 0xc0},
                            sel ? Rgba{0xa8, 0x7d, 0x2d, 0xe8} : Rgba{0x2c, 0x18, 0x44, 0xc0},
                            sel ? kGoldBright : kGoldAntique, 1.1f);
            const char *atxt = "APPLY";
            int aw = measure_text(atxt, 2, 2);
            draw_text(g_rgba, W, H, static_cast<int>(ctrl_x + 80.0f + (128.0f - aw) * 0.5f), ry + 13, 2, atxt,
                      sel ? kStarlight : kGoldBright, 2, false);
        } else if (i == 7) {
            /* Exit to PS5 Home Action Pill */
            draw_round_pill(g_rgba, W, H, ctrl_x + 80.0f, static_cast<float>(ry + 8), 128.0f, 24.0f, 11.0f,
                            sel ? Rgba{0x7a, 0x16, 0x3d, 0xe8} : Rgba{0x24, 0x0c, 0x1d, 0xc0},
                            sel ? Rgba{0xb8, 0x26, 0x5c, 0xe8} : Rgba{0x30, 0x10, 0x26, 0xc0},
                            sel ? kCrimson : Rgba{0x8a, 0x2c, 0x52, 0xaa}, 1.1f);
            const char *qtxt = "QUIT";
            int qw = measure_text(qtxt, 2, 2);
            draw_text(g_rgba, W, H, static_cast<int>(ctrl_x + 80.0f + (128.0f - qw) * 0.5f), ry + 13, 2, qtxt,
                      sel ? kStarlight : kCrimson, 2, false);
        }
    }

    /* 4. Subtle Footer Bar + 1/3-smaller Discreet Bottom-Right Port Signature */
    draw_filigree_divider(g_rgba, W, H, 44, static_cast<int>(W) - 44, H - 62, false);

    draw_text_f(g_rgba, W, H, 48, H - 46, 1.4f, "L1+R1+OPT / L3+R3  D-PAD  O/X", kLavender, 2, true);

    /* Discreet signature ~1/3 smaller than 2x (1.4x = 7x10px) tucked in bottom-right corner */
    const char *sig = "GITHUB.COM/CLOUDINY";
    int sig_w = measure_text_f(sig, 1.4f, 2);
    draw_text_f(g_rgba, W, H, static_cast<int>(W) - 48 - sig_w, H - 46, 1.4f, sig, kMutedSig, 2, true);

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
        audio_pause(g_menu_open);
        if (g_menu_open) {
            g_ps5_request_native_pause.store(true, std::memory_order_release);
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
            case 0: {
                const int cur_slot = g_hud_enabled ? std::clamp(g_ps5_hud_pos.load(std::memory_order_relaxed), 0, 4) : 5;
                const int next_slot = (cur_slot + (dir > 0 ? 1 : 5)) % 6;
                if (next_slot == 5) {
                    g_hud_enabled = false;
                } else {
                    g_hud_enabled = true;
                    g_ps5_hud_pos.store(next_slot, std::memory_order_release);
                }
                dirty = true;
                break;
            }
            case 1:
                g_vol_idx = (g_vol_idx + (dir > 0 ? 1 : 4)) % 5;
                g_ps5_audio_volume_pct.store(kVolSteps[g_vol_idx], std::memory_order_release);
                dirty = true;
                break;
            case 2:
                g_res_idx = (g_res_idx + (dir > 0 ? 1 : (kResCount - 1))) % kResCount;
                g_ps5_render_scale.store(kResOpts[g_res_idx].scale, std::memory_order_release);
                dirty = true;
                break;
            case 3:
                g_fps_mode_idx = (g_fps_mode_idx + 1) % 2;
                g_ps5_fps_cap.store((g_fps_mode_idx == 0) ? 60 : 30, std::memory_order_release);
                g_ps5_framegen_mode.store(0, std::memory_order_release);
                dirty = true;
                break;
            case 4:
                g_lang_idx = (g_lang_idx + (dir > 0 ? 1 : (kLangCount - 1))) % kLangCount;
                dirty = true;
                break;
            case 5:
                g_ps5_swap_confirm.store(!g_ps5_swap_confirm.load(std::memory_order_relaxed),
                                         std::memory_order_release);
                dirty = true;
                break;
            case 6:
                if (pressed & (kBtnCross | kBtnCircle)) {
                    save_ps5_ini_locked();
                    g_menu_open = false;
                    audio_pause(false);
                    if (g_hud_enabled) render_hud_locked();
                    return true;
                }
                break;
            case 7:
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
        save_ps5_ini_locked();
        render_menu_locked();
    }
    return true;
}

void ps5_hud_note_fg_frame() {
    g_fg_extra_frames.fetch_add(1, std::memory_order_relaxed);
}

const uint8_t *settings_panel(uint32_t /*target_h*/, uint32_t &w, uint32_t &h, uint64_t &version) {
    std::lock_guard<std::mutex> lk(g_ui_mtx);
    load_ps5_ini_once_locked();

    /* Update live FPS every ~0.5 s using calibrated PS5 TSC (includes FrameGen presented frames) */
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
        (void)g_fg_extra_frames.exchange(0, std::memory_order_relaxed);
        double total_frames = static_cast<double>(g_fps_frames);
        g_fps_value = static_cast<float>(total_frames / secs);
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

extern "C" int bayo3_ps5_hud_position(void) {
    return nx::plat::g_ps5_hud_pos.load(std::memory_order_acquire);
}

namespace nx::plat {
namespace {

constexpr double kBootToastHoldSec = 3.5;
constexpr double kBootToastTotalSec = 4.5;
constexpr uint32_t kBootToastW = 368;
constexpr uint32_t kBootToastH = 34;

std::mutex g_toast_mtx;
bool g_toast_done = false;
uint64_t g_toast_start_tsc = 0;
uint64_t g_toast_version = 0;
uint32_t g_toast_last_step = 0;
std::vector<uint8_t> g_toast_rgba;

inline Rgba scale_rgba_alpha(Rgba c, float alpha_scale) {
    c.a = static_cast<uint8_t>(std::clamp(c.a * alpha_scale, 0.0f, 255.0f));
    return c;
}

void render_boot_toast_locked(float alpha_scale) {
    const uint32_t W = kBootToastW;
    const uint32_t H = kBootToastH;
    g_toast_rgba.assign(static_cast<size_t>(W) * H * 4u, 0);

    const float cx = W * 0.5f;
    const float cy = H * 0.5f;
    const float hw = (W - 4.0f) * 0.5f;
    const float hh = (H - 4.0f) * 0.5f;
    const float ch = 8.0f;

    for (uint32_t y = 0; y < H; ++y) {
        const float ty = static_cast<float>(y) / static_cast<float>(H);
        for (uint32_t x = 0; x < W; ++x) {
            const float px = x + 0.5f;
            const float py = y + 0.5f;
            const float d = sd_chamfer_box(px, py, cx, cy, hw, hh, ch);
            if (d > 2.2f) continue;
            if (d > 0.0f) {
                float aura = std::exp(-d * 1.15f) * 0.30f * alpha_scale;
                add_glow_px(g_toast_rgba, W, H, static_cast<int>(x), static_cast<int>(y), kVioletCore, aura);
            }
            float cov = clamp01(0.5f - d);
            if (cov > 0.0f) {
                Rgba bg = lerp_rgba(kObsidianTop, kObsidianBot, ty);
                bg.a = static_cast<uint8_t>(218.0f * cov * alpha_scale);
                blend_px(g_toast_rgba, W, H, static_cast<int>(x), static_cast<int>(y), bg);
            }
            float bd = std::fabs(d + 0.7f) - 0.7f;
            float bcov = clamp01(0.55f - bd);
            if (bcov > 0.0f) {
                float tx = static_cast<float>(x) / static_cast<float>(W);
                Rgba edge = lerp_rgba(kVioletBright, kGoldAntique, clamp01(tx * 1.2f));
                edge.a = static_cast<uint8_t>(215.0f * bcov * alpha_scale);
                blend_px(g_toast_rgba, W, H, static_cast<int>(x), static_cast<int>(y), edge);
            }
        }
    }

    draw_diamond(g_toast_rgba, W, H, 16.0f, cy, 4.2f,
                 scale_rgba_alpha(kGoldBright, alpha_scale),
                 scale_rgba_alpha(kMagentaGlow, alpha_scale));
    const char *label = "PS5 PORT // GITHUB.COM/CLOUDINY";
    draw_text_f(g_toast_rgba, W, H, 29, 12, 1.5f, label,
                scale_rgba_alpha(kStarlight, alpha_scale), 2, true);
    ++g_toast_version;
}

}  // namespace
}  // namespace nx::plat

extern "C" const uint8_t *bayo3_ps5_boot_toast(uint32_t *out_w, uint32_t *out_h, uint64_t *out_version) {
    std::lock_guard<std::mutex> lk(nx::plat::g_toast_mtx);
    if (out_w) *out_w = 0;
    if (out_h) *out_h = 0;
    if (out_version) *out_version = 0;
    if (nx::plat::g_toast_done) {
        return nullptr;
    }
    if (nx::plat::settings_panel_open()) {
        return nullptr;
    }

    uint64_t freq = nx::plat::g_tsc_freq_cached;
    if (freq == 0) {
        freq = sceKernelGetTscFrequency();
        if (freq == 0) freq = 1000000000ULL;
    }
    const uint64_t now = sceKernelReadTsc();
    if (nx::plat::g_toast_start_tsc == 0) {
        nx::plat::g_toast_start_tsc = now;
    }
    const double elapsed = (now >= nx::plat::g_toast_start_tsc)
                               ? (static_cast<double>(now - nx::plat::g_toast_start_tsc) / static_cast<double>(freq))
                               : 0.0;
    if (elapsed >= nx::plat::kBootToastTotalSec) {
        nx::plat::g_toast_done = true;
        std::vector<uint8_t>().swap(nx::plat::g_toast_rgba);
        return nullptr;
    }

    float alpha = 1.0f;
    uint32_t step = 1u;
    if (elapsed > nx::plat::kBootToastHoldSec) {
        const float t = static_cast<float>((elapsed - nx::plat::kBootToastHoldSec) /
                                           (nx::plat::kBootToastTotalSec - nx::plat::kBootToastHoldSec));
        alpha = nx::plat::clamp01(1.0f - t);
        step = static_cast<uint32_t>(std::clamp(t * 30.0f, 1.0f, 30.0f)) + 1u;
    }
    if (nx::plat::g_toast_rgba.empty() || step != nx::plat::g_toast_last_step) {
        nx::plat::g_toast_last_step = step;
        nx::plat::render_boot_toast_locked(alpha);
    }

    if (out_w) *out_w = nx::plat::kBootToastW;
    if (out_h) *out_h = nx::plat::kBootToastH;
    if (out_version) *out_version = nx::plat::g_toast_version;
    return nx::plat::g_toast_rgba.data();
}
