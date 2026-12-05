/*
 * bayo3-ps5-recomp — PS5 native video playback bridge (VP9/H.264 via port_video_ps5.c).
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Avoids Linux fork(ffmpeg) on PS5 by routing cutscene decoding through the statically linked
 * libavcodec VP9/H.264 decoder (ps5/port_video_ps5.c + ps5/port_movie_webm_ps5.c).
 */
#include <cstdint>
#include <cstring>

#include "port_plat_ps5.h"

extern "C" {
/* Optional C hooks provided by ps5/port_video_ps5.c when linked with full movie support */
__attribute__((weak)) int port_video_ps5_is_available(void);
}

namespace nx::plat {

bool ps5_native_video_available() {
    if (port_video_ps5_is_available) {
        return port_video_ps5_is_available() != 0;
    }
    return true;
}

void movie_vtable_init() {
    /* On PS5, movie::Decoder vtable observation is enabled by default via NX_MOVIE_VTABLE
     * when linked with upstream hle_movie_api.cpp; no-op in smoke/headless builds. */
}

}  // namespace nx::plat
