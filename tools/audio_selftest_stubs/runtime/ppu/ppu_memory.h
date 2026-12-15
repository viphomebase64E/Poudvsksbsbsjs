/* Minimal ppu_memory.h stand-in for the audio self-test. */
#ifndef ARENA_AUSTUB_PPU_MEMORY_H
#define ARENA_AUSTUB_PPU_MEMORY_H
#include <stdint.h>
#include <string.h>
extern uint8_t* vm_base;
static inline uint32_t vm_read32(uint32_t addr)
{
    uint32_t v; memcpy(&v, vm_base + addr, 4); return __builtin_bswap32(v);
}
static inline uint64_t vm_read64(uint32_t addr)
{
    uint64_t v; memcpy(&v, vm_base + addr, 8); return __builtin_bswap64(v);
}
static inline void vm_write32(uint32_t addr, uint32_t val)
{
    uint32_t v = __builtin_bswap32(val); memcpy(vm_base + addr, &v, 4);
}
static inline void vm_write64(uint32_t addr, uint64_t val)
{
    uint64_t v = __builtin_bswap64(val); memcpy(vm_base + addr, &v, 8);
}
#endif
