/*
 * bayo3-ps5-recomp — PS5 native WebM/VP9/VP8 cutscene decoder for movie.cpp.
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Implements the nx::movie_android::probe / open / Stream NV12 contract natively on PS5
 * using a buffered C++20 WebM/EBML demuxer + ps5-kit's statically linked libavcodec.a
 * (ff_vp9_decoder / ff_vp8_decoder) + libavutil.a — zero fork(ffmpeg), zero external deps.
 */
#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "movie_android.h"
#include "port_plat_ps5.h"

extern "C" {
/* Optional C hooks when linked with ps5/port_video_ps5.c */
__attribute__((weak)) int port_video_ps5_is_available(void);

/* Minimal FFmpeg C ABI matching third_party/ps5-sdk/kit/lib/libavcodec.a + libavutil.a */
struct AVCodec;
struct AVCodecContext;
struct AVDictionary;
struct AVFrame;

struct Ps5AVPacketHead {
    void *buf;
    int64_t pts;
    int64_t dts;
    uint8_t *data;
    int size;
};
static_assert(offsetof(Ps5AVPacketHead, buf) == 0x00, "AVPacket.buf @ 0x00");
static_assert(offsetof(Ps5AVPacketHead, pts) == 0x08, "AVPacket.pts @ 0x08");
static_assert(offsetof(Ps5AVPacketHead, dts) == 0x10, "AVPacket.dts @ 0x10");
static_assert(offsetof(Ps5AVPacketHead, data) == 0x18, "AVPacket.data @ 0x18");
static_assert(offsetof(Ps5AVPacketHead, size) == 0x20, "AVPacket.size @ 0x20");

struct Ps5AVFrameHead {
    uint8_t *data[8];        /* 0x00 */
    int linesize[8];         /* 0x40 */
    uint8_t **extended_data; /* 0x60 */
    int width;               /* 0x68 */
    int height;              /* 0x6C */
    int nb_samples;          /* 0x70 */
    int format;              /* 0x74 */
    int pict_type;           /* 0x78 */
    int sar_num;             /* 0x7C */
    int sar_den;             /* 0x80 */
    int _pad0;               /* 0x84 */
    int64_t pts;             /* 0x88 */
    int64_t pkt_dts;         /* 0x90 */
};
static_assert(offsetof(Ps5AVFrameHead, data) == 0x00, "AVFrame.data @ 0x00");
static_assert(offsetof(Ps5AVFrameHead, linesize) == 0x40, "AVFrame.linesize @ 0x40");
static_assert(offsetof(Ps5AVFrameHead, width) == 0x68, "AVFrame.width @ 0x68");
static_assert(offsetof(Ps5AVFrameHead, height) == 0x6C, "AVFrame.height @ 0x6C");
static_assert(offsetof(Ps5AVFrameHead, format) == 0x74, "AVFrame.format @ 0x74");
static_assert(offsetof(Ps5AVFrameHead, pts) == 0x88, "AVFrame.pts @ 0x88");
static_assert(offsetof(Ps5AVFrameHead, pkt_dts) == 0x90, "AVFrame.pkt_dts @ 0x90");

extern const AVCodec ff_vp9_decoder;
extern const AVCodec ff_vp8_decoder;
AVCodecContext *avcodec_alloc_context3(const AVCodec *codec);
int avcodec_open2(AVCodecContext *avctx, const AVCodec *codec, AVDictionary **options);
void avcodec_free_context(AVCodecContext **avctx);
int avcodec_send_packet(AVCodecContext *avctx, const void *avpkt);
int avcodec_receive_frame(AVCodecContext *avctx, AVFrame *frame);
void avcodec_flush_buffers(AVCodecContext *avctx);

void *av_packet_alloc(void);
void av_packet_free(void **pkt);
int av_new_packet(void *pkt, int size);
void av_packet_unref(void *pkt);

AVFrame *av_frame_alloc(void);
void av_frame_free(AVFrame **frame);
void av_frame_unref(AVFrame *frame);
int av_opt_set(void *obj, const char *name, const char *val, int search_flags);
int av_opt_set_int(void *obj, const char *name, int64_t val, int search_flags);
void av_log_set_level(int level);

/* Hidden stub aliased via --defsym=isatty=bayo3_ps5_isatty_stub so .dynsym stays empty */
__attribute__((used, visibility("hidden"))) int bayo3_ps5_isatty_stub(int /*fd*/) {
    return 0;
}
}  // extern "C"

namespace nx::plat {

bool ps5_native_video_available() {
    if (port_video_ps5_is_available) {
        return port_video_ps5_is_available() != 0;
    }
    return true;
}

/* movie_vtable_init() is provided by upstream runtime/src/hle_movie_api.cpp (NX_MOVIE_VTABLE=1). */

}  // namespace nx::plat

namespace nx::movie_android {

namespace {

constexpr int kAvErrorEagainLinux = -11;
constexpr int kAvErrorEagainPs5 = -35;
constexpr int kAvErrorEof = -541478725; /* -MKTAG('E','O','F',' ') */

bool is_eagain(int rc) {
    return rc == kAvErrorEagainLinux || rc == kAvErrorEagainPs5;
}

/* ---- Buffered WebM / Matroska EBML Demuxer ---- */

class WebmDemuxer {
  public:
    uint64_t timecode_scale_ns = 1000000ULL; /* default: 1 ms */
    uint64_t video_track_num = 0;
    uint32_t width = 0;
    uint32_t height = 0;
    double fps = 30.0;
    bool is_vp8 = false;
    bool is_vp9 = false;
    uint64_t first_cluster_off = 0;

    WebmDemuxer() = default;
    ~WebmDemuxer() { close(); }

    WebmDemuxer(const WebmDemuxer &) = delete;
    WebmDemuxer &operator=(const WebmDemuxer &) = delete;

    WebmDemuxer(WebmDemuxer &&o) noexcept
        : timecode_scale_ns(o.timecode_scale_ns),
          video_track_num(o.video_track_num),
          width(o.width),
          height(o.height),
          fps(o.fps),
          is_vp8(o.is_vp8),
          is_vp9(o.is_vp9),
          first_cluster_off(o.first_cluster_off),
          fp_(o.fp_),
          file_size_(o.file_size_),
          pos_(o.pos_),
          buf_off_(o.buf_off_),
          buf_len_(o.buf_len_),
          buf_(std::move(o.buf_)),
          cluster_tc_(o.cluster_tc_),
          cluster_end_(o.cluster_end_),
          pending_frames_(std::move(o.pending_frames_)) {
        o.fp_ = nullptr;
        o.file_size_ = 0;
        o.pos_ = 0;
        o.buf_off_ = 0;
        o.buf_len_ = 0;
    }

    WebmDemuxer &operator=(WebmDemuxer &&o) noexcept {
        if (this == &o) return *this;
        close();
        timecode_scale_ns = o.timecode_scale_ns;
        video_track_num = o.video_track_num;
        width = o.width;
        height = o.height;
        fps = o.fps;
        is_vp8 = o.is_vp8;
        is_vp9 = o.is_vp9;
        first_cluster_off = o.first_cluster_off;
        fp_ = o.fp_;
        file_size_ = o.file_size_;
        pos_ = o.pos_;
        buf_off_ = o.buf_off_;
        buf_len_ = o.buf_len_;
        buf_ = std::move(o.buf_);
        cluster_tc_ = o.cluster_tc_;
        cluster_end_ = o.cluster_end_;
        pending_frames_ = std::move(o.pending_frames_);
        o.fp_ = nullptr;
        o.file_size_ = 0;
        o.pos_ = 0;
        o.buf_off_ = 0;
        o.buf_len_ = 0;
        return *this;
    }

    void close() {
        if (fp_) {
            std::fclose(fp_);
            fp_ = nullptr;
        }
    }

    bool open(const std::string &path) {
        close();
        fp_ = std::fopen(path.c_str(), "rb");
        if (!fp_) return false;
        fseeko(fp_, 0, SEEK_END);
        file_size_ = static_cast<uint64_t>(ftello(fp_));
        fseeko(fp_, 0, SEEK_SET);
        pos_ = 0;
        buf_off_ = 0;
        buf_len_ = 0;
        buf_.resize(256u << 10);
        return parse_headers();
    }

    bool rewind() {
        if (!fp_ || first_cluster_off == 0) return false;
        pos_ = first_cluster_off;
        cluster_tc_ = 0;
        cluster_end_ = 0;
        pending_frames_.clear();
        return true;
    }

    /* Reads the next compressed video packet + presentation timestamp in microseconds. */
    bool next_packet(std::vector<uint8_t> &out, int64_t &pts_us) {
        if (!pending_frames_.empty()) {
            out = std::move(pending_frames_.front().data);
            pts_us = pending_frames_.front().pts_us;
            pending_frames_.erase(pending_frames_.begin());
            return true;
        }
        while (pos_ < file_size_) {
            uint64_t elem_start = pos_;
            uint32_t id = 0;
            uint64_t sz = 0;
            bool unknown = false;
            if (!read_id(id) || !read_vint(sz, unknown)) return false;
            uint64_t data_start = pos_;
            uint64_t elem_end = unknown ? file_size_ : std::min(file_size_, data_start + sz);

            if (id == 0x1F43B675u) { /* Cluster */
                cluster_tc_ = 0;
                cluster_end_ = elem_end;
                continue;
            }
            if (id == 0xE7u) { /* Cluster Timecode */
                uint64_t tc = 0;
                if (read_uint(sz, tc)) cluster_tc_ = tc;
                pos_ = elem_end;
                continue;
            }
            if (id == 0xA0u) { /* BlockGroup — descend into it */
                continue;
            }
            if (id == 0xA3u || id == 0xA1u) { /* SimpleBlock / Block */
                if (parse_block(data_start, sz, out, pts_us)) {
                    pos_ = elem_end;
                    return true;
                }
                pos_ = elem_end;
                continue;
            }
            if (id == 0x18538067u) { /* Segment */
                continue;
            }
            /* Skip any other element */
            if (unknown || elem_end <= elem_start) return false;
            pos_ = elem_end;
        }
        return false;
    }

  private:
    struct Pending {
        std::vector<uint8_t> data;
        int64_t pts_us = 0;
    };

    FILE *fp_ = nullptr;
    uint64_t file_size_ = 0;
    uint64_t pos_ = 0;
    uint64_t buf_off_ = 0;
    size_t buf_len_ = 0;
    std::vector<uint8_t> buf_;

    uint64_t cluster_tc_ = 0;
    uint64_t cluster_end_ = 0;
    std::vector<Pending> pending_frames_;

    bool read_at(uint64_t off, void *dst, size_t n) {
        if (off + n > file_size_) return false;
        auto *out = static_cast<uint8_t *>(dst);
        size_t done = 0;
        while (done < n) {
            uint64_t cur = off + done;
            if (cur < buf_off_ || cur >= buf_off_ + buf_len_) {
                if (fseeko(fp_, static_cast<off_t>(cur), SEEK_SET) != 0) return false;
                size_t got = std::fread(buf_.data(), 1, buf_.size(), fp_);
                if (got == 0) return false;
                buf_off_ = cur;
                buf_len_ = got;
            }
            size_t in_buf = static_cast<size_t>(cur - buf_off_);
            size_t take = std::min(n - done, buf_len_ - in_buf);
            std::memcpy(out + done, buf_.data() + in_buf, take);
            done += take;
        }
        return true;
    }

    bool read_bytes(void *dst, size_t n) {
        if (!read_at(pos_, dst, n)) return false;
        pos_ += n;
        return true;
    }

    bool read_u8(uint8_t &out) { return read_bytes(&out, 1); }

    bool read_id(uint32_t &out) {
        uint8_t b0 = 0;
        if (!read_u8(b0) || b0 == 0) return false;
        int len = 1;
        uint8_t mask = 0x80u;
        while ((b0 & mask) == 0 && len < 4) {
            mask >>= 1;
            ++len;
        }
        if ((b0 & mask) == 0) return false;
        uint32_t v = b0;
        for (int i = 1; i < len; ++i) {
            uint8_t b = 0;
            if (!read_u8(b)) return false;
            v = (v << 8) | b;
        }
        out = v;
        return true;
    }

    bool read_vint(uint64_t &out, bool &unknown) {
        uint8_t b0 = 0;
        if (!read_u8(b0) || b0 == 0) return false;
        int len = 1;
        uint8_t mask = 0x80u;
        while ((b0 & mask) == 0 && len < 8) {
            mask >>= 1;
            ++len;
        }
        if ((b0 & mask) == 0) return false;
        uint64_t v = b0 & ~mask;
        uint64_t all_ones = mask - 1u;
        for (int i = 1; i < len; ++i) {
            uint8_t b = 0;
            if (!read_u8(b)) return false;
            v = (v << 8) | b;
            all_ones = (all_ones << 8) | 0xFFu;
        }
        unknown = (v == all_ones);
        out = v;
        return true;
    }

    bool read_uint(uint64_t sz, uint64_t &out) {
        if (sz > 8) return false;
        uint64_t v = 0;
        for (uint64_t i = 0; i < sz; ++i) {
            uint8_t b = 0;
            if (!read_u8(b)) return false;
            v = (v << 8) | b;
        }
        out = v;
        return true;
    }

    bool parse_headers() {
        uint64_t seg_end = file_size_;
        while (pos_ < seg_end) {
            uint64_t elem_start = pos_;
            uint32_t id = 0;
            uint64_t sz = 0;
            bool unknown = false;
            if (!read_id(id) || !read_vint(sz, unknown)) break;
            uint64_t data_start = pos_;
            uint64_t elem_end = unknown ? file_size_ : std::min(file_size_, data_start + sz);

            if (id == 0x1A45DFA3u) { /* EBML Header */
                pos_ = elem_end;
                continue;
            }
            if (id == 0x18538067u) { /* Segment */
                seg_end = elem_end;
                continue;
            }
            if (id == 0x1549A966u) { /* Info */
                parse_info(elem_end);
                pos_ = elem_end;
                continue;
            }
            if (id == 0x1654AE6Bu) { /* Tracks */
                parse_tracks(elem_end);
                pos_ = elem_end;
                continue;
            }
            if (id == 0x1F43B675u) { /* First Cluster reached! */
                first_cluster_off = elem_start;
                pos_ = elem_start;
                break;
            }
            if (unknown || elem_end <= elem_start) break;
            pos_ = elem_end;
        }
        return video_track_num != 0 && width > 0 && height > 0 && (is_vp9 || is_vp8);
    }

    void parse_info(uint64_t end) {
        while (pos_ < end) {
            uint32_t id = 0;
            uint64_t sz = 0;
            bool unknown = false;
            if (!read_id(id) || !read_vint(sz, unknown)) break;
            uint64_t next = unknown ? end : std::min(end, pos_ + sz);
            if (id == 0x2AD7B1u) { /* TimecodeScale */
                uint64_t v = 0;
                if (read_uint(sz, v) && v > 0) timecode_scale_ns = v;
            }
            pos_ = next;
        }
    }

    void parse_tracks(uint64_t end) {
        while (pos_ < end) {
            uint32_t id = 0;
            uint64_t sz = 0;
            bool unknown = false;
            if (!read_id(id) || !read_vint(sz, unknown)) break;
            uint64_t next = unknown ? end : std::min(end, pos_ + sz);
            if (id == 0xAEu) { /* TrackEntry */
                parse_track_entry(next);
            }
            pos_ = next;
        }
    }

    void parse_track_entry(uint64_t end) {
        uint64_t tnum = 0, ttype = 0, def_dur = 0;
        uint32_t pw = 0, ph = 0;
        std::string codec_id;
        while (pos_ < end) {
            uint32_t id = 0;
            uint64_t sz = 0;
            bool unknown = false;
            if (!read_id(id) || !read_vint(sz, unknown)) break;
            uint64_t next = unknown ? end : std::min(end, pos_ + sz);
            if (id == 0xD7u) {
                (void)read_uint(sz, tnum);
            } else if (id == 0x83u) {
                (void)read_uint(sz, ttype);
            } else if (id == 0x23E383u) {
                (void)read_uint(sz, def_dur);
            } else if (id == 0x86u && sz <= 64) {
                codec_id.resize(static_cast<size_t>(sz));
                (void)read_bytes(codec_id.data(), static_cast<size_t>(sz));
            } else if (id == 0xE0u) { /* Video */
                while (pos_ < next) {
                    uint32_t vid = 0;
                    uint64_t vsz = 0;
                    bool vunk = false;
                    if (!read_id(vid) || !read_vint(vsz, vunk)) break;
                    uint64_t vnext = vunk ? next : std::min(next, pos_ + vsz);
                    uint64_t val = 0;
                    if (vid == 0xB0u && read_uint(vsz, val)) pw = static_cast<uint32_t>(val);
                    else if (vid == 0xBAu && read_uint(vsz, val)) ph = static_cast<uint32_t>(val);
                    pos_ = vnext;
                }
            }
            pos_ = next;
        }
        if (ttype == 1 && video_track_num == 0 && tnum != 0) {
            video_track_num = tnum;
            width = pw;
            height = ph;
            if (def_dur > 0) {
                double f = 1e9 / static_cast<double>(def_dur);
                if (f >= 1.0 && f <= 240.0) fps = f;
            }
            is_vp9 = (codec_id == "V_VP9");
            is_vp8 = (codec_id == "V_VP8");
        }
    }

    bool parse_block(uint64_t start, uint64_t sz, std::vector<uint8_t> &out, int64_t &pts_us) {
        if (sz < 4) return false;
        pos_ = start;
        uint64_t track = 0;
        bool unk = false;
        if (!read_vint(track, unk) || track != video_track_num) return false;
        uint8_t hdr[3] = {0, 0, 0};
        if (!read_bytes(hdr, 3)) return false;
        int16_t rel_tc = static_cast<int16_t>((uint16_t(hdr[0]) << 8) | hdr[1]);
        uint8_t flags = hdr[2];
        uint8_t lacing = (flags >> 1) & 0x03u;

        int64_t tc_ticks = static_cast<int64_t>(cluster_tc_) + static_cast<int64_t>(rel_tc);
        if (tc_ticks < 0) tc_ticks = 0;
        pts_us = static_cast<int64_t>((__int128(tc_ticks) * __int128(timecode_scale_ns)) / 1000);

        uint64_t payload_off = pos_;
        if (payload_off >= start + sz) return false;
        size_t payload_sz = static_cast<size_t>((start + sz) - payload_off);

        if (lacing == 0) {
            out.resize(payload_sz);
            return read_bytes(out.data(), payload_sz);
        }
        /* Fixed-size lacing (rare in VP9 WebM) */
        if (lacing == 2 && payload_sz >= 1) {
            uint8_t cnt_m1 = 0;
            if (!read_u8(cnt_m1)) return false;
            size_t cnt = size_t(cnt_m1) + 1;
            size_t rem = payload_sz - 1;
            if (rem % cnt != 0) return false;
            size_t each = rem / cnt;
            out.resize(each);
            if (!read_bytes(out.data(), each)) return false;
            for (size_t i = 1; i < cnt; ++i) {
                Pending p;
                p.pts_us = pts_us;
                p.data.resize(each);
                if (!read_bytes(p.data.data(), each)) break;
                pending_frames_.push_back(std::move(p));
            }
            return true;
        }
        return false;
    }
};

/* ---- Fast YUV420P -> tightly-packed NV12 converter (with optional resize) ---- */

void yuv420p_to_nv12(const Ps5AVFrameHead *f, uint32_t out_w, uint32_t out_h, std::vector<uint8_t> &nv12) {
    const uint32_t sw = static_cast<uint32_t>(f->width);
    const uint32_t sh = static_cast<uint32_t>(f->height);
    const uint32_t dw = out_w ? out_w : sw;
    const uint32_t dh = out_h ? out_h : sh;
    nv12.resize(static_cast<size_t>(dw) * dh + (static_cast<size_t>(dw) * dh) / 2u);

    const uint8_t *y_src = f->data[0];
    const uint8_t *u_src = f->data[1];
    const uint8_t *v_src = f->data[2];
    const int y_ls = f->linesize[0];
    const int u_ls = f->linesize[1];
    const int v_ls = f->linesize[2];

    uint8_t *y_dst = nv12.data();
    uint8_t *uv_dst = nv12.data() + static_cast<size_t>(dw) * dh;

    if (dw == sw && dh == sh) {
        for (uint32_t y = 0; y < dh; ++y) {
            std::memcpy(y_dst + static_cast<size_t>(y) * dw, y_src + static_cast<size_t>(y) * y_ls, dw);
        }
        const uint32_t ch = dh / 2u;
        const uint32_t cw = dw / 2u;
        for (uint32_t y = 0; y < ch; ++y) {
            const uint8_t *ur = u_src + static_cast<size_t>(y) * u_ls;
            const uint8_t *vr = v_src + static_cast<size_t>(y) * v_ls;
            uint8_t *dst = uv_dst + static_cast<size_t>(y) * dw;
            uint32_t x = 0;
            for (; x + 8u <= cw; x += 8u) {
                const uint64_t lo =
                    static_cast<uint64_t>(ur[x + 0u]) | (static_cast<uint64_t>(vr[x + 0u]) << 8) |
                    (static_cast<uint64_t>(ur[x + 1u]) << 16) | (static_cast<uint64_t>(vr[x + 1u]) << 24) |
                    (static_cast<uint64_t>(ur[x + 2u]) << 32) | (static_cast<uint64_t>(vr[x + 2u]) << 40) |
                    (static_cast<uint64_t>(ur[x + 3u]) << 48) | (static_cast<uint64_t>(vr[x + 3u]) << 56);
                const uint64_t hi =
                    static_cast<uint64_t>(ur[x + 4u]) | (static_cast<uint64_t>(vr[x + 4u]) << 8) |
                    (static_cast<uint64_t>(ur[x + 5u]) << 16) | (static_cast<uint64_t>(vr[x + 5u]) << 24) |
                    (static_cast<uint64_t>(ur[x + 6u]) << 32) | (static_cast<uint64_t>(vr[x + 6u]) << 40) |
                    (static_cast<uint64_t>(ur[x + 7u]) << 48) | (static_cast<uint64_t>(vr[x + 7u]) << 56);
                std::memcpy(dst + x * 2u, &lo, 8);
                std::memcpy(dst + x * 2u + 8u, &hi, 8);
            }
            for (; x < cw; ++x) {
                dst[x * 2u + 0u] = ur[x];
                dst[x * 2u + 1u] = vr[x];
            }
        }
        return;
    }

    /* Fast nearest-neighbor scale when game requests a different plane extent */
    for (uint32_t y = 0; y < dh; ++y) {
        uint32_t sy = (y * sh) / dh;
        const uint8_t *sr = y_src + static_cast<size_t>(sy) * y_ls;
        uint8_t *dr = y_dst + static_cast<size_t>(y) * dw;
        for (uint32_t x = 0; x < dw; ++x) {
            dr[x] = sr[(x * sw) / dw];
        }
    }
    const uint32_t dch = dh / 2u;
    const uint32_t dcw = dw / 2u;
    const uint32_t sch = sh / 2u;
    const uint32_t scw = sw / 2u;
    for (uint32_t y = 0; y < dch; ++y) {
        uint32_t sy = (y * sch) / dch;
        const uint8_t *ur = u_src + static_cast<size_t>(sy) * u_ls;
        const uint8_t *vr = v_src + static_cast<size_t>(sy) * v_ls;
        uint8_t *dst = uv_dst + static_cast<size_t>(y) * dw;
        for (uint32_t x = 0; x < dcw; ++x) {
            uint32_t sx = (x * scw) / dcw;
            dst[x * 2u + 0u] = ur[sx];
            dst[x * 2u + 1u] = vr[sx];
        }
    }
}

class Ps5WebmStream final : public Stream {
  public:
    Ps5WebmStream(WebmDemuxer demux, AVCodecContext *avctx, uint32_t want_w, uint32_t want_h)
        : demux_(std::move(demux)),
          avctx_(avctx),
          out_w_(want_w ? want_w : demux_.width),
          out_h_(want_h ? want_h : demux_.height) {
        pkt_ = av_packet_alloc();
        frame_ = av_frame_alloc();
    }

    ~Ps5WebmStream() override {
        if (frame_) av_frame_free(&frame_);
        if (pkt_) av_packet_free(&pkt_);
        if (avctx_) avcodec_free_context(&avctx_);
    }

    bool next(std::vector<uint8_t> &nv12, int64_t &pts_us) override {
        constexpr int64_t kAvNoptsValue = INT64_MIN;
        if (stopped_.load(std::memory_order_acquire) || !avctx_ || !pkt_ || !frame_) {
            return false;
        }
        while (!stopped_.load(std::memory_order_acquire)) {
            int rc = avcodec_receive_frame(avctx_, frame_);
            if (rc == 0) {
                auto *fh = reinterpret_cast<const Ps5AVFrameHead *>(frame_);
                if (fh->width > 0 && fh->height > 0 && fh->data[0] && fh->data[1] && fh->data[2]) {
                    yuv420p_to_nv12(fh, out_w_, out_h_, nv12);
                    if (fh->pts != kAvNoptsValue) {
                        pts_us = fh->pts;
                    } else if (fh->pkt_dts != kAvNoptsValue) {
                        pts_us = fh->pkt_dts;
                    } else {
                        pts_us = last_pts_us_;
                    }
                    last_pts_us_ = pts_us;
                    av_frame_unref(frame_);
                    return true;
                }
                av_frame_unref(frame_);
                continue;
            }
            if (rc == kAvErrorEof) {
                return false;
            }
            if (!is_eagain(rc)) {
                return false;
            }

            if (flushed_) {
                return false;
            }

            std::vector<uint8_t> raw;
            int64_t pkt_pts = 0;
            if (!demux_.next_packet(raw, pkt_pts)) {
                flushed_ = true;
                (void)avcodec_send_packet(avctx_, nullptr);
                continue;
            }
            if (raw.empty()) continue;

            av_packet_unref(pkt_);
            if (av_new_packet(pkt_, static_cast<int>(raw.size())) != 0) {
                return false;
            }
            auto *ph = reinterpret_cast<Ps5AVPacketHead *>(pkt_);
            std::memcpy(ph->data, raw.data(), raw.size());
            ph->pts = pkt_pts;
            ph->dts = pkt_pts;

            (void)avcodec_send_packet(avctx_, pkt_);
            av_packet_unref(pkt_);
        }
        return false;
    }

    bool rewind() override {
        if (!demux_.rewind()) return false;
        if (avctx_) avcodec_flush_buffers(avctx_);
        flushed_ = false;
        last_pts_us_ = 0;
        return true;
    }

    void stop() override {
        stopped_.store(true, std::memory_order_release);
    }

    uint32_t width() const override { return out_w_; }
    uint32_t height() const override { return out_h_; }

  private:
    WebmDemuxer demux_;
    AVCodecContext *avctx_ = nullptr;
    void *pkt_ = nullptr;
    AVFrame *frame_ = nullptr;
    uint32_t out_w_ = 0;
    uint32_t out_h_ = 0;
    bool flushed_ = false;
    std::atomic<bool> stopped_{false};
    int64_t last_pts_us_ = 0;
};

}  // namespace

bool probe(const std::string &host_path, uint32_t &w, uint32_t &h, double &fps) {
    WebmDemuxer d;
    if (!d.open(host_path)) return false;
    w = d.width;
    h = d.height;
    fps = d.fps;
    return true;
}

std::unique_ptr<Stream> open(const std::string &host_path, uint32_t want_w, uint32_t want_h) {
    av_log_set_level(0);
    WebmDemuxer d;
    if (!d.open(host_path)) return nullptr;

    const AVCodec *codec = d.is_vp9 ? &ff_vp9_decoder : &ff_vp8_decoder;
    AVCodecContext *avctx = avcodec_alloc_context3(codec);
    if (!avctx) return nullptr;
    /* Single-threaded decode on movie.cpp's dedicated reader thread avoids libavcodec pthread_frame crashes on PS5 */
    (void)av_opt_set_int(avctx, "threads", 1, 0);
    (void)av_opt_set(avctx, "thread_type", "slice", 0);
    if (avcodec_open2(avctx, codec, nullptr) < 0) {
        avcodec_free_context(&avctx);
        return nullptr;
    }
    return std::make_unique<Ps5WebmStream>(std::move(d), avctx, want_w, want_h);
}

}  // namespace nx::movie_android
