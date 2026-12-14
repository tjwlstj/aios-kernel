#ifndef AIOS_KERNEL_CHESI_ROOM_H
#define AIOS_KERNEL_CHESI_ROOM_H

#include <kernel/types.h>

/* Called only by the interactive shell. All turn state is boot-local. */
void chesi_room_show(void);
void chesi_room_command(const char *args, uint32_t length);
/* Shared UTF-8 and control filtering for turns and public archived fields. */
bool chesi_text_valid(const char *text, uint32_t length, bool multiline);

#endif
