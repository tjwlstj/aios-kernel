#ifndef AIOS_KERNEL_CHESI_AUTO_H
#define AIOS_KERNEL_CHESI_AUTO_H
#include <kernel/types.h>

/* Both entry points run only in the single foreground shell, never in IRQ context. */
void chesi_auto_command(const char *arg, uint32_t length);
void chesi_auto_poll(void);
#endif
