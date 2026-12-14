/* Exercise the native foreground state machine with controlled clock edges.
 * This host harness uses the same poll path as QEMU and no firmware ports. */
#if defined(_WIN32)
/* COFF does not have the ELF object's trailing .note.GNU-stack directive. */
#define __asm__(directive)
#endif
#include "../../../kernel/core/chesi_auto.c"

const uint8_t __text_start[MIN_CHUNK] = {1, 2, 3};
const uint8_t __text_end[1] = {0};
static uint32_t emitted, time_reads, tick_reads;
static uint64_t times[3], ticks[3];
static bool healthy, bound;

uint64_t kernel_time_monotonic_ns(void) {
    uint32_t index = time_reads++;
    return times[MIN(index, 2U)];
}
uint64_t kernel_timer_irq_ticks(void) {
    uint32_t index = tick_reads++;
    return ticks[MIN(index, 2U)];
}
uint64_t kernel_time_tsc_khz(void) { return 1000000; }
uint32_t kernel_timer_irq_hz(void) { return 100; }
bool kernel_health_allows_autonomy(void) { return healthy; }
bool chesi_room_read_home(chesi_home_t *home) {
    memset(home, 0, sizeof(*home));
    return bound;
}
void serial_printf(const char *fmt UNUSED, ...) { emitted++; }
void kprintf(const char *fmt UNUSED, ...) { emitted++; }

static void last_slice(void) {
    memset(&audit, 0, sizeof(audit));
    audit.phase = VERIFY;
    audit.run = 1;
    audit.size = audit.scanned = audit.chunk = MIN_CHUNK;
    audit.crc1 = crc32_update(0, __text_start, MIN_CHUNK);
    audit.steps = 1;
    audit.step_budget = 2;
    audit.start_ns = audit.last_now_ns = 100;
    audit.tick_budget = 12000;
    learned_chunk = 1024;
    emitted = time_reads = tick_reads = 0;
    times[0] = 120; times[1] = 121; times[2] = 122;
    ticks[0] = ticks[1] = ticks[2] = 1;
    healthy = bound = true;
}

static bool failed_with(const char *reason, uint32_t processed) {
    return audit.phase == FAILED && strcmp(audit.reason, reason) == 0 &&
           audit.verified == processed && learned_chunk == 1024 && !emitted;
}

#define CHECK(condition) do { if (!(condition)) return __LINE__; } while (0)
int main(void) {
    uint64_t expiry = 100 + (uint64_t)MAX_SECONDS * 1000000000ULL;
    last_slice();
    times[2] = expiry - 1;
    chesi_auto_poll();
    CHECK(audit.phase == DONE && learned_chunk == MIN_CHUNK && !emitted);

    last_slice();
    times[2] = expiry;
    chesi_auto_poll();
    CHECK(failed_with("budget", MIN_CHUNK));

    last_slice();
    ticks[2] = audit.tick_budget;
    chesi_auto_poll();
    CHECK(failed_with("budget", MIN_CHUNK));

    last_slice();
    ticks[0] = audit.last_tick;
    times[0] = expiry;
    chesi_auto_poll();
    CHECK(failed_with("budget", 0));

    last_slice();
    times[1] = expiry;
    chesi_auto_poll();
    CHECK(failed_with("budget", 0));

    last_slice();
    times[0] = audit.last_now_ns - 1;
    chesi_auto_poll();
    CHECK(failed_with("clock", 0));

    last_slice();
    times[2] = times[1];
    chesi_auto_poll();
    CHECK(failed_with("clock", MIN_CHUNK));

    last_slice();
    audit.steps = audit.step_budget;
    chesi_auto_poll();
    CHECK(failed_with("budget", 0));

    last_slice();
    healthy = false;
    chesi_auto_poll();
    CHECK(failed_with("health", 0));

    last_slice();
    bound = false;
    chesi_auto_poll();
    CHECK(failed_with("binding", 0));

    last_slice();
    audit.crc1 ^= 1;
    chesi_auto_poll();
    CHECK(failed_with("mismatch", MIN_CHUNK));

    last_slice();
    chesi_auto_command("stop", 4);
    emitted = 0;
    chesi_auto_poll();
    CHECK(audit.phase == STOPPED && !audit.verified && !time_reads && !tick_reads && !emitted);
    return 0;
}
