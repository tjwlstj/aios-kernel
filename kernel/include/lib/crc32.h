#ifndef AIOS_LIB_CRC32_H
#define AIOS_LIB_CRC32_H
#include <kernel/types.h>

/* IEEE CRC-32, with the same incremental convention as zlib.crc32.
 * Passing zero starts a stream. Volatile reads also support live memory audits. */
static inline uint32_t crc32_update(uint32_t previous, const volatile uint8_t *bytes, uint32_t size) {
    uint32_t crc = ~previous;
    for (uint32_t i = 0; i < size; i++) {
        crc ^= bytes[i];
        for (uint32_t bit = 0; bit < 8; bit++)
            crc = (crc >> 1) ^ ((crc & 1U) ? 0xedb88320U : 0U);
    }
    return ~crc;
}
#endif
