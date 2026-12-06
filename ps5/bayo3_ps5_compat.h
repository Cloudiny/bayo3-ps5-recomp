/*
 * bayo3-ps5-recomp — PS5 FreeBSD compatibility header force-included for upstream C++20 runtime TUs.
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Keeps third_party/upstream/ 100% immutable (Golden Rule §1.1) while providing minimal POSIX
 * declarations expected by Linux-oriented runtime helpers (kernel_watch.cpp, write_watch.cpp).
 */
#ifndef BAYO3_PS5_COMPAT_H
#define BAYO3_PS5_COMPAT_H

#if defined(__PROSPERO__) && defined(__cplusplus)
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

extern "C" {
static inline ssize_t bayo3_ps5_readlink(const char * /*path*/, char * /*buf*/, size_t /*bufsiz*/) {
    return -1;
}
static inline long bayo3_ps5_gettid(void) {
    return static_cast<long>(reinterpret_cast<uintptr_t>(pthread_self()));
}
}

#ifndef readlink
#define readlink bayo3_ps5_readlink
#endif
#ifndef gettid
#define gettid bayo3_ps5_gettid
#endif
#endif

#endif /* BAYO3_PS5_COMPAT_H */
