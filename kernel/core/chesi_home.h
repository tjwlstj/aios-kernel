#ifndef AIOS_CORE_CHESI_HOME_H
#define AIOS_CORE_CHESI_HOME_H
#include <kernel/kernel_room_source_binding.h>

typedef struct {
    kernel_room_source_binding_record_t binding;
    uint64_t binding_generation;
    uint32_t present;
    uint32_t source_bound;
} chesi_home_t;

bool chesi_room_read_home(chesi_home_t *home);
#endif
