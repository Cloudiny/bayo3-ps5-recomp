/*
 * bayo3-ps5-recomp — PlayStation 5 (Prospero) implementation of nx::plat::*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Implements the upstream bayo3-recomp host platform interface (third_party/upstream/runtime/src/platform.h)
 * directly on PlayStation 5 native services (libkernel, libScePad, libSceAudioOut, VK_KHR_display)
 * following every Golden Rule invariant:
 *   - Lazy 64 KiB DMEM demand-commit + private-VA race-free zeroing (port_mem_ps5.c)
 *   - FW 13.59 <= 16 GiB VA reservation chunking inside W3 [144, 256) GiB (bayo3_ps5_va.h)
 *   - sceKernelReadTsc() calibrated monotonic clock (~11.8 ns)
 *   - port_ps5_mem_back_range() before every pread() into guest VA
 *   - Multi-drive storage discovery via port_ps5_data_root() + per-user saves
 *   - Clean shell exit via sceSystemServiceLoadExec("exit", nullptr)
 *   - Synchronous stderr suppression unless verbose.flag / BAYO3_VERBOSE=1
 *   - 48 kHz stereo s16 AudioOut drain thread (prio 600) with 5333 us error pacing
 */
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <sys/stat.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <mutex>
#include <string>
#include <unordered_map>
#include <unordered_set>

#include <ps5platform/kernel.h>
#include <ps5platform/klog.h>

#include "bayo3_ps5_va.h"
#include "port_plat_ps5.h"
#include "platform.h"

extern "C" {
/* Minimal POSIX shims absent from PS5 libSceLibcInternal.so */
time_t timegm(struct tm *tm) {
    if (!tm) return static_cast<time_t>(-1);
    int64_t y = static_cast<int64_t>(tm->tm_year) + 1900;
    int64_t m = static_cast<int64_t>(tm->tm_mon) + 1;
    int64_t d = static_cast<int64_t>(tm->tm_mday);
    y -= (m <= 2) ? 1 : 0;
    int64_t era = (y >= 0 ? y : y - 399) / 400;
    int64_t yoe = y - era * 400;
    int64_t doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
    int64_t doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    int64_t days = era * 146097 + doe - 719468;
    return static_cast<time_t>(days * 86400 + tm->tm_hour * 3600 + tm->tm_min * 60 + tm->tm_sec);
}

FILE *tmpfile(void) {
    static std::atomic<uint64_t> seq{0};
    char dir[256];
    char path[320];
    std::snprintf(dir, sizeof(dir), "%s/tmp", port_ps5_data_root());
    (void)mkdir(dir, 0755);
    std::snprintf(path, sizeof(path), "%s/bayo3_%llu.tmp", dir,
                  static_cast<unsigned long long>(seq.fetch_add(1, std::memory_order_relaxed)));
    FILE *f = std::fopen(path, "w+b");
    if (f) (void)unlink(path);
    return f;
}

/* Standalone PS5 platform helpers (replaces SwitchRecomp-specific port_platform_ps5.c) */
static char g_ps5_data_root[256] = {0};

const char *port_ps5_data_root(void) {
    if (g_ps5_data_root[0]) return g_ps5_data_root;
    FILE *mf = std::fopen(PORT_PS5_DATA_MARKER, "rb");
    if (mf) {
        if (std::fgets(g_ps5_data_root, sizeof(g_ps5_data_root), mf)) {
            size_t n = std::strlen(g_ps5_data_root);
            while (n > 0 && (g_ps5_data_root[n - 1] == '\n' || g_ps5_data_root[n - 1] == '\r'))
                g_ps5_data_root[--n] = '\0';
        }
        std::fclose(mf);
        if (g_ps5_data_root[0]) return g_ps5_data_root;
    }
    if (const char *env = std::getenv("BAYO3_PS5_DATA_ROOT")) {
        if (*env) {
            std::snprintf(g_ps5_data_root, sizeof(g_ps5_data_root), "%s", env);
            return g_ps5_data_root;
        }
    }
    static const char *const kDrives[] = {"/mnt/ext1", "/mnt/ext0", "/mnt/usb0", "/data"};
    for (const char *drv : kDrives) {
        char cand[256];
        std::snprintf(cand, sizeof(cand), "%s/%s", drv, PORT_DATA_SLUG);
        struct stat st{};
        if (stat(cand, &st) == 0 && S_ISDIR(st.st_mode)) {
            std::snprintf(g_ps5_data_root, sizeof(g_ps5_data_root), "%s", cand);
            return g_ps5_data_root;
        }
    }
    std::snprintf(g_ps5_data_root, sizeof(g_ps5_data_root), "%s", PORT_PS5_DATA_ROOT);
    return g_ps5_data_root;
}

void port_ps5_init_platform(void) {
    (void)port_ps5_data_root();
}

void port_ps5_klog(const char *msg) {
    if (msg && *msg) {
        sceKernelDebugOutText(0, msg);
    }
}

size_t port_ps5_stack_cap_for_name(const char * /*name*/, size_t requested) {
    if (requested < PORT_PS5_MIN_STACK_B) return PORT_PS5_MIN_STACK_B;
    if (requested > (8u << 20)) return (8u << 20);
    return requested;
}

int32_t sceKernelMprotect(const void *addr, size_t len, int prot);

static std::mutex g_backed_units_mtx;
static std::unordered_set<uint64_t> g_backed_units;
static std::unordered_set<uint64_t> g_decommitted_units;

int port_ps5_mem_back_range(uint64_t addr, uint64_t n, int require_rw) {
    if (n == 0) return 0;
    const uint64_t unit = PORT_PS5_DIRECT_UNIT;
    uint64_t start = addr & ~(unit - 1ULL);
    uint64_t end = (addr + n + unit - 1ULL) & ~(unit - 1ULL);
    int prot = require_rw ? (0x01 | 0x02) : 0x01;
    int64_t dmem_end = sceKernelGetDirectMemorySize();

    std::lock_guard<std::mutex> lk(g_backed_units_mtx);
    uint64_t cur = start;
    while (cur < end) {
        if (g_backed_units.find(cur) != g_backed_units.end()) {
            if (g_decommitted_units.find(cur) != g_decommitted_units.end()) {
                (void)sceKernelMprotect(reinterpret_cast<void *>(cur), static_cast<size_t>(unit), 0x01 | 0x02);
                std::memset(reinterpret_cast<void *>(cur), 0, static_cast<size_t>(unit));
                if (!require_rw) {
                    (void)sceKernelMprotect(reinterpret_cast<void *>(cur), static_cast<size_t>(unit), prot);
                }
                g_decommitted_units.erase(cur);
            }
            cur += unit;
            continue;
        }
        /* Coalesce contiguous unbacked 64 KiB units into a single DMEM allocation */
        uint64_t run_end = cur + unit;
        while (run_end < end && g_backed_units.find(run_end) == g_backed_units.end()) {
            run_end += unit;
        }
        size_t len = static_cast<size_t>(run_end - cur);
        int64_t phys = 0;
        /* PS5_KERNEL_DIRECT_TYPE_CPU (12) = CPU-cached WB Onion! Never pass 3 (WC Garlic -> 0.10 GB/s reads!) */
        if (sceKernelAllocateDirectMemory(0, dmem_end, len, unit, 12 /* PS5_KERNEL_DIRECT_TYPE_CPU */, &phys) != 0) {
            return -1;
        }
        /* Golden Rule §2.1: zero in private kernel-chosen VA before mapping into shared guest VA */
        void *tmp = nullptr;
        if (sceKernelMapDirectMemory(&tmp, len, 0x01 | 0x02, 0, phys, unit) == 0 && tmp) {
            std::memset(tmp, 0, len);
            (void)sceKernelMunmap(tmp, len);
        }
        void *target = reinterpret_cast<void *>(cur);
        if (sceKernelMapDirectMemory(&target, len, prot, 0x10 /* SCE_KERNEL_MAP_FIXED */, phys, unit) != 0) {
            (void)sceKernelReleaseDirectMemory(phys, len);
            return -1;
        }
        for (uint64_t u = cur; u < run_end; u += unit) {
            g_backed_units.insert(u);
            g_decommitted_units.erase(u);
        }
        cur = run_end;
    }
    return 0;
}
}

extern "C" {
int32_t sceSystemServiceLoadExec(const char *path, const char *const *argv);
int32_t sceSystemServiceHideSplashScreen(void);
uint64_t sceKernelReadTsc(void);
uint64_t sceKernelGetTscFrequency(void);
int32_t sceKernelUsleep(uint32_t microseconds);
int32_t sceKernelMprotect(const void *addr, size_t len, int prot);
int32_t scePthreadRename(pthread_t thread, const char *name);
int32_t scePthreadSetprio(pthread_t thread, int prio);

/* libSceAudioOut (48 kHz stereo s16, 256-frame grain) */
int32_t sceAudioOutInit(void);
int32_t sceAudioOutOpen(int32_t user_id, int32_t type, int32_t index, uint32_t len, uint32_t freq, uint32_t param);
int32_t sceAudioOutOutput(int32_t handle, const void *ptr);
int32_t sceAudioOutClose(int32_t handle);

/* libSceUserService / libScePad */
int32_t sceUserServiceInitialize(const void *params);
int32_t sceUserServiceGetInitialUser(int32_t *user_id);
int32_t scePadInit(void);
int32_t scePadOpen(int32_t user_id, int32_t type, int32_t index, const void *param);
int32_t scePadReadState(int32_t handle, void *data);
}

namespace nx::plat {

/* Implemented in ps5/vk_wsi_ps5.cpp */
void ps5_wsi_get_extent(uint32_t &w, uint32_t &h);
uint32_t ps5_wsi_get_refresh_hz();

/* Implemented in ps5/hud_menu_ps5.cpp */
extern std::atomic<int> g_ps5_audio_volume_pct;
extern std::atomic<bool> g_ps5_swap_confirm;
extern std::atomic<float> g_ps5_render_scale;
extern std::atomic<int> g_ps5_fps_cap;
extern std::atomic<int> g_ps5_framegen_mode;
extern std::atomic<bool> g_ps5_request_native_pause;
bool ps5_hud_process_pad(uint32_t buttons);

namespace {

constexpr uint64_t kPs5PageMask = PORT_PS5_PAGE_SIZE - 1ULL;
constexpr int kSceProtNone = 0x00;

/* Calibrated TSC state (Golden Rule §6) */
std::atomic<uint64_t> g_tsc_freq{0};
std::atomic<bool> g_verbose_checked{false};
std::atomic<bool> g_verbose_enabled{false};

bool is_verbose_logging_enabled() {
    if (!g_verbose_checked.load(std::memory_order_acquire)) {
        bool v = false;
        const char *env = std::getenv("BAYO3_VERBOSE");
        if (env && env[0] == '1') {
            v = true;
        } else {
            std::string flag_path = std::string(port_ps5_data_root()) + "/verbose.flag";
            struct stat st{};
            if (stat(flag_path.c_str(), &st) == 0) {
                v = true;
            }
        }
        g_verbose_enabled.store(v, std::memory_order_release);
        g_verbose_checked.store(true, std::memory_order_release);
    }
    return g_verbose_enabled.load(std::memory_order_relaxed);
}

/* Settings loaded once from <data_root>/bayo3.ini or /app0/bayo3.ini */
std::mutex g_ini_lock;
bool g_ini_loaded = false;
std::unordered_map<std::string, std::string> g_ini_values;

std::string trim_copy(const std::string &s) {
    size_t a = 0;
    while (a < s.size() && std::isspace(static_cast<unsigned char>(s[a]))) ++a;
    size_t b = s.size();
    while (b > a && std::isspace(static_cast<unsigned char>(s[b - 1]))) --b;
    return s.substr(a, b - a);
}

void load_ini_locked() {
    if (g_ini_loaded) return;
    g_ini_loaded = true;
    const std::string candidates[] = {
        std::string(port_ps5_data_root()) + "/bayo3.ini",
        std::string("/app0/bayo3.ini"),
    };
    for (const auto &path : candidates) {
        FILE *f = std::fopen(path.c_str(), "rb");
        if (!f) continue;
        char line[512];
        while (std::fgets(line, sizeof(line), f)) {
            std::string s = trim_copy(line);
            if (s.empty() || s[0] == '#' || s[0] == ';' || s[0] == '[') continue;
            size_t eq = s.find('=');
            if (eq == std::string::npos) continue;
            std::string k = trim_copy(s.substr(0, eq));
            std::string v = trim_copy(s.substr(eq + 1));
            if (!k.empty() && g_ini_values.find(k) == g_ini_values.end()) {
                g_ini_values[k] = v;
            }
        }
        std::fclose(f);
    }
}

/* Exact PS5 ScePadData binary layout (Golden Rule §13.B.9, verified against PS5 ABI) */
struct alignas(8) Ps5PadData {
    uint32_t buttons;
    uint8_t lx, ly, rx, ry;
    uint8_t l2, r2;
    uint8_t pad0[2];
    float orientation[4];       /* 0x0C */
    float acceleration[3];      /* 0x1C */
    float angular_velocity[3];  /* 0x28 */
    uint8_t touch_data[24];     /* 0x34 */
    uint8_t connected;          /* 0x4C */
    uint8_t reserved[64];
};
static_assert(offsetof(Ps5PadData, orientation) == 0x0C, "ScePadData.orientation must sit at 0x0C");
static_assert(offsetof(Ps5PadData, touch_data) == 0x34, "ScePadData.touch_data must sit at 0x34");
static_assert(offsetof(Ps5PadData, connected) == 0x4C, "ScePadData.connected must sit at 0x4C");

std::mutex g_pad_init_lock;
int32_t g_pad_handle = -1;
bool g_pad_services_inited = false;

void ensure_pad_open() {
    if (g_pad_handle >= 0) return;
    std::lock_guard<std::mutex> lk(g_pad_init_lock);
    if (g_pad_handle >= 0) return;
    if (!g_pad_services_inited) {
        (void)sceUserServiceInitialize(nullptr);
        (void)scePadInit();
        g_pad_services_inited = true;
    }
    int32_t uid = -1;
    if (sceUserServiceGetInitialUser(&uid) < 0 || uid < 0) {
        uid = 0xFF;
    }
    g_pad_handle = scePadOpen(uid, 0, 0, nullptr);
}

/* Hardware-paced AudioOut buffer FIFO (exact A/V sync: audio_queued() = buffer count, done_cb fires on completion) */
constexpr uint32_t kAudioGrainFrames = 256u;
struct Ps5AudioPacket {
    std::vector<int16_t> pcm;
    uint32_t frame_off = 0;
    void *ctx = nullptr;
};
std::mutex g_audio_mtx;
std::deque<Ps5AudioPacket> g_audio_q;
std::atomic<uint32_t> g_audio_q_count{0};
std::atomic<bool> g_audio_paused{false};
std::atomic<bool> g_audio_running{false};
AudioDone g_audio_done_cb = nullptr;
int32_t g_audio_handle = -1;

void *audio_drain_thread(void * /*arg*/) {
    scePthreadRename(pthread_self(), "bayo3_audio_ps5");
    scePthreadSetprio(pthread_self(), 600);
    int16_t grain[kAudioGrainFrames * 2u];
    std::vector<void *> completed;
    completed.reserve(4);

    while (g_audio_running.load(std::memory_order_acquire)) {
        completed.clear();
        /* ALWAYS drain g_audio_q at 48 kHz and signal done_cb even while muted so cutscene
         * video/audio timelines never stall or drift apart when the PS5 menu is toggled. */
        const int vol = g_ps5_audio_volume_pct.load(std::memory_order_relaxed);
        uint32_t filled = 0;
        {
            std::lock_guard<std::mutex> lk(g_audio_mtx);
            while (filled < kAudioGrainFrames && !g_audio_q.empty()) {
                Ps5AudioPacket &pkt = g_audio_q.front();
                uint32_t pkt_frames = static_cast<uint32_t>(pkt.pcm.size() / 2u);
                uint32_t rem = (pkt.frame_off < pkt_frames) ? (pkt_frames - pkt.frame_off) : 0u;
                uint32_t take = std::min(kAudioGrainFrames - filled, rem);
                for (uint32_t i = 0; i < take; ++i) {
                    int32_t l = pkt.pcm[(pkt.frame_off + i) * 2u + 0u];
                    int32_t r = pkt.pcm[(pkt.frame_off + i) * 2u + 1u];
                    if (vol != 100) {
                        l = (l * vol) / 100;
                        r = (r * vol) / 100;
                    }
                    grain[(filled + i) * 2u + 0u] = static_cast<int16_t>(l);
                    grain[(filled + i) * 2u + 1u] = static_cast<int16_t>(r);
                }
                pkt.frame_off += take;
                filled += take;
                if (pkt.frame_off >= pkt_frames) {
                    completed.push_back(pkt.ctx);
                    g_audio_q.pop_front();
                }
            }
            g_audio_q_count.store(static_cast<uint32_t>(g_audio_q.size()), std::memory_order_release);
        }
        if (filled < kAudioGrainFrames) {
            std::memset(&grain[filled * 2u], 0, (kAudioGrainFrames - filled) * 2u * sizeof(int16_t));
        }
        if (g_audio_paused.load(std::memory_order_relaxed)) {
            std::memset(grain, 0, sizeof(grain));
        }

        if (g_audio_handle >= 0) {
            if (sceAudioOutOutput(g_audio_handle, grain) < 0) {
                /* Golden Rule §13.B.7: pace error at 1 grain (5333 us) so prio-600 never spin-starves */
                sceKernelUsleep(5333u);
            }
        } else {
            sceKernelUsleep(5333u);
        }

        /* Release completed buffers AFTER libSceAudioOut has accepted their final grain (exact 48 kHz A/V sync) */
        if (g_audio_done_cb) {
            for (void *ctx : completed) {
                g_audio_done_cb(ctx);
            }
        }
    }
    return nullptr;
}

struct ThreadStartCtx {
    ThreadFn fn;
    void *arg;
};

void *thread_trampoline(void *p) {
    auto *ctx = static_cast<ThreadStartCtx *>(p);
    ThreadFn fn = ctx->fn;
    void *arg = ctx->arg;
    delete ctx;
    fn(arg);
    return nullptr;
}

int g_dummy_window_token = 1;

}  // namespace

/* ---- memory: fixed-address reservations (<= 16 GiB chunks on PS5 FW 13.59) ---- */

bool reserve(uint64_t addr, uint64_t size) {
    uint64_t cur = addr;
    uint64_t rem = size;
    while (rem > 0) {
        uint64_t chunk = std::min<uint64_t>(rem, BAYO3_PS5_MAX_RESERVE_CHUNK);
        void *req = reinterpret_cast<void *>(cur);
        int rc = sceKernelReserveVirtualRange(&req, static_cast<size_t>(chunk), 0, PORT_PS5_DIRECT_UNIT);
        if (rc != 0 || reinterpret_cast<uint64_t>(req) != cur) {
            return false;
        }
        cur += chunk;
        rem -= chunk;
    }
    return true;
}

bool commit(uint64_t addr, uint64_t size) {
    if (size == 0) return true;
    uint64_t a = addr & ~kPs5PageMask;
    uint64_t e = (addr + size + kPs5PageMask) & ~kPs5PageMask;
    return port_ps5_mem_back_range(a, e - a, 1) == 0;
}

void decommit(uint64_t addr, uint64_t size) {
    if (size == 0) return;
    const uint64_t unit = PORT_PS5_DIRECT_UNIT;
    const uint64_t end = addr + size;
    uint64_t first = (addr + unit - 1ULL) & ~(unit - 1ULL);
    uint64_t last = end & ~(unit - 1ULL);
    std::lock_guard<std::mutex> lk(g_backed_units_mtx);
    if (first > addr) {
        uint64_t head_unit = addr & ~(unit - 1ULL);
        uint64_t n = std::min(first, end) - addr;
        if (g_backed_units.find(head_unit) != g_backed_units.end() &&
            g_decommitted_units.find(head_unit) == g_decommitted_units.end()) {
            std::memset(reinterpret_cast<void *>(addr), 0, static_cast<size_t>(n));
        }
    }
    for (uint64_t u = first; u < last; u += unit) {
        if (g_backed_units.find(u) != g_backed_units.end() &&
            g_decommitted_units.find(u) == g_decommitted_units.end()) {
            (void)sceKernelMprotect(reinterpret_cast<void *>(u), static_cast<size_t>(unit), kSceProtNone);
            g_decommitted_units.insert(u);
        }
    }
    if (end > last && last >= first) {
        uint64_t tail_unit = last;
        uint64_t n = end - last;
        if (g_backed_units.find(tail_unit) != g_backed_units.end() &&
            g_decommitted_units.find(tail_unit) == g_decommitted_units.end()) {
            std::memset(reinterpret_cast<void *>(last), 0, static_cast<size_t>(n));
        }
    }
}

bool reserve_guest_layout() {
    return true;
}

/* ---- threads and time ---- */

void start_thread(ThreadFn fn, void *arg, size_t stack_size) {
    pthread_t tid{};
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    size_t req = stack_size ? stack_size : PORT_PS5_GUEST_STACK_B;
    size_t capped = port_ps5_stack_cap_for_name("bayo3_guest", req);
    if (capped < PORT_PS5_MIN_STACK_B) capped = PORT_PS5_MIN_STACK_B;
    pthread_attr_setstacksize(&attr, capped);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    auto *ctx = new ThreadStartCtx{fn, arg};
    if (pthread_create(&tid, &attr, thread_trampoline, ctx) != 0) {
        delete ctx;
    }
    pthread_attr_destroy(&attr);
}

[[noreturn]] void exit_thread() {
    /*
     * Guest threads are detached; calling pthread_exit() triggers libps5platform
     * run_destructors() -> mspace_free() faults under -femulated-tls on PS5.
     * Kernel has already signaled KThread completion before calling exit_thread(),
     * so parking at 0% CPU avoids the TLS destructor crash cleanly.
     */
    for (;;) {
        sceKernelUsleep(1000000u);
    }
}

[[noreturn]] void exit_process(int code) {
    if (code == 0) {
        /* Golden Rule §2.5: clean shell return without CE-108255-1 */
        (void)sceSystemServiceLoadExec("exit", nullptr);
    }
    _exit(code);
}

uint64_t monotonic_ns();

void sleep_ns(int64_t ns) {
    if (ns <= 0) return;
    /* PS5 sceKernelUsleep has ~1-4 ms kernel timer slack; spin with PAUSE for sub-50 us guest sync waits */
    if (ns <= 50000) {
        uint64_t freq = g_tsc_freq.load(std::memory_order_relaxed);
        if (freq == 0) {
            freq = sceKernelGetTscFrequency();
            if (freq == 0) freq = 1000000000ULL;
            g_tsc_freq.store(freq, std::memory_order_relaxed);
        }
        const uint64_t ticks = (static_cast<__uint128_t>(static_cast<uint64_t>(ns)) * freq) / 1000000000ULL;
        const uint64_t target = sceKernelReadTsc() + ticks;
        while (sceKernelReadTsc() < target) {
            __builtin_ia32_pause();
        }
        return;
    }
    uint32_t us = static_cast<uint32_t>(std::min<int64_t>(ns / 1000, 1000000));
    if (us == 0) us = 1;
    sceKernelUsleep(us);
}

void yield() {
    sched_yield();
}

void set_thread_name(const char *name) {
    if (name && *name) {
        (void)scePthreadRename(pthread_self(), name);
    }
}

int64_t current_thread_id() {
    return static_cast<int64_t>(reinterpret_cast<uintptr_t>(pthread_self()));
}

bool profile(const int64_t * /*tids*/, const uint64_t *const * /*guest_lr*/, size_t /*count*/,
             int /*seconds*/, const std::string & /*path*/) {
    return false;
}

uint64_t monotonic_ns() {
    uint64_t freq = g_tsc_freq.load(std::memory_order_relaxed);
    if (freq == 0) {
        freq = sceKernelGetTscFrequency();
        if (freq == 0) freq = 1000000000ULL;
        g_tsc_freq.store(freq, std::memory_order_relaxed);
    }
    uint64_t tsc = sceKernelReadTsc();
    __uint128_t num = static_cast<__uint128_t>(tsc) * 1000000000ULL;
    return static_cast<uint64_t>(num / freq);
}

/* ---- files ---- */

FILE *fopen_utf8(const std::string &path, const char *mode) {
    return std::fopen(path.c_str(), mode);
}

int64_t ftell64(FILE *f) {
    return static_cast<int64_t>(ftello(f));
}

int fseek64(FILE *f, int64_t off, int origin) {
    return fseeko(f, static_cast<off_t>(off), origin);
}

static bool is_bayo3_guest_va(uint64_t addr) {
    return (addr >= BAYO3_PS5_NX_BASE && addr < BAYO3_PS5_NX_BASE + BAYO3_PS5_MODULE_SIZE) ||
           (addr >= BAYO3_PS5_HEAP_BASE && addr < BAYO3_PS5_HEAP_BASE + BAYO3_PS5_HEAP_SIZE) ||
           (addr >= BAYO3_PS5_ALIAS_BASE && addr < BAYO3_PS5_ALIAS_BASE + BAYO3_PS5_ALIAS_SIZE) ||
           (addr >= BAYO3_PS5_STACK_BASE && addr < BAYO3_PS5_STACK_BASE + BAYO3_PS5_STACK_SIZE) ||
           (addr >= BAYO3_PS5_KERNEL_BASE && addr < BAYO3_PS5_KERNEL_BASE + BAYO3_PS5_KERNEL_SIZE);
}

uint64_t read_at(FILE *f, int64_t off, void *buf, uint64_t size) {
    if (!f || !buf || size == 0) return 0;
    /* Golden Rule §6: back lazy guest VA pages before pread(), NEVER host mspace/stack in unreserved holes! */
    const uint64_t addr = reinterpret_cast<uint64_t>(buf);
    if (is_bayo3_guest_va(addr)) {
        (void)port_ps5_mem_back_range(addr, size, 1);
    }
    int fd = fileno(f);
    if (fd < 0) return 0;
    uint64_t total = 0;
    auto *dst = static_cast<uint8_t *>(buf);
    while (total < size) {
        ssize_t n = pread(fd, dst + total, static_cast<size_t>(size - total), static_cast<off_t>(off + total));
        if (n < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (n == 0) break;
        total += static_cast<uint64_t>(n);
    }
    return total;
}

bool make_dirs(const std::string &path) {
    if (path.empty()) return false;
    std::string cur;
    cur.reserve(path.size());
    for (size_t i = 0; i < path.size(); ++i) {
        cur.push_back(path[i]);
        if (path[i] == '/' && cur.size() > 1) {
            (void)mkdir(cur.c_str(), 0755);
        }
    }
    if (mkdir(path.c_str(), 0755) == 0 || errno == EEXIST) {
        return true;
    }
    struct stat st{};
    return stat(path.c_str(), &st) == 0 && S_ISDIR(st.st_mode);
}

/* ---- output & settings ---- */

static int g_boot_log_fd = -1;

static void boot_log_write(const char *line) {
    if (!line || !*line) return;
    port_ps5_klog(line);
    if (g_boot_log_fd < 0) {
        std::string dir = std::string(port_ps5_data_root()) + "/logs";
        (void)mkdir(dir.c_str(), 0755);
        std::string path = dir + "/bayo3_boot.log";
        g_boot_log_fd = open(path.c_str(), O_WRONLY | O_CREAT | O_APPEND, 0644);
    }
    if (g_boot_log_fd >= 0) {
        size_t n = std::strlen(line);
        (void)write(g_boot_log_fd, line, n);
        if (n == 0 || line[n - 1] != '\n') {
            (void)write(g_boot_log_fd, "\n", 1);
        }
    }
}

void log_line(const char *line) {
    if (!line || !*line) return;
    if (!is_verbose_logging_enabled()) return;
    boot_log_write(line);
}

std::string data_root() {
    return std::string(port_ps5_data_root());
}

std::string setting(const std::string &key) {
    std::string upper;
    upper.reserve(key.size());
    for (char ch : key) upper.push_back(static_cast<char>(std::toupper(static_cast<unsigned char>(ch))));

    std::string env_bayo = "BAYO3_" + upper;
    if (const char *v = std::getenv(env_bayo.c_str())) return std::string(v);
    std::string env_nx = "NX_" + upper;
    if (const char *v = std::getenv(env_nx.c_str())) return std::string(v);

    std::lock_guard<std::mutex> lk(g_ini_lock);
    load_ini_locked();
    auto it = g_ini_values.find(key);
    if (it != g_ini_values.end()) return it->second;
    return {};
}

/* ---- display, input, audio ---- */

void *create_window() {
    (void)sceSystemServiceHideSplashScreen();
    return &g_dummy_window_token;
}

void release_window(void * /*w*/) {}

uint64_t window_generation() {
    return 1;
}

bool window_minimized() {
    return false;
}

void window_size(uint32_t &w, uint32_t &h) {
    ps5_wsi_get_extent(w, h);
}

void screen_size(uint32_t &w, uint32_t &h) {
    ps5_wsi_get_extent(w, h);
}

uint32_t screen_refresh_hz() {
    return ps5_wsi_get_refresh_hz();
}

float default_render_scale() {
    return g_ps5_render_scale.load(std::memory_order_relaxed);
}

static uint64_t g_cmd_input_buttons = 0;
static uint32_t g_cmd_input_ps5_raw = 0;
static uint64_t g_cmd_input_until_ns = 0;
static uint64_t g_cmd_input_last_poll_ns = 0;

static uint64_t cmd_input_now_ns() {
    struct timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return uint64_t(ts.tv_sec) * 1000000000ULL + uint64_t(ts.tv_nsec);
}

static void poll_cmd_input_file(uint64_t now) {
    if (now < g_cmd_input_last_poll_ns + 50000000ULL) return;
    g_cmd_input_last_poll_ns = now;
    char path[300];
    std::snprintf(path, sizeof(path), "%s/cmd_input.txt", port_ps5_data_root());
    FILE *f = std::fopen(path, "rb");
    if (!f) return;
    char line[128] = {0};
    if (std::fgets(line, sizeof(line), f)) {
        char btn[64] = {0};
        unsigned ms = 200;
        if (std::sscanf(line, "%63s %u", btn, &ms) >= 1) {
            uint64_t mask = 0;
            uint32_t ps5_raw = 0;
            if (std::strcmp(btn, "MENU") == 0) { ps5_raw = 0x00000006u; /* L3+R3 */ }
            else if (std::strcmp(btn, "CIRCLE") == 0 || std::strcmp(btn, "A") == 0) { mask = kA; ps5_raw = 0x00002000u; }
            else if (std::strcmp(btn, "CROSS") == 0 || std::strcmp(btn, "B") == 0) { mask = kB; ps5_raw = 0x00004000u; }
            else if (std::strcmp(btn, "TRIANGLE") == 0 || std::strcmp(btn, "X") == 0) { mask = kX; ps5_raw = 0x00001000u; }
            else if (std::strcmp(btn, "SQUARE") == 0 || std::strcmp(btn, "Y") == 0) { mask = kY; ps5_raw = 0x00008000u; }
            else if (std::strcmp(btn, "PLUS") == 0 || std::strcmp(btn, "OPTIONS") == 0 || std::strcmp(btn, "START") == 0) { mask = kPlus; ps5_raw = 0x00000008u; }
            else if (std::strcmp(btn, "MINUS") == 0 || std::strcmp(btn, "TOUCHPAD") == 0) { mask = kMinus; ps5_raw = 0x00100000u; }
            else if (std::strcmp(btn, "UP") == 0) { mask = kUp; ps5_raw = 0x00000010u; }
            else if (std::strcmp(btn, "DOWN") == 0) { mask = kDown; ps5_raw = 0x00000040u; }
            else if (std::strcmp(btn, "LEFT") == 0) { mask = kLeft; ps5_raw = 0x00000080u; }
            else if (std::strcmp(btn, "RIGHT") == 0) { mask = kRight; ps5_raw = 0x00000020u; }
            else if (std::strcmp(btn, "L") == 0 || std::strcmp(btn, "L1") == 0) { mask = kL; ps5_raw = 0x00000400u; }
            else if (std::strcmp(btn, "R") == 0 || std::strcmp(btn, "R1") == 0) { mask = kR; ps5_raw = 0x00000800u; }
            else if (std::strcmp(btn, "ZL") == 0 || std::strcmp(btn, "L2") == 0) { mask = kZL; ps5_raw = 0x00000100u; }
            else if (std::strcmp(btn, "ZR") == 0 || std::strcmp(btn, "R2") == 0) { mask = kZR; ps5_raw = 0x00000200u; }
            else if (std::strcmp(btn, "L3") == 0) { mask = kStickL; ps5_raw = 0x00000002u; }
            else if (std::strcmp(btn, "R3") == 0) { mask = kStickR; ps5_raw = 0x00000004u; }
            if (mask != 0 || ps5_raw != 0) {
                if (ms < 16) ms = 16;
                if (ms > 5000) ms = 5000;
                g_cmd_input_buttons = mask;
                g_cmd_input_ps5_raw = ps5_raw;
                g_cmd_input_until_ns = now + uint64_t(ms) * 1000000ULL;
                char msg[128];
                std::snprintf(msg, sizeof(msg), "[bayo3-ps5] cmd_input: %s (%u ms)", btn, ms);
                log_line(msg);
            }
        }
    }
    std::fclose(f);
    (void)unlink(path);
}

void read_pad(PadState &p) {
    p = PadState{};
    const uint64_t now = cmd_input_now_ns();
    poll_cmd_input_file(now);

    uint32_t raw_ps5 = 0;
    uint64_t inj_nx = 0;
    if (now < g_cmd_input_until_ns) {
        raw_ps5 |= g_cmd_input_ps5_raw;
        inj_nx |= g_cmd_input_buttons;
    }

    ensure_pad_open();
    Ps5PadData d{};
    bool pad_ok = false;
    if (g_pad_handle >= 0 && scePadReadState(g_pad_handle, &d) >= 0 && d.connected) {
        pad_ok = true;
        raw_ps5 |= d.buttons;
    }

    /* Route PS5 HUD / Essential Menu combo & navigation first; pulse a clean native Start
     * (kPlus) press when the overlay opens so cutscenes/gameplay pause natively without A/V drift. */
    static uint64_t g_auto_pause_until_ns = 0;
    const bool menu_consumed = ps5_hud_process_pad(raw_ps5);
    if (g_ps5_request_native_pause.exchange(false, std::memory_order_acq_rel)) {
        g_auto_pause_until_ns = now + 100000000ULL;
    }
    if (menu_consumed) {
        if (now < g_auto_pause_until_ns) {
            p.buttons = kPlus;
        }
        return;
    }
    g_auto_pause_until_ns = 0;

    p.buttons |= inj_nx;
    if (!pad_ok) {
        return;
    }

    const uint32_t b = d.buttons;
    const bool swap_confirm = g_ps5_swap_confirm.load(std::memory_order_relaxed);
    /* PS5 DualSense -> Switch Npad mapping (default: Circle=A, Cross=B; swap_confirm: Cross=A, Circle=B) */
    if (b & 0x00002000u) p.buttons |= swap_confirm ? kB : kA;  /* Circle */
    if (b & 0x00004000u) p.buttons |= swap_confirm ? kA : kB;  /* Cross */
    if (b & 0x00001000u) p.buttons |= kX;       /* Triangle */
    if (b & 0x00008000u) p.buttons |= kY;       /* Square */
    if (b & 0x00000002u) p.buttons |= kStickL;  /* L3 */
    if (b & 0x00000004u) p.buttons |= kStickR;  /* R3 */
    if (b & 0x00000400u) p.buttons |= kL;       /* L1 */
    if (b & 0x00000800u) p.buttons |= kR;       /* R1 */
    if (b & 0x00000100u || d.l2 > 32) p.buttons |= kZL;
    if (b & 0x00000200u || d.r2 > 32) p.buttons |= kZR;
    if (b & 0x00000008u) p.buttons |= kPlus;    /* Options */
    if (b & 0x00100000u) p.buttons |= kMinus;   /* Touchpad click */
    if (b & 0x00000080u) p.buttons |= kLeft;
    if (b & 0x00000010u) p.buttons |= kUp;
    if (b & 0x00000020u) p.buttons |= kRight;
    if (b & 0x00000040u) p.buttons |= kDown;

    auto axis = [](uint8_t v) -> int32_t {
        int32_t centered = (static_cast<int32_t>(v) - 128) * 256;
        return std::clamp(centered, -kStickMax, kStickMax);
    };
    p.lx = axis(d.lx);
    p.ly = -axis(d.ly);
    p.rx = axis(d.rx);
    p.ry = -axis(d.ry);
}

bool headless() {
    const char *e = std::getenv("NX_HEADLESS");
    return e && e[0] == '1';
}

/* ---- audio: 48 kHz s16 stereo over libSceAudioOut ---- */

bool audio_open(AudioDone done) {
    g_audio_done_cb = done;
    (void)sceAudioOutInit();
    /* On PS5, SCE_AUDIO_OUT_PORT_TYPE_MAIN (type 0) requires user_id = 0xFF (SCE_USER_SERVICE_USER_ID_SYSTEM). */
    g_audio_handle = sceAudioOutOpen(0xFF, 0, 0, kAudioGrainFrames, 48000u, 1u);
    if (g_audio_handle < 0) {
        (void)sceUserServiceInitialize(nullptr);
        int32_t uid = 0xFF;
        if (sceUserServiceGetInitialUser(&uid) >= 0) {
            g_audio_handle = sceAudioOutOpen(uid, 0, 0, kAudioGrainFrames, 48000u, 1u);
        }
    }
    char abuf[128];
    std::snprintf(abuf, sizeof(abuf), "[bayo3-ps5] audio_open: sceAudioOutOpen handle=%d", g_audio_handle);
    boot_log_write(abuf);
    if (g_audio_handle < 0) {
        return false;
    }
    g_audio_running.store(true, std::memory_order_release);
    pthread_t tid{};
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 256u << 10);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    if (pthread_create(&tid, &attr, audio_drain_thread, nullptr) != 0) {
        /* Golden Rule §13.B.7: close handle immediately on pthread_create failure */
        g_audio_running.store(false, std::memory_order_release);
        sceAudioOutClose(g_audio_handle);
        g_audio_handle = -1;
        pthread_attr_destroy(&attr);
        return false;
    }
    pthread_attr_destroy(&attr);
    return true;
}

bool audio_submit(const void *data, size_t bytes, void *ctx) {
    if (g_audio_handle < 0 || !data || bytes < 4) return false;
    const auto *src = static_cast<const int16_t *>(data);
    size_t samples = (bytes / 4u) * 2u;
    Ps5AudioPacket pkt;
    pkt.pcm.assign(src, src + samples);
    pkt.frame_off = 0;
    pkt.ctx = ctx;
    {
        std::lock_guard<std::mutex> lk(g_audio_mtx);
        g_audio_q.push_back(std::move(pkt));
        g_audio_q_count.store(static_cast<uint32_t>(g_audio_q.size()), std::memory_order_release);
    }
    return true;
}

uint32_t audio_queued() {
    return g_audio_q_count.load(std::memory_order_acquire);
}

void audio_pause(bool paused) {
    g_audio_paused.store(paused, std::memory_order_release);
}

}  // namespace nx::plat

#ifdef BAYO3_PS5_FULL_MAIN
namespace nx {
void boot();
}

static void *bayo3_ps5_boot_thread(void * /*arg*/) {
    scePthreadRename(pthread_self(), "bayo3_main");
    nx::plat::log_line("[bayo3-ps5] bayo3_ps5_boot_thread entered -> calling nx::boot()");
    nx::boot();
    nx::plat::log_line("[bayo3-ps5] nx::boot() returned cleanly");
    return nullptr;
}

static void bayo3_ps5_sig_handler(int sig, siginfo_t *si, void *uctx) {
    if ((sig == SIGSEGV || sig == SIGBUS) && si && nx::plat::write_watch_fault(si->si_addr)) {
        return;
    }
    char buf[512];
    uint64_t fault_addr = si ? reinterpret_cast<uint64_t>(si->si_addr) : 0ULL;
    uint64_t rip = 0ULL, rbp = 0ULL, rsp = 0ULL;
    if (uctx) {
        auto *uc = reinterpret_cast<ucontext_t *>(uctx);
        rip = static_cast<uint64_t>(uc->uc_mcontext.mc_rip);
        rbp = static_cast<uint64_t>(uc->uc_mcontext.mc_rbp);
        rsp = static_cast<uint64_t>(uc->uc_mcontext.mc_rsp);
    }
    int n = std::snprintf(
        buf, sizeof(buf),
        "[bayo3-ps5] SIGNAL sig=%d fault=0x%016llx rip=0x%016llx (pie_off=0x%llx) rsp=0x%016llx rbp=0x%016llx\n",
        sig,
        static_cast<unsigned long long>(fault_addr),
        static_cast<unsigned long long>(rip),
        static_cast<unsigned long long>(rip >= 0x400000ULL ? (rip - 0x400000ULL) : 0ULL),
        static_cast<unsigned long long>(rsp),
        static_cast<unsigned long long>(rbp)
    );
    if (n > 0) {
        sceKernelDebugOutText(0, buf);
        if (nx::plat::g_boot_log_fd >= 0) {
            (void)write(nx::plat::g_boot_log_fd, buf, static_cast<size_t>(n));
        }
    }
    /* Walk up to 8 frame-pointer callers */
    uint64_t fp = rbp;
    for (int depth = 0; depth < 8 && fp >= 0x10000ULL && (fp & 7ULL) == 0; ++depth) {
        auto *frame = reinterpret_cast<const uint64_t *>(fp);
        uint64_t next_fp = frame[0];
        uint64_t ret_ip = frame[1];
        int m = std::snprintf(
            buf, sizeof(buf),
            "[bayo3-ps5]   bt[%d] rip=0x%016llx (pie_off=0x%llx)\n",
            depth,
            static_cast<unsigned long long>(ret_ip),
            static_cast<unsigned long long>(ret_ip >= 0x400000ULL ? (ret_ip - 0x400000ULL) : 0ULL)
        );
        if (m > 0) {
            sceKernelDebugOutText(0, buf);
            if (nx::plat::g_boot_log_fd >= 0) {
                (void)write(nx::plat::g_boot_log_fd, buf, static_cast<size_t>(m));
            }
        }
        if (next_fp <= fp || next_fp - fp > (16ULL << 20)) break;
        fp = next_fp;
    }
    _exit(128 + sig);
}

static void *bayo3_ps5_watchdog_thread(void * /*arg*/) {
    scePthreadRename(pthread_self(), "bayo3_watchdog");
    std::string exit_flag = std::string(port_ps5_data_root()) + "/exit.flag";
    for (;;) {
        sceKernelUsleep(250000);
        struct stat st{};
        if (stat(exit_flag.c_str(), &st) == 0) {
            (void)unlink(exit_flag.c_str());
            nx::plat::log_line("[bayo3-ps5] exit.flag detected -> clean LoadExec(exit)");
            nx::plat::exit_process(0);
        }
    }
    return nullptr;
}

int main(int /*argc*/, char ** /*argv*/) {
    port_ps5_init_platform();
    (void)sceSystemServiceHideSplashScreen();

    /* Keep boot prewarm off (no stale .keys flood), and compile brand-new cold graphics
     * pipelines asynchronously on 1 dedicated 4 MiB-stack serialized RADV worker + EDS1/EDS3
     * dynamic cull/front/blend so new bosses/VFX never stall the replay thread to 1 FPS. */
    setenv("NX_PIPE_PREWARM", "0", 0);
    setenv("NX_PIPE_THREADS", "1", 0);
    setenv("NX_ASYNC_PIPELINES", "1", 0);
    setenv("NX_EXTENDED_DYNAMIC_STATE", "1", 0);
    /* Enable Linux/Android/Windows high-throughput defaults + PS5 hot-path cuts */
    setenv("NX_EARLY_COMPLETE", "1", 0);
    setenv("NX_RECORD_COMPACT", "1", 0);
    setenv("NX_RECORD_BATCH", "1", 0);
    setenv("NX_PRESENT_QUEUE", "3", 0);
    setenv("NX_MICRO", "1", 0);
    setenv("NX_CRASH_NVN", "0", 0);
    setenv("NX_REPLAY_CUTS", "all", 0);
    setenv("NX_SPLIT_EXACT", "1", 0);
    setenv("NX_CLEARS_TRANSFER", "1", 0);
    setenv("NX_DYNAMIC_UBO", "1", 0);
    /* Offload 38-40 MB/frame combat uploads, write-backs, and ASTC decodes across PS5's 7 app cores */
    setenv("NX_COPY_BEHIND", "3", 0);
    setenv("NX_COPY_THREADS", "6", 0);
    setenv("NX_ASTC_BEHIND", "1", 0);
    /* Keep host-side texture caches bounded within PS5's 1 GiB Flexible Memory (256+256 MiB
     * starves mspace after ~40 min at 4K -> black textures + std::bad_alloc in deswizzle_texture). */
    setenv("NX_ASTC_CACHE_MB", "64", 0);
    setenv("NX_TEX_PREP_MB", "64", 0);
    /* Live 60/30 FPS cap from bayo3.ini (60 FPS unlocked by default; FrameGen disabled) */
    {
        std::string saved_cap = nx::plat::setting("fps_cap");
        const int cap = (saved_cap == "30") ? 30 : 60;
        nx::plat::g_ps5_fps_cap.store(cap, std::memory_order_release);
        nx::plat::g_ps5_framegen_mode.store(0, std::memory_order_release);
    }
    /* Standard 1440p default + AMD FSR 1.0 (EASU + RCAS) + 16x AF; sync HDMI swapchain height on boot */
    std::string saved_res = nx::plat::setting("render_res");
    if (saved_res.empty()) saved_res = "2560x1440";
    setenv("NX_RENDER_RES", saved_res.c_str(), 0);
    {
        uint32_t res_w = 0, res_h = 0;
        if (std::sscanf(saved_res.c_str(), "%ux%u", &res_w, &res_h) == 2 ||
            std::sscanf(saved_res.c_str(), "%uX%u", &res_w, &res_h) == 2) {
            if (res_h >= 2160u) {
                setenv("BAYO3_DISPLAY_HEIGHT", "2160", 0);
            } else if (res_h >= 1440u) {
                setenv("BAYO3_DISPLAY_HEIGHT", "1440", 0);
            } else {
                setenv("BAYO3_DISPLAY_HEIGHT", "1080", 0);
            }
        } else {
            setenv("BAYO3_DISPLAY_HEIGHT", "1440", 0);
        }
    }
    setenv("NX_FSR", "1", 0);
    setenv("NX_FSR_SHARP", "0.2", 0);
    setenv("NX_ANISO", "16", 0);

    /* Enable full nx::log() -> bayo3_boot.log streaming when verbose.flag or BAYO3_VERBOSE=1 is set;
     * silence non-verbose nx.log disk flushes via /dev/null to avoid cutscene I/O jitter. */
    std::string flag_path = std::string(port_ps5_data_root()) + "/verbose.flag";
    std::string prof_path = std::string(port_ps5_data_root()) + "/prof.flag";
    struct stat vst{};
    const char *env_v = std::getenv("BAYO3_VERBOSE");
    const char *env_p = std::getenv("BAYO3_PROF");
    const bool verbose = (env_v && env_v[0] == '1') || (stat(flag_path.c_str(), &vst) == 0);
    const bool prof_on = (env_p && env_p[0] == '1') || (stat(prof_path.c_str(), &vst) == 0);
    if (verbose) {
        setenv("NX_LOG_STDERR", "1", 0);
        std::string nx_log_path = std::string(port_ps5_data_root()) + "/logs/nx_run.log";
        setenv("NX_LOG", nx_log_path.c_str(), 0);
    } else {
        setenv("NX_LOG", "/dev/null", 0);
    }
    if (prof_on) {
        setenv("NX_REPLAY_PROF", "1", 0);
        setenv("NX_PRESENT_TIMING", "1", 0);
        setenv("NX_INDIRECT_PROF", "1", 0);
        setenv("NX_SCENE_PROBE", "60", 0);
    }

    /* Clear any stale exit.flag left behind by a previously crashed/exited run */
    {
        std::string stale_exit = std::string(port_ps5_data_root()) + "/exit.flag";
        (void)unlink(stale_exit.c_str());
    }

    nx::plat::log_line("[bayo3-ps5] main() entry — starting watchdog + nx::boot() thread");
    {
        pthread_t wd_tid{};
        pthread_attr_t wda;
        pthread_attr_init(&wda);
        pthread_attr_setstacksize(&wda, 256u << 10);
        pthread_attr_setdetachstate(&wda, PTHREAD_CREATE_DETACHED);
        (void)pthread_create(&wd_tid, &wda, bayo3_ps5_watchdog_thread, nullptr);
        pthread_attr_destroy(&wda);
    }
    {
        struct sigaction sa{};
        sa.sa_sigaction = bayo3_ps5_sig_handler;
        sa.sa_flags = SA_SIGINFO;
        sigaction(SIGSEGV, &sa, nullptr);
        sigaction(SIGBUS, &sa, nullptr);
        sigaction(SIGABRT, &sa, nullptr);
        sigaction(SIGILL, &sa, nullptr);
    }

    /* Golden Rule §6: suppress synchronous PS5 stderr VFS stalls unless verbose.flag is present */
    if (!verbose) {
        int devnull = open("/dev/null", O_WRONLY);
        if (devnull >= 0) {
            dup2(devnull, STDOUT_FILENO);
            dup2(devnull, STDERR_FILENO);
            if (devnull > STDERR_FILENO) close(devnull);
        }
    }

    pthread_t boot_tid{};
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, PORT_PS5_GUEST_STACK_B);
    int prc = pthread_create(&boot_tid, &attr, bayo3_ps5_boot_thread, nullptr);
    if (prc != 0) {
        char msg[128];
        std::snprintf(msg, sizeof(msg), "[bayo3-ps5] pthread_create(4MiB) failed rc=%d -> running nx::boot() inline", prc);
        nx::plat::log_line(msg);
        nx::boot();
    } else {
        nx::plat::log_line("[bayo3-ps5] pthread_create OK -> joining boot_tid");
        pthread_join(boot_tid, nullptr);
    }
    pthread_attr_destroy(&attr);
    nx::plat::log_line("[bayo3-ps5] main() exiting with code 0");
    nx::plat::exit_process(0);
}
#endif
