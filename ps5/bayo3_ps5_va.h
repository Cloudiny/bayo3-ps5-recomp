/*
 * bayo3-ps5-recomp — PS5 FW 13.59 39-bit Guest Virtual Address Map (Title ID: PPSA99204)
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * PS5 sceKernelReserveVirtualRange rejects contiguous reservations > 16 GiB (0x80ff0101),
 * and OS/RADV occupy [2 GiB, 64 GiB) and [80 GiB, 144 GiB).
 * All Bayonetta 3 guest regions are placed inside the verified PS5 W3 window [144 GiB, 256 GiB),
 * strictly within Horizon's 39-bit application space (< 0x80_0000_0000) and <= 16 GiB per region.
 */
#ifndef BAYO3_PS5_VA_H
#define BAYO3_PS5_VA_H

#include <stdint.h>

/* 512 MiB shared module window: main (+0), subsdk0 (+0x0800_0000), sdk (+0x1000_0000) */
#define BAYO3_PS5_NX_BASE       0x0000002400000000ULL  /* 144 GiB */
#define BAYO3_PS5_MODULE_SIZE   0x0000000020000000ULL  /* 512 MiB */

/* 6 GiB Horizon guest heap */
#define BAYO3_PS5_HEAP_BASE     0x0000002500000000ULL  /* 148 GiB */
#define BAYO3_PS5_HEAP_SIZE     0x0000000180000000ULL  /* 6 GiB */

/* 16 GiB Horizon alias region (exact PS5 single-reservation limit) */
#define BAYO3_PS5_ALIAS_BASE    0x0000002800000000ULL  /* 160 GiB */
#define BAYO3_PS5_ALIAS_SIZE    0x0000000400000000ULL  /* 16 GiB */

/* 4 GiB Horizon thread stack region */
#define BAYO3_PS5_STACK_BASE    0x0000002C00000000ULL  /* 176 GiB */
#define BAYO3_PS5_STACK_SIZE    0x0000000100000000ULL  /* 4 GiB */

/* 4 GiB Horizon kernel/TLS region */
#define BAYO3_PS5_KERNEL_BASE   0x0000002E00000000ULL  /* 184 GiB */
#define BAYO3_PS5_KERNEL_SIZE   0x0000000100000000ULL  /* 4 GiB */

/* 1 MiB HLE thunk address namespace (never mapped) */
#define BAYO3_PS5_THUNK_BASE    0x0000002F80000000ULL  /* 190 GiB */
#define BAYO3_PS5_THUNK_SIZE    0x0000000000100000ULL  /* 1 MiB */

/* PS5 single sceKernelReserveVirtualRange hard ceiling */
#define BAYO3_PS5_MAX_RESERVE_CHUNK 0x0000000400000000ULL /* 16 GiB */

#endif /* BAYO3_PS5_VA_H */
