/* QEMU fw_cfg, x86 port-I/O read path. See QEMU specs/fw_cfg.html. */
#include <drivers/fw_cfg.h>
#include <lib/string.h>

#define FW_CFG_SELECT_PORT 0x510U
#define FW_CFG_DATA_PORT   0x511U
#define FW_CFG_DIRECTORY   0x19U
#define FW_CFG_FIRST_FILE  0x20U
#define FW_CFG_MAX_FILES   512U

static void select_item(uint16_t key) {
    __asm__ volatile ("outw %0,%1" : : "a"(key), "Nd"((uint16_t)FW_CFG_SELECT_PORT));
}

static uint8_t read_byte(void) {
    uint8_t byte;
    __asm__ volatile ("inb %1,%0" : "=a"(byte) : "Nd"((uint16_t)FW_CFG_DATA_PORT));
    return byte;
}

static uint32_t read_be(uint32_t bytes) {
    uint32_t result = 0;
    while (bytes--) result = (result << 8) | read_byte();
    return result;
}

aios_status_t fw_cfg_read_file(const char *name, uint8_t *out, uint32_t capacity,
                              uint32_t *length) {
    if (!name || !out || !length || strlen(name) >= 56U) return AIOS_ERR_INVAL;
    *length = 0;
    select_item(0);
    if (read_be(4) != 0x51454d55U) return AIOS_ERR_NODEV; /* QEMU */

    select_item(FW_CFG_DIRECTORY);
    uint32_t count = read_be(4);
    if (count > FW_CFG_MAX_FILES) return AIOS_ERR_OVERFLOW;
    uint16_t selector = 0;
    uint32_t size = 0;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t item_size = read_be(4);
        uint16_t key = (uint16_t)read_be(2);
        uint32_t reserved = read_be(2);
        char item_name[56];
        for (uint32_t j = 0; j < sizeof(item_name); j++) item_name[j] = (char)read_byte();
        if (strncmp(item_name, name, sizeof(item_name)) != 0) continue;
        if (selector || reserved || key < FW_CFG_FIRST_FILE || key >= 0x4000U)
            return AIOS_ERR_INVAL;
        if (item_size > capacity) return AIOS_ERR_OVERFLOW;
        selector = key;
        size = item_size;
    }
    if (!selector) return AIOS_ERR_NODEV;
    select_item(selector);
    for (uint32_t i = 0; i < size; i++) out[i] = read_byte();
    *length = size;
    return AIOS_OK;
}

__asm__(".section .note.GNU-stack,\"\",@progbits\n\t.previous");
