/*
 * bayo3-ps5-recomp — PS5 DMEM/FMEM memory guard (replaces Linux /proc/self/statm).
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <pthread.h>
#include <unistd.h>

#include "port_plat_ps5.h"

namespace nx::plat {

namespace {

std::atomic<bool> g_guard_started{false};

void *memguard_thread_entry(void * /*arg*/) {
    uint64_t ticks = 0;
    for (;;) {
        usleep(250000);
        ++ticks;
        if ((ticks % 120u) == 0u) {
            PortPs5Arena arena{};
            if (port_mem_query_arena(&arena) == 0) {
                char msg[256];
                std::snprintf(
                    msg, sizeof(msg),
                    "[bayo3-ps5] memguard: dmem_free=%llu MiB fmem_free=%llu MiB floor_ok=%d\n",
                    static_cast<unsigned long long>(arena.dmem_free_bytes >> 20),
                    static_cast<unsigned long long>(arena.fmem_free_bytes >> 20),
                    arena.floor_ok
                );
                port_ps5_klog(msg);
            }
        }
    }
    return nullptr;
}

}  // namespace

void start_memory_guard() {
    bool expected = false;
    if (!g_guard_started.compare_exchange_strong(expected, true)) {
        return;
    }
    pthread_t tid{};
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 256u << 10);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    if (pthread_create(&tid, &attr, memguard_thread_entry, nullptr) != 0) {
        g_guard_started.store(false);
    }
    pthread_attr_destroy(&attr);
}

uint64_t memguard_overlap_ns(uint64_t /*from*/, uint64_t /*to*/) {
    return 0;
}

}  // namespace nx::plat
