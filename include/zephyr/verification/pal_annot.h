/*
 * Copyright (c) 2026 Zephyr PAL verification contributors
 * SPDX-License-Identifier: Apache-2.0
 */

/**
 * @file
 * @brief In-source proof annotations for PAL (https://github.com/FStarLang/pal)
 *
 * These macros expand to nothing in every normal build. Only the PAL
 * translator, which predefines C2PULSE, gives them a meaning. They carry a
 * prefix because the names used by PAL's own header (_out, _array, _assert...)
 * are too generic to be visible in Zephyr headers.
 */

#ifndef ZEPHYR_INCLUDE_VERIFICATION_PAL_ANNOT_H_
#define ZEPHYR_INCLUDE_VERIFICATION_PAL_ANNOT_H_

#ifdef C2PULSE
#include <pal.h>
#define PAL_INVARIANT(p)  _invariant(p)
#define PAL_ENSURES(p)    _ensures(p)
#define PAL_REQUIRES(p)   _requires(p)
#define PAL_REFINE(p)     _refine(p)
#define PAL_GHOST(s)      _ghost_stmt(s);
#define PAL_ASSERT(p)     _assert(p);
#define PAL_ARRAY         _array
#define PAL_ARRAYPTR      _arrayptr
#define PAL_PLAIN         _plain
#else
#define PAL_INVARIANT(p)
#define PAL_ENSURES(p)
#define PAL_REQUIRES(p)
#define PAL_REFINE(p)
#define PAL_GHOST(s)
#define PAL_ASSERT(p)
#define PAL_ARRAY
#define PAL_ARRAYPTR
#define PAL_PLAIN
#endif

#endif /* ZEPHYR_INCLUDE_VERIFICATION_PAL_ANNOT_H_ */
