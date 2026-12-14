/* Read-only owner projection, attached explicitly as a QEMU firmware file.
 * No field is installed as a room binding, a live task or an authorization. */
#include <kernel/chesi_archive.h>
#include <kernel/chesi_room.h>
#include <drivers/fw_cfg.h>
#include <drivers/serial.h>
#include <drivers/vga.h>
#include <lib/string.h>
#include <lib/crc32.h>

#define HEADER_SIZE 68U
#define CRC_SIZE     4U
#define FIELD_COUNT  5U
#define MAX_BYTES   (HEADER_SIZE + 128U + 2048U + 1024U + 2048U + 1024U + CRC_SIZE)
#define EMIT(fmt, ...) do { serial_printf(fmt, ##__VA_ARGS__); kprintf(fmt, ##__VA_ARGS__); } while (0)

static const uint32_t field_limits[FIELD_COUNT] = {128, 2048, 1024, 2048, 1024};
static const char *const field_names[FIELD_COUNT] = {
    "name", "reason", "identity_source", "next_task", "task_source"
};
/* The shell has a single reader. Clear this scratch area after each lookup. */
static uint8_t scratch[MAX_BYTES];

static uint32_t le16(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8);
}

static uint32_t le32(const uint8_t *p) {
    return le16(p) | (le16(p + 2) << 16);
}

static uint64_t le64(const uint8_t *p) {
    return le32(p) | ((uint64_t)le32(p + 4) << 32);
}

static bool uuid4(const uint8_t *bytes) {
    return (bytes[6] >> 4) == 4 && (bytes[8] & 0xc0U) == 0x80U;
}

static void uuid_text(const uint8_t *uuid, char out[37]) {
    static const char hex[] = "0123456789abcdef";
    uint32_t n = 0;
    for (uint32_t i = 0; i < 16U; i++) {
        if (i == 4 || i == 6 || i == 8 || i == 10) out[n++] = '-';
        out[n++] = hex[uuid[i] >> 4];
        out[n++] = hex[uuid[i] & 15U];
    }
    out[n] = '\0';
}

static bool archive_valid(const uint8_t *data, uint32_t size, uint32_t lengths[FIELD_COUNT]) {
    if (size < HEADER_SIZE + CRC_SIZE || size > MAX_BYTES ||
        memcmp(data, "CHESIRM1", 8) != 0 || le16(data + 8) != 1 || le16(data + 10) != 1 ||
        le32(data + 12) != size || le64(data + 16) == 0 || (data[23] & 0x80U) ||
        !uuid4(data + 24) || !uuid4(data + 40) || memcmp(data + 24, data + 40, 16) == 0 ||
        le16(data + 66) != 0 || crc32_update(0, data, size - CRC_SIZE) != le32(data + size - CRC_SIZE)) {
        return false;
    }
    uint32_t offset = HEADER_SIZE;
    for (uint32_t i = 0; i < FIELD_COUNT; i++) {
        uint32_t length = le16(data + 56 + 2 * i);
        if (length > field_limits[i] || length > size - CRC_SIZE - offset) return false;
        if (length && !chesi_text_valid((const char *)(data + offset), length, true)) return false;
        lengths[i] = length;
        offset += length;
    }
    return offset == size - CRC_SIZE &&
           ((lengths[0] == 0) == (lengths[1] == 0)) &&
           ((lengths[1] == 0) == (lengths[2] == 0)) &&
           ((lengths[3] == 0) == (lengths[4] == 0));
}

static void print_field(uint32_t index, const uint8_t *data, uint32_t length) {
    EMIT("[CHESI] field name=%s bytes=%u text=", field_names[index], (uint64_t)length);
    for (uint32_t i = 0; i < length; i++) {
        char c = (char)data[i];
        if (c == '\\' || c == '\n' || c == '\t') {
            serial_putchar('\\');
            console_putchar('\\');
            if (c == '\n') c = 'n';
            else if (c == '\t') c = 't';
        }
        serial_putchar(c);
        console_putchar(c);
    }
    serial_write("\n");
    console_newline();
}

void chesi_archive_show(void) {
    uint32_t size = 0;
    uint32_t lengths[FIELD_COUNT] = {0};
    aios_status_t status = fw_cfg_read_file("opt/chesi/room-v1", scratch, sizeof(scratch), &size);
    if (status == AIOS_ERR_NODEV) {
        EMIT("[CHESI] recall status=absent\n");
    } else if (status != AIOS_OK || !archive_valid(scratch, size, lengths)) {
        EMIT("[CHESI] recall status=invalid\n");
    } else {
        char room[37], persona[37];
        uuid_text(scratch + 24, room);
        uuid_text(scratch + 40, persona);
        EMIT("[CHESI] recall status=archived source=owner-snapshot access=read-only authority=none "
             "room=%s persona=%s revision=%u\n", room, persona, le64(scratch + 16));
        uint32_t offset = HEADER_SIZE;
        for (uint32_t i = 0; i < FIELD_COUNT; i++) {
            print_field(i, scratch + offset, lengths[i]);
            offset += lengths[i];
        }
        EMIT("[CHESI] recall end\n");
    }
    memset(scratch, 0, sizeof(scratch));
}

__asm__(".section .note.GNU-stack,\"\",@progbits\n\t.previous");
