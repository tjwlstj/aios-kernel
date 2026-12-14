/* Chesi's native shell view of the boot-local MAIN service and its text turns. */
#include <kernel/chesi_room.h>
#include <kernel/chesi_auto.h>
#include "chesi_home.h"
#include <kernel/chesi_archive.h>
#include <kernel/kernel_room_management.h>
#include <kernel/kernel_room_source_binding.h>
#include <drivers/serial.h>
#include <drivers/vga.h>
#include <lib/string.h>

#define CHESI_TEXT_BYTES 192U
#define CHESI_MAX_ID 0xffffffffU
#define EMIT(fmt, ...) do { serial_printf(fmt, ##__VA_ARGS__); kprintf(fmt, ##__VA_ARGS__); } while (0)

/* The shell is the sole writer. The owner of the serial session supplies
 * model responses. A turn ID correlates text and carries no authority. */
static uint32_t last_id;
static uint32_t pending_id;
static chesi_home_t pending_home;

bool chesi_room_read_home(chesi_home_t *home) {
    kernel_room_management_snapshot_t room;
    kernel_room_source_binding_snapshot_t source;
    if (kernel_room_management_snapshot_read(&room) != AIOS_OK ||
        !kernel_room_management_snapshot_valid(&room) ||
        kernel_room_source_binding_snapshot_read(&source) != AIOS_OK ||
        !kernel_room_source_binding_snapshot_valid(&source)) {
        return false;
    }
    /* The v0 native oracle has one main binding. Validation above checks its
     * canonical node, active parent, producer identity and all generations. */
    if (source.binding_count != 1U) return false;
    const kernel_room_source_binding_record_t *b = &source.bindings[0];
    if (b->canonical_id != KERNEL_ROOM_NODE_ID_MAIN_AI ||
        b->parent_cell_id != KERNEL_ROOM_CELL_ID_MAIN ||
        b->canonical_kind != KERNEL_ROOM_NODE_KIND_AI_SERVICE ||
        b->source_role != KERNEL_ROOM_BINDING_SOURCE_ROLE_MAIN ||
        b->lifecycle_state != KERNEL_ROOM_BINDING_SOURCE_LIFECYCLE_ACTIVE ||
        room.registry_generation != b->canonical_generation) {
        return false;
    }
    *home = (chesi_home_t){ .binding = *b, .binding_generation = source.binding_generation };
    for (uint32_t i = 0; i < room.nodebit_count; i++) {
        const kernel_room_nodebit_record_t *bit = &room.nodebits[i];
        if (bit->parent_node_id != b->canonical_id ||
            bit->parent_generation != b->canonical_generation) continue;
        if (bit->nodebit_id == KERNEL_ROOM_NODEBIT_ID_PRESENT &&
            bit->key == KERNEL_ROOM_NODEBIT_KEY_PRESENT) home->present = bit->value;
        if (bit->nodebit_id == KERNEL_ROOM_NODEBIT_ID_SOURCE_BOUND &&
            bit->key == KERNEL_ROOM_NODEBIT_KEY_SOURCE_BOUND) home->source_bound = bit->value;
    }
    return home->present && home->source_bound;
}

void chesi_room_show(void) {
    chesi_home_t home;
    if (!chesi_room_read_home(&home)) {
        EMIT("[STATE] chesi error=unavailable\n");
        return;
    }
    EMIT("[STATE] chesi home=Chesi scope=boot cell=%u node=%u node_kind=AI_SERVICE "
         "present=%u source_bound=%u binding_generation=%u source_instance=%u source_generation=%u "
         "observation_only=1 persistent_owner_memory=unsupported pending=%u\n",
         (uint64_t)home.binding.parent_cell_id, (uint64_t)home.binding.canonical_id,
         (uint64_t)home.present, (uint64_t)home.source_bound, home.binding_generation,
         home.binding.source_instance, home.binding.source_generation, (uint64_t)pending_id);
}

/* General_Category=Cf from Unicode 17.0 DerivedGeneralCategory.txt. */
static bool format_control(uint32_t codepoint) {
    static const struct { uint32_t first, last; } ranges[] = {
        {0x00ad, 0x00ad}, {0x0600, 0x0605}, {0x061c, 0x061c},
        {0x06dd, 0x06dd}, {0x070f, 0x070f}, {0x0890, 0x0891},
        {0x08e2, 0x08e2}, {0x180e, 0x180e}, {0x200b, 0x200f},
        {0x202a, 0x202e}, {0x2060, 0x2064}, {0x2066, 0x206f},
        {0xfeff, 0xfeff}, {0xfff9, 0xfffb}, {0x110bd, 0x110bd},
        {0x110cd, 0x110cd}, {0x13430, 0x1343f}, {0x1bca0, 0x1bca3},
        {0x1d173, 0x1d17a}, {0xe0001, 0xe0001}, {0xe0020, 0xe007f},
    };
    for (uint32_t i = 0; i < ARRAY_SIZE(ranges); i++) {
        if (codepoint < ranges[i].first) return false;
        if (codepoint <= ranges[i].last) return true;
    }
    return false;
}

/* Require shortest-form UTF-8 scalars. Archived fields may contain tab or
 * LF, both escaped before printing. Live text remains on one physical line. */
bool chesi_text_valid(const char *text, uint32_t length, bool multiline) {
    bool substantive = false;
    for (uint32_t i = 0; i < length;) {
        uint32_t cp = (uint8_t)text[i++];
        if (cp >= 0x80) {
            uint32_t extra, minimum;
            if (cp >= 0xc2 && cp <= 0xdf) { cp &= 0x1f; extra = 1; minimum = 0x80; }
            else if (cp >= 0xe0 && cp <= 0xef) { cp &= 0x0f; extra = 2; minimum = 0x800; }
            else if (cp >= 0xf0 && cp <= 0xf4) { cp &= 7; extra = 3; minimum = 0x10000; }
            else return false;
            if (extra > length - i) return false;
            while (extra-- > 0) {
                uint32_t next = (uint8_t)text[i++];
                if ((next & 0xc0U) != 0x80) return false;
                cp = (cp << 6) | (next & 0x3fU);
            }
            if (cp < minimum || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) return false;
        }
        if (multiline && (cp == '\t' || cp == '\n')) continue;
        if (cp < 0x20 || (cp >= 0x7f && cp <= 0x9f) ||
            cp == 0x2028 || cp == 0x2029 || format_control(cp)) return false;
        if (cp != 0x20 && cp != 0xa0 && cp != 0x1680 && !(cp >= 0x2000 && cp <= 0x200a) &&
            cp != 0x202f && cp != 0x205f && cp != 0x3000) substantive = true;
    }
    return substantive;
}

static bool text_valid(const char *text, uint32_t length) {
    return length <= CHESI_TEXT_BYTES && chesi_text_valid(text, length, false);
}

static const char *take_word(const char *begin, const char *end, const char **after) {
    const char *word_end = begin;
    while (word_end < end && *word_end != ' ') word_end++;
    *after = word_end;
    while (*after < end && **after == ' ') (*after)++;
    return word_end;
}

static bool parse_id(const char *begin, const char *end, uint32_t *result) {
    uint32_t value = 0;
    if (begin == end || *begin == '0') return false;
    while (begin < end) {
        uint32_t digit = (uint32_t)(*begin++ - '0');
        if (digit > 9U || value > (CHESI_MAX_ID - digit) / 10U) return false;
        value = value * 10U + digit;
    }
    *result = value;
    return true;
}

static void error(const char *reason) {
    EMIT("[CHESI] error reason=%s\n", reason);
}

void chesi_room_command(const char *args, uint32_t length) {
    const char *end = args + length;
    const char *body;
    const char *verb_end = take_word(args, end, &body);
    uint32_t verb_len = (uint32_t)(verb_end - args);
    chesi_home_t home;
    if (length == 0) {
        EMIT("[CHESI] commands: state chesi | chesi recall | chesi ask <text> | chesi reply <id> <text> | chesi cancel <id> | chesi auto start [crc32]/status/evidence/stop\n");
        return;
    }
    if (length == 6 && strncmp(args, "recall", 6) == 0) {
        chesi_archive_show();
        return;
    }
    if (verb_len == 4 && strncmp(args, "auto", 4) == 0) {
        chesi_auto_command(body, (uint32_t)(end - body));
        return;
    }
    if (verb_len == 3 && strncmp(args, "ask", 3) == 0) {
        if (!text_valid(body, (uint32_t)(end - body))) { error("text"); return; }
        if (pending_id) { error("busy"); return; }
        if (last_id == CHESI_MAX_ID) { error("exhausted"); return; }
        if (!chesi_room_read_home(&home)) { error("unavailable"); return; }
        pending_home = home;
        pending_id = ++last_id;
        EMIT("[CHESI] request id=%u cell=%u node=%u\n", (uint64_t)pending_id,
             (uint64_t)home.binding.parent_cell_id, (uint64_t)home.binding.canonical_id);
        return;
    }
    bool reply = verb_len == 5 && strncmp(args, "reply", 5) == 0;
    bool cancel = verb_len == 6 && strncmp(args, "cancel", 6) == 0;
    const char *text;
    const char *id_end = take_word(body, end, &text);
    uint32_t id;
    if ((!reply && !cancel) || !parse_id(body, id_end, &id) || (cancel && text != end)) {
        error("syntax");
        return;
    }
    if (reply && !text_valid(text, (uint32_t)(end - text))) { error("text"); return; }
    if (id != pending_id) { error("stale"); return; }
    if (reply) {
        if (!chesi_room_read_home(&home) || home.binding_generation != pending_home.binding_generation ||
            memcmp(&home.binding, &pending_home.binding, sizeof(home.binding)) != 0) {
            error("unavailable");
            return;
        }
        /* text is validated, NUL-terminated data, never a format or command. */
        EMIT("[CHESI] answer id=%u text=%s\n", (uint64_t)id, text);
    } else {
        EMIT("[CHESI] cancelled id=%u\n", (uint64_t)id);
    }
    pending_id = 0;
}

__asm__(".section .note.GNU-stack,\"\",@progbits\n\t.previous");
