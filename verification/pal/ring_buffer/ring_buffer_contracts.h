/*
 * Copyright (c) 2026 Zephyr PAL verification contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Contracts for include/zephyr/sys/ring_buffer.h. Included by that header, and
 * only under PAL, between the structure and the inline functions: a contract
 * that follows the definition is silently ignored.
 */
#define RB_WF(rb) ((rb)->size > 0 && (rb)->size <= 32767 && (rb)->read_idx < 2 * (rb)->size && (rb)->write_idx < 2 * (rb)->size)
static ALWAYS_INLINE ring_buf_idx_t rb_load_acquire(const ring_buf_idx_t *p) _ensures(return == *p);
static ALWAYS_INLINE ring_buf_idx_t rb_load_relaxed(const ring_buf_idx_t *p) _ensures(return == *p);
static ALWAYS_INLINE ring_buf_idx_t rb_idx_advance(size_t value, ring_buf_size_t size)
	_requires(size > 0 && size <= 32767 && value < 4 * (size_t)size)
	_ensures(return == (value >= 2 * (size_t)size ? value - 2 * (size_t)size : value));
static inline uint32_t ring_buf_size_get(const struct ring_buf *rb)
	_requires(RB_WF(rb))
	_ensures(return == (rb->write_idx >= rb->read_idx ? rb->write_idx - rb->read_idx : rb->write_idx + 2 * rb->size - rb->read_idx));
