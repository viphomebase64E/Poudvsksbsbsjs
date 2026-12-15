/* Minimal vm.h stand-in for the audio self-test: a host mmap stands in for
 * the guest address space; everything is host memory, big-endian accessors. */
#ifndef ARENA_AUSTUB_VM_H
#define ARENA_AUSTUB_VM_H
#include <stdint.h>
#include <string.h>
#define VM_AUDIO_BASE       0x58000000u
#define VM_AUDIO_SIZE       0x01000000u
#define VM_AUDIO_PORT_SIZE  0x00200000u
extern uint8_t* vm_base;
static inline int32_t vm_commit(uint32_t addr, uint32_t size) { (void)addr; (void)size; return 0; }
#endif
