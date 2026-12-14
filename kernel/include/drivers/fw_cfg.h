#ifndef AIOS_DRIVERS_FW_CFG_H
#define AIOS_DRIVERS_FW_CFG_H

#include <kernel/types.h>

/* Read a named QEMU x86 firmware file. NODEV means no device or no entry;
 * malformed/oversized entries are separate failures. Single shell reader. */
aios_status_t fw_cfg_read_file(const char *name, uint8_t *out, uint32_t capacity,
                              uint32_t *length);

#endif
