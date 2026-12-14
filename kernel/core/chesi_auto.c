/* Bounded, owner-started native text integrity work. One foreground shell
 * owns all state. An IRQ wakes the shell but never runs the operation. */
#include <kernel/chesi_auto.h>
#include <kernel/health.h>
#include <kernel/time.h>
#include <drivers/serial.h>
#include <drivers/vga.h>
#include <lib/crc32.h>
#include <lib/string.h>
#include "chesi_home.h"

#define MIN_CHUNK 256U
#define MAX_CHUNK 4096U
#define MAX_TEXT_BYTES (1024U * 1024U)
#define TARGET_NS 200000ULL
#define MAX_SECONDS 120U
#define EMIT(fmt, ...) do { serial_printf(fmt, ##__VA_ARGS__); kprintf(fmt, ##__VA_ARGS__); } while (0)

extern const uint8_t __text_start[], __text_end[];

typedef enum { IDLE, SCAN, VERIFY, DONE, STOPPED, FAILED, PHASE_COUNT } audit_phase_t;
static const char *const phase_names[] = {"idle", "scan", "verify", "done", "stopped", "failed"};
AIOS_STATIC_ASSERT(ARRAY_SIZE(phase_names) == PHASE_COUNT, "audit status names");

/* Only a completed, verified run can publish this boot-local calibration. */
static uint32_t learned_chunk;
static struct {
    audit_phase_t phase;
    const char *reason;
    chesi_home_t home;
    uint32_t run, size, scanned, verified, steps, step_budget;
    uint32_t initial_chunk, chunk, adjustments, last_bytes;
    uint32_t crc1, crc2, reference;
    bool has_reference;
    uint64_t start_tick, last_tick, tick_budget, start_ns, last_now_ns, last_ns;
    struct {
        uint32_t step, before, after, next_bytes;
        uint64_t elapsed_ns;
    } first_change;
} audit;

static bool running(void) { return audit.phase == SCAN || audit.phase == VERIFY; }

static void fail(const char *reason) {
    audit.phase = FAILED;
    audit.reason = reason;
}

static bool within_deadline(uint64_t tick, uint64_t now_ns) {
    if (!now_ns || now_ns < audit.last_now_ns) { fail("clock"); return false; }
    audit.last_now_ns = now_ns;
    if (tick - audit.start_tick >= audit.tick_budget ||
        now_ns - audit.start_ns >= (uint64_t)MAX_SECONDS * 1000000000ULL) {
        fail("budget");
        return false;
    }
    return true;
}

static void start(bool has_reference, uint32_t reference) {
    uintptr_t begin = (uintptr_t)__text_start;
    uintptr_t end = (uintptr_t)__text_end;
    uint32_t hz = kernel_timer_irq_hz();
    chesi_home_t home;
    if (running()) { EMIT("[CHESI] auto error reason=busy\n"); return; }
    if (audit.run == 0xffffffffU) { EMIT("[CHESI] auto error reason=exhausted\n"); return; }
    if (end <= begin || end - begin > MAX_TEXT_BYTES || !hz || !kernel_time_tsc_khz() ||
        !kernel_health_allows_autonomy() || !chesi_room_read_home(&home)) {
        EMIT("[CHESI] auto error reason=unavailable\n");
        return;
    }
    uint64_t now_ns = kernel_time_monotonic_ns();
    if (!now_ns) { EMIT("[CHESI] auto error reason=unavailable\n"); return; }
    uint32_t id = audit.run + 1U;
    memset(&audit, 0, sizeof(audit));
    audit.phase = SCAN;
    audit.reason = "none";
    audit.home = home;
    audit.run = id;
    audit.size = (uint32_t)(end - begin);
    audit.step_budget = 2U * ((audit.size + MIN_CHUNK - 1U) / MIN_CHUNK);
    audit.initial_chunk = learned_chunk ? learned_chunk : MIN_CHUNK;
    audit.chunk = audit.initial_chunk;
    audit.has_reference = has_reference;
    audit.reference = reference;
    audit.start_tick = audit.last_tick = kernel_timer_irq_ticks();
    audit.start_ns = audit.last_now_ns = now_ns;
    audit.tick_budget = (uint64_t)hz * MAX_SECONDS;
    EMIT("[CHESI] auto started run=%u\n", (uint64_t)id);
}

static void observe_slice(uint32_t used, uint64_t elapsed) {
    audit.last_bytes = used;
    audit.last_ns = elapsed;
    if (audit.first_change.step && audit.steps == audit.first_change.step + 1U)
        audit.first_change.next_bytes = used;
    /* A final short tail is not representative of the selected chunk size. */
    if (used != audit.chunk) return;
    uint32_t before = audit.chunk;
    if (elapsed < TARGET_NS / 2U && before < MAX_CHUNK) audit.chunk = before * 2U;
    if (elapsed > TARGET_NS && before > MIN_CHUNK) audit.chunk = before / 2U;
    if (audit.chunk != before) {
        audit.adjustments++;
        if (!audit.first_change.step) {
            audit.first_change.step = audit.steps;
            audit.first_change.before = before;
            audit.first_change.after = audit.chunk;
            audit.first_change.elapsed_ns = elapsed;
        }
    }
}

void chesi_auto_poll(void) {
    if (!running()) return;
    uint64_t tick = kernel_timer_irq_ticks();
    if (!within_deadline(tick, kernel_time_monotonic_ns())) return;
    if (tick == audit.last_tick) return;
    audit.last_tick = tick;
    if (audit.steps >= audit.step_budget) { fail("budget"); return; }
    if (!kernel_health_allows_autonomy()) { fail("health"); return; }
    chesi_home_t current;
    if (!chesi_room_read_home(&current) || current.binding_generation != audit.home.binding_generation ||
        memcmp(&current.binding, &audit.home.binding, sizeof(current.binding)) != 0) {
        fail("binding"); return;
    }
    uint32_t *progress = audit.phase == SCAN ? &audit.scanned : &audit.verified;
    uint32_t *checksum = audit.phase == SCAN ? &audit.crc1 : &audit.crc2;
    uint32_t amount = MIN(audit.size - *progress, audit.chunk);
    uint64_t begin_ns = kernel_time_monotonic_ns();
    if (!within_deadline(kernel_timer_irq_ticks(), begin_ns)) return;
    *checksum = crc32_update(*checksum, __text_start + *progress, amount);
    uint64_t end_ns = kernel_time_monotonic_ns();
    *progress += amount;
    audit.steps++;
    if (end_ns <= begin_ns) { fail("clock"); return; }
    if (!within_deadline(kernel_timer_irq_ticks(), end_ns)) return;
    observe_slice(amount, end_ns - begin_ns);
    if (*progress != audit.size) return;
    if (audit.phase == SCAN) { audit.phase = VERIFY; return; }
    if (audit.crc1 != audit.crc2) { fail("mismatch"); return; }
    if (audit.has_reference && audit.reference != audit.crc1) { fail("reference"); return; }
    learned_chunk = audit.chunk;
    audit.phase = DONE;
    audit.reason = "verified";
}

static void show(void) {
    EMIT("[CHESI] auto state=%s run=%u reason=%s target=kernel-text bytes=%u scan=%u verify=%u "
         "steps=%u step_budget=%u initial_chunk=%u next_chunk=%u learned_chunk=%u adjustments=%u "
         "last_bytes=%u last_ns=%u target_ns=%u crc1=%u crc2=%u\n",
         phase_names[audit.phase], (uint64_t)audit.run, audit.reason ? audit.reason : "none",
         (uint64_t)audit.size, (uint64_t)audit.scanned, (uint64_t)audit.verified, (uint64_t)audit.steps,
         (uint64_t)audit.step_budget, (uint64_t)audit.initial_chunk, (uint64_t)audit.chunk,
         (uint64_t)learned_chunk, (uint64_t)audit.adjustments, (uint64_t)audit.last_bytes,
         audit.last_ns, TARGET_NS, (uint64_t)audit.crc1, (uint64_t)audit.crc2);
}

static bool parse_reference(const char *s, uint32_t n, uint32_t *out) {
    if (!n || (n > 1U && s[0] == '0')) return false;
    uint32_t value = 0;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t digit = (uint32_t)(s[i] - '0');
        if (digit > 9U || value > (0xffffffffU - digit) / 10U) return false;
        value = value * 10U + digit;
    }
    *out = value;
    return true;
}

void chesi_auto_command(const char *arg, uint32_t length) {
    if (length == 6 && strncmp(arg, "status", 6) == 0) { show(); return; }
    if (length == 5 && strncmp(arg, "start", 5) == 0) { start(false, 0); return; }
    if (length > 6 && strncmp(arg, "start ", 6) == 0) {
        uint32_t reference;
        if (parse_reference(arg + 6, length - 6, &reference)) { start(true, reference); return; }
    }
    if (length == 4 && strncmp(arg, "stop", 4) == 0) {
        if (!running()) { EMIT("[CHESI] auto error reason=inactive\n"); return; }
        audit.phase = STOPPED;
        audit.reason = "owner-stop";
        EMIT("[CHESI] auto stopped run=%u\n", (uint64_t)audit.run);
        return;
    }
    if (length == 8 && strncmp(arg, "evidence", 8) == 0) {
        EMIT("[CHESI] auto evidence run=%u step=%u before=%u elapsed_ns=%u after=%u next_bytes=%u "
             "has_reference=%u reference=%u\n",
             (uint64_t)audit.run, (uint64_t)audit.first_change.step, (uint64_t)audit.first_change.before,
             audit.first_change.elapsed_ns, (uint64_t)audit.first_change.after,
             (uint64_t)audit.first_change.next_bytes, (uint64_t)audit.has_reference, (uint64_t)audit.reference);
        return;
    }
    EMIT("[CHESI] auto error reason=syntax\n");
}

__asm__(".section .note.GNU-stack,\"\",@progbits\n\t.previous");
