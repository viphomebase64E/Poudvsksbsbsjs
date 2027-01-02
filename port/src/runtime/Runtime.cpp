#include "runtime/Runtime.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

namespace port {

namespace {

std::string hex(uint64_t v) {
    char b[32];
    std::snprintf(b, sizeof b, "0x%llX", static_cast<unsigned long long>(v));
    return b;
}

// Test-harness syscalls (0x100+) shared with the synthetic fixture.
void scWrite64(PpuState& s) {
    // r3 = guest address, r4 = value
    s.mem->w64(s.gpr[3], s.gpr[4]);
}

void scHalt(PpuState& s) {
    // r3 = exit code
    s.rt->halt(static_cast<int>(s.gpr[3]));
}

// ---- shared LV2 helpers ----------------------------------------------------

void scOk(PpuState& s) { s.gpr[3] = 0; }
void scRet1(PpuState& s) { s.gpr[3] = 1; }
void scCreate(PpuState& s) {
    // Most LV2 create calls take an out pointer in r3. Return id 1.
    if (s.gpr[3]) s.mem->w32(s.gpr[3], 1);
    s.gpr[3] = 0;
}
void scCreateU64(PpuState& s) {
    if (s.gpr[3]) s.mem->w64(s.gpr[3], 1);
    s.gpr[3] = 0;
}
void scGetSdkVersion(PpuState& s) {
    if (s.gpr[3]) s.mem->w32(s.gpr[3], 0x360000);
    s.gpr[3] = 0;
}
void scThreadExit(PpuState& s) { s.rt->exitCurrentThread(static_cast<int>(s.gpr[3] & 0xFFFFFFFF)); }
void scThreadYield(PpuState& s) { s.rt->yieldThread(); s.gpr[3] = 0; }
void scTimerUsleep(PpuState& s) {
    const uint64_t usec = s.gpr[3] & 0xFFFFFFFFu;
    if (usec == 0) s.rt->yieldThread(); else s.rt->sleepThread(usec);
    s.gpr[3] = 0;
}
void scTimerSleep(PpuState& s) {
    const uint64_t sec = s.gpr[3] & 0xFFFFFFFFu;
    s.rt->sleepThread(sec * 1000000ull);
    s.gpr[3] = 0;
}
void scThreadJoin(PpuState& s) {
    s.rt->joinThread(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4]);
    s.gpr[3] = 0;
}
void scThreadDetach(PpuState& s) {
    s.rt->detachThread(s.gpr[3] & 0xFFFFFFFFu);
    s.gpr[3] = 0;
}
void scTtyWrite(PpuState& s) {
    // (u32 channel, const char* buf, u32 len, u32* written)
    const uint64_t buf = s.gpr[4];
    const uint32_t len = static_cast<uint32_t>(s.gpr[5]);
    std::string text;
    for (uint32_t i = 0; i < len && i < 4096; i++) {
        if (buf + i >= s.mem->size()) break;
        text.push_back(static_cast<char>(s.mem->r8(buf + i)));
    }
    if (!text.empty()) {
        std::string line = "tty: " + text;
        while (!line.empty() && (line.back() == '\n' || line.back() == '\r')) line.pop_back();
        s.rt->log(line);
    }
    if (s.gpr[6]) s.mem->w32(s.gpr[6], len);
    s.gpr[3] = 0;
}
void scThreadGetJoinState(PpuState& s) {
    if (s.gpr[3]) s.mem->w32(s.gpr[3], 0);
    s.gpr[3] = 0;
}
void scSpuThreadReadLs(PpuState& s) {
    // sys_spu_thread_read_ls(u32 thread, u32 ls_addr, void* value, u32 size)
    const uint64_t dst = s.gpr[5];
    const uint32_t size = static_cast<uint32_t>(s.gpr[6]);
    if (dst != 0 && size > 0 && size <= (1u << 20) && dst + size <= s.mem->size()) {
        for (uint32_t i = 0; i < size; i++) s.mem->w8(dst + i, 0);
    }
    s.gpr[3] = 0;
}

void scSpuThreadGetExitStatus(PpuState& s) {
    // sys_spu_thread_get_exit_status(u32 thread, s32* status)
    if (s.gpr[4]) s.mem->w32(s.gpr[4], 0);
    s.gpr[3] = 0;
}
void scEventQueueCreate(PpuState& s) {
    // (u32* eq_id, attr, u64 ipc_key, u32 size, u32 depth)
    const uint64_t id = s.rt->createEventQueue(static_cast<uint32_t>(s.gpr[6] & 0xFFFFFFFFu),
                                               static_cast<uint32_t>(s.gpr[7] & 0xFFFFFFFFu));
    if (s.gpr[3]) s.mem->w32(s.gpr[3], static_cast<uint32_t>(id));
    s.gpr[3] = 0;
}
void scEventQueueDestroy(PpuState& s) { s.rt->destroyEventQueue(s.gpr[3] & 0xFFFFFFFFu); s.gpr[3] = 0; }
void scEventQueueReceive(PpuState& s) {
    s.gpr[3] = s.rt->eventQueueReceive(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4], s.gpr[5]);
}
void scEventQueueTryReceive(PpuState& s) {
    s.rt->eventQueueTryReceive(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4], s.gpr[5] & 0xFFFFFFFFu, s.gpr[6]);
    s.gpr[3] = 0;
}
void scEventQueueDrain(PpuState& s) {
    s.rt->drainEventQueue(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4]);
    s.gpr[3] = 0;
}
void scEventPortCreate(PpuState& s) {
    const uint64_t id = s.rt->createEventPort();
    if (s.gpr[3]) s.mem->w32(s.gpr[3], static_cast<uint32_t>(id));
    s.gpr[3] = 0;
}
void scEventPortConnectLocal(PpuState& s) {
    s.rt->eventPortConnectLocal(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4] & 0xFFFFFFFFu);
    s.gpr[3] = 0;
}
void scEventPortSend(PpuState& s) {
    s.rt->eventPortSend(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4], s.gpr[5], s.gpr[6]);
    s.gpr[3] = 0;
}
void scEventFlagCreate(PpuState& s) {
    // (u32* id, attr, u64 init)
    const uint64_t id = s.rt->createEventFlag(s.gpr[5]);
    if (s.gpr[3]) s.mem->w32(s.gpr[3], static_cast<uint32_t>(id));
    s.gpr[3] = 0;
}
void scEventFlagWait(PpuState& s) {
    // (u32 id, u64 bitpattern, u32 mode, u64 timeout, u32* result)
    s.gpr[3] = s.rt->eventFlagWait(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4], s.gpr[5] & 0xFFFFFFFFu, s.gpr[6], s.gpr[7]);
}
void scEventFlagTryWait(PpuState& s) {
    // (u32 id, u64 bitpattern, u32 mode, u32* result)
    s.rt->eventFlagTryWait(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4], static_cast<uint32_t>(s.gpr[5] & 0xFFFFFFFFu), s.gpr[6]);
    s.gpr[3] = 0;
}
void scEventFlagSet(PpuState& s) { s.rt->eventFlagSet(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4]); s.gpr[3] = 0; }
void scEventFlagClear(PpuState& s) { s.rt->eventFlagClear(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4]); s.gpr[3] = 0; }
void scEventFlagGet(PpuState& s) { s.rt->eventFlagGet(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4]); s.gpr[3] = 0; }
void scSemaphoreCreate(PpuState& s) {
    // (u32* id, attr, u32 initial, u32 max)
    const uint64_t id = s.rt->createSemaphore(static_cast<uint32_t>(s.gpr[5] & 0xFFFFFFFFu),
                                              static_cast<uint32_t>(s.gpr[6] & 0xFFFFFFFFu));
    if (s.gpr[3]) s.mem->w32(s.gpr[3], static_cast<uint32_t>(id));
    s.gpr[3] = 0;
}
void scSemaphoreWait(PpuState& s) { s.gpr[3] = s.rt->semaphoreWait(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4], s.gpr[5]); }
void scSemaphorePost(PpuState& s) {
    s.rt->semaphorePost(s.gpr[3] & 0xFFFFFFFFu, static_cast<uint32_t>(s.gpr[4] & 0xFFFFFFFFu));
    s.gpr[3] = 0;
}
void scMutexCreate(PpuState& s) {
    // (u32* id, attr, u32 initial)
    const uint64_t id = s.rt->createMutex(static_cast<uint32_t>(s.gpr[5] & 0xFFFFFFFFu), true);
    if (s.gpr[3]) s.mem->w32(s.gpr[3], static_cast<uint32_t>(id));
    s.gpr[3] = 0;
}
void scMutexLock(PpuState& s) { s.gpr[3] = s.rt->mutexLock(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4]); }
void scMutexUnlock(PpuState& s) { s.rt->mutexUnlock(s.gpr[3] & 0xFFFFFFFFu); s.gpr[3] = 0; }
void scCondCreate(PpuState& s) {
    // (u32* id, u32 mutex_id, attr)
    const uint64_t id = s.rt->createCond();
    if (s.gpr[3]) s.mem->w32(s.gpr[3], static_cast<uint32_t>(id));
    s.gpr[3] = 0;
}
void scCondWait(PpuState& s) {
    s.gpr[3] = s.rt->condWait(s.gpr[3] & 0xFFFFFFFFu, s.gpr[4] & 0xFFFFFFFFu, s.gpr[5]);
}
void scCondSignal(PpuState& s) { s.rt->condSignal(s.gpr[3] & 0xFFFFFFFFu, false); s.gpr[3] = 0; }
void scCondSignalAll(PpuState& s) { s.rt->condSignal(s.gpr[3] & 0xFFFFFFFFu, true); s.gpr[3] = 0; }

void scThreadGetPriority(PpuState& s) {
    // (u32 thread_id, s32* prio)
    if (s.gpr[4]) s.mem->w32(s.gpr[4], static_cast<uint32_t>(s.rt->threadPriority(s.gpr[3] & 0xFFFFFFFFu)));
    s.gpr[3] = 0;
}
void scTimeGetCurrentTime(PpuState& s) {
    // (u64* sec, u64* nsec)
    const uint64_t usec = s.rt->ticks();
    if (s.gpr[3]) s.mem->w64(s.gpr[3], usec / 1000000);
    if (s.gpr[4]) s.mem->w64(s.gpr[4], (usec % 1000000) * 1000);
    s.gpr[3] = 0;
}
void scTimeGetRtc(PpuState& s) { s.gpr[3] = s.rt->ticks(); }
void scTimeGetTimezone(PpuState& s) {
    // (u32* timezone, u32* summertime)
    if (s.gpr[3]) s.mem->w32(s.gpr[3], 0);
    if (s.gpr[4]) s.mem->w32(s.gpr[4], 0);
    s.gpr[3] = 0;
}
void scTimeGetTimebaseFrequency(PpuState& s) { s.gpr[3] = 79800000; }
void scMemoryGetUserMemorySize(PpuState& s) {
    // r3 = sys_memory_info_t* {u64 total_user_memory, u64 available_user_memory}
    if (s.gpr[3]) {
        s.mem->w64(s.gpr[3], 0x8000000ull);
        s.mem->w64(s.gpr[3] + 8, 0x4000000ull);
    }
    s.gpr[3] = 0;
}
void scMemoryAllocate(PpuState& s) {
    // sys_memory_allocate(u64 size, u64 flags, u32* alloc_addr)
    const uint64_t size = (s.gpr[3] + 0xFFFF) & ~0xFFFFull;
    const uint64_t addr = s.rt->allocGuestMemory(size);
    if (addr == 0) {
        s.gpr[3] = 0x80010004u;  // CELL_ENOMEM
        return;
    }
    if (s.gpr[5]) s.mem->w32(s.gpr[5], static_cast<uint32_t>(addr));
    s.gpr[3] = 0;
}
void scMmemoryAllocateAddress(PpuState& s) {
    // sys_mmapper_allocate_address(u64 size, u64 flags, u64 alignment, u32* alloc_addr)
    const uint64_t size = (s.gpr[3] + 0xFFFF) & ~0xFFFFull;
    const uint64_t addr = s.rt->allocGuestMemory(size);
    if (addr == 0) { s.gpr[3] = 0x80010004u; return; }
    if (s.gpr[6]) s.mem->w32(s.gpr[6], static_cast<uint32_t>(addr));
    s.gpr[3] = 0;
}
void scMmemoryAllocateSharedMemory(PpuState& s) {
    // sys_mmapper_allocate_shared_memory(u64 ipc_key, u64 size, u64 flags, u32* mem_id)
    const uint64_t size = (s.gpr[4] + 0xFFFF) & ~0xFFFFull;
    const uint64_t addr = s.rt->allocGuestMemory(size);
    if (addr == 0) { s.gpr[3] = 0x80010004u; return; }
    if (s.gpr[6]) s.mem->w32(s.gpr[6], 1);
    s.gpr[3] = 0;
}
void scMmemorySearchAndMap(PpuState& s) {
    // sys_mmapper_search_and_map(u32 start_addr, u32 mem_id, u64 flags, u32* alloc_addr)
    const uint64_t addr = s.rt->allocGuestMemory(0x10000);
    if (addr == 0) { s.gpr[3] = 0x80010004u; return; }
    if (s.gpr[6]) s.mem->w32(s.gpr[6], static_cast<uint32_t>(addr));
    s.gpr[3] = 0;
}
void scMmemoryUnmapSharedMemory(PpuState& s) {
    if (s.gpr[4]) s.mem->w32(s.gpr[4], 1);
    s.gpr[3] = 0;
}
void scMmemoryAllocateFixedAddress(PpuState& s) { s.gpr[3] = 0; }
void scContainerCreate(PpuState& s) {
    if (s.gpr[3]) s.mem->w32(s.gpr[3], 1);
    s.gpr[3] = 0;
}
void scMemoryAllocateFromContainer(PpuState& s) {
    // sys_memory_allocate_from_container(u64 size, u32 cid, u64 flags, u32* alloc_addr)
    const uint64_t size = (s.gpr[3] + 0xFFFF) & ~0xFFFFull;
    const uint64_t addr = s.rt->allocGuestMemory(size);
    if (addr == 0) {
        s.gpr[3] = 0x80010004u;
        return;
    }
    if (s.gpr[6]) s.mem->w32(s.gpr[6], static_cast<uint32_t>(addr));
    s.gpr[3] = 0;
}

}  // namespace

bool Runtime::loadElf(const std::string& path, std::string& err) {
    Ps3Elf elf;
    if (!elf.loadFile(path, err)) return false;
    return loadElf(elf, err);
}

bool Runtime::loadElf(const Ps3Elf& elf, std::string& err) {
    const uint64_t kPage = 1ull << 20;
    uint64_t need = elf.dataEnd();
    uint64_t size = 256ull << 20;
    if (need + (32ull << 20) > size) {
        size = ((need + (32ull << 20) + kPage - 1) / kPage) * kPage;
    }
    mem_.init(size);
    for (const ElfSegment& s : elf.segments) {
        if (!s.isLoad() || s.filesz == 0) continue;
        std::vector<uint8_t> buf(static_cast<size_t>(s.filesz));
        if (!elf.readBytes(s.vaddr, buf.data(), buf.size())) {
            const auto& raw = elf.raw();
            if (s.offset > raw.size() || s.filesz > raw.size() - s.offset) {
                err = "cannot read PT_LOAD segment at vaddr " + hex(s.vaddr);
                return false;
            }
            std::copy(raw.begin() + static_cast<std::ptrdiff_t>(s.offset),
                      raw.begin() + static_cast<std::ptrdiff_t>(s.offset + s.filesz), buf.begin());
        }
        if (!mem_.mapCopy(s.vaddr, buf.data(), buf.size(), err)) return false;
    }
    state_.mem = &mem_;
    state_.rt = this;
    state_.gpr[1] = (mem_.size() - 0x100) & ~0xFull;  // stack pointer
    state_.gpr[2] = elf.toc;                           // TOC pointer (from the entry descriptor)
    state_.gpr[13] = 0;                                // thread pointer
    entry_ = elf.entryCode;
    toc_ = elf.toc;
    imports_ = elf.imports;
    importsBound_ = false;
    // Heap lives between the ELF data and the stack, page aligned.
    setHeapStart((need + kPage - 1) & ~(kPage - 1));
    hle_.registerDefaults();
    registerSyscall(0x100, "test_write64", scWrite64);
    registerSyscall(0x101, "test_halt", scHalt);
    // LV2 user-space system calls used by games at startup and in the main loop.
    registerSyscall(0x001, "sys_process_getpid", scRet1);
    registerSyscall(0x012, "sys_process_getppid", scRet1);
    registerSyscall(0x019, "sys_process_get_sdk_version", scGetSdkVersion);
    registerSyscall(0x029, "_sys_ppu_thread_exit", scThreadExit);
    registerSyscall(0x02B, "sys_ppu_thread_yield", scThreadYield);
    registerSyscall(0x02C, "sys_ppu_thread_join", scThreadJoin);
    registerSyscall(0x02D, "sys_ppu_thread_detach", scThreadDetach);
    registerSyscall(0x02E, "sys_ppu_thread_get_join_state", scThreadGetJoinState);
    registerSyscall(0x02F, "sys_ppu_thread_set_priority", scOk);
    registerSyscall(0x030, "sys_ppu_thread_get_priority", scThreadGetPriority);
    registerSyscall(0x031, "sys_ppu_thread_get_stack_information", scOk);
    registerSyscall(0x032, "sys_ppu_thread_stop", scOk);
    registerSyscall(0x033, "sys_ppu_thread_restart", scOk);
    registerSyscall(0x034, "_sys_ppu_thread_create", scCreateU64);
    registerSyscall(0x035, "sys_ppu_thread_start", scOk);
    registerSyscall(0x038, "sys_ppu_thread_rename", scOk);
    registerSyscall(0x054, "_sys_interrupt_thread_establish", scOk);
    registerSyscall(0x058, "sys_interrupt_thread_eoi", scOk);
    registerSyscall(0x059, "_sys_interrupt_thread_disestablish", scOk);
    registerSyscall(0x046, "sys_timer_create", scCreate);
    registerSyscall(0x047, "sys_timer_destroy", scOk);
    registerSyscall(0x048, "sys_timer_get_information", scOk);
    registerSyscall(0x049, "_sys_timer_start", scOk);
    registerSyscall(0x04A, "sys_timer_stop", scOk);
    registerSyscall(0x052, "sys_event_flag_create", scEventFlagCreate);
    registerSyscall(0x053, "sys_event_flag_destroy", scOk);
    registerSyscall(0x055, "sys_event_flag_wait", scEventFlagWait);
    registerSyscall(0x056, "sys_event_flag_trywait", scEventFlagTryWait);
    registerSyscall(0x057, "sys_event_flag_set", scEventFlagSet);
    registerSyscall(0x076, "sys_event_flag_clear", scEventFlagClear);
    registerSyscall(0x084, "sys_event_flag_cancel", scOk);
    registerSyscall(0x08B, "sys_event_flag_get", scEventFlagGet);
    registerSyscall(0x05A, "sys_semaphore_create", scSemaphoreCreate);
    registerSyscall(0x05B, "sys_semaphore_destroy", scOk);
    registerSyscall(0x05C, "sys_semaphore_wait", scSemaphoreWait);
    registerSyscall(0x05D, "sys_semaphore_trywait", scOk);
    registerSyscall(0x05E, "sys_semaphore_post", scSemaphorePost);
    registerSyscall(0x05F, "_sys_lwmutex_create", scCreate);
    registerSyscall(0x060, "_sys_lwmutex_destroy", scOk);
    registerSyscall(0x061, "_sys_lwmutex_lock", scOk);
    registerSyscall(0x062, "_sys_lwmutex_unlock", scOk);
    registerSyscall(0x063, "_sys_lwmutex_trylock", scOk);
    registerSyscall(0x064, "sys_mutex_create", scMutexCreate);
    registerSyscall(0x065, "sys_mutex_destroy", scOk);
    registerSyscall(0x066, "sys_mutex_lock", scMutexLock);
    registerSyscall(0x067, "sys_mutex_trylock", scOk);
    registerSyscall(0x068, "sys_mutex_unlock", scMutexUnlock);
    registerSyscall(0x069, "sys_cond_create", scCondCreate);
    registerSyscall(0x06A, "sys_cond_destroy", scOk);
    registerSyscall(0x06B, "sys_cond_wait", scCondWait);
    registerSyscall(0x06C, "sys_cond_signal", scCondSignal);
    registerSyscall(0x06D, "sys_cond_signal_all", scCondSignalAll);
    registerSyscall(0x06E, "sys_cond_signal_to", scOk);
    registerSyscall(0x06F, "_sys_lwcond_create", scCreate);
    registerSyscall(0x070, "_sys_lwcond_destroy", scOk);
    registerSyscall(0x071, "_sys_lwcond_queue_wait", scOk);
    registerSyscall(0x073, "_sys_lwcond_signal", scOk);
    registerSyscall(0x074, "_sys_lwcond_signal_all", scOk);
    registerSyscall(0x077, "sys_time_get_rtc", scTimeGetRtc);
    registerSyscall(0x078, "sys_rwlock_create", scCreate);
    registerSyscall(0x079, "sys_rwlock_destroy", scOk);
    registerSyscall(0x07A, "sys_rwlock_rlock", scOk);
    registerSyscall(0x07B, "sys_rwlock_tryrlock", scOk);
    registerSyscall(0x07C, "sys_rwlock_runlock", scOk);
    registerSyscall(0x07D, "sys_rwlock_wlock", scOk);
    registerSyscall(0x07E, "sys_rwlock_trywlock", scOk);
    registerSyscall(0x07F, "sys_rwlock_wunlock", scOk);
    registerSyscall(0x080, "sys_event_queue_create", scEventQueueCreate);
    registerSyscall(0x081, "sys_event_queue_destroy", scEventQueueDestroy);
    registerSyscall(0x082, "sys_event_queue_receive", scEventQueueReceive);
    registerSyscall(0x083, "sys_event_queue_tryreceive", scEventQueueTryReceive);
    registerSyscall(0x085, "sys_event_queue_drain", scEventQueueDrain);
    registerSyscall(0x086, "sys_event_port_create", scEventPortCreate);
    registerSyscall(0x087, "sys_event_port_destroy", scOk);
    registerSyscall(0x088, "sys_event_port_connect_local", scEventPortConnectLocal);
    registerSyscall(0x089, "sys_event_port_disconnect", scOk);
    registerSyscall(0x08A, "sys_event_port_send", scEventPortSend);
    registerSyscall(0x08D, "sys_timer_usleep", scTimerUsleep);
    registerSyscall(0x08E, "sys_timer_sleep", scTimerSleep);
    registerSyscall(0x090, "sys_time_get_timezone", scTimeGetTimezone);
    registerSyscall(0x091, "sys_time_get_current_time", scTimeGetCurrentTime);
    registerSyscall(0x093, "sys_time_get_timebase_frequency", scTimeGetTimebaseFrequency);
    registerSyscall(0x0A9, "sys_spu_initialize", scOk);
    registerSyscall(0x0B5, "sys_spu_thread_write_ls", scOk);
    registerSyscall(0x0B6, "sys_spu_thread_read_ls", scSpuThreadReadLs);
    registerSyscall(0x0BE, "sys_spu_thread_get_exit_status", scSpuThreadGetExitStatus);
    registerSyscall(0x144, "sys_memory_container_create", scContainerCreate);
    registerSyscall(0x145, "sys_memory_container_destroy", scOk);
    registerSyscall(0x146, "sys_mmapper_allocate_fixed_address", scMmemoryAllocateFixedAddress);
    registerSyscall(0x147, "sys_mmapper_enable_page_fault_notification", scOk);
    registerSyscall(0x148, "sys_mmapper_allocate_shared_memory_from_container_ext", scMmemoryAllocateSharedMemory);
    registerSyscall(0x149, "sys_mmapper_free_shared_memory", scOk);
    registerSyscall(0x14A, "sys_mmapper_allocate_address", scMmemoryAllocateAddress);
    registerSyscall(0x14B, "sys_mmapper_free_address", scOk);
    registerSyscall(0x14C, "sys_mmapper_allocate_shared_memory", scMmemoryAllocateSharedMemory);
    registerSyscall(0x14D, "sys_mmapper_set_shared_memory_flag", scOk);
    registerSyscall(0x14E, "sys_mmapper_map_shared_memory", scOk);
    registerSyscall(0x14F, "sys_mmapper_unmap_shared_memory", scMmemoryUnmapSharedMemory);
    registerSyscall(0x150, "sys_mmapper_change_address_access_right", scOk);
    registerSyscall(0x151, "sys_mmapper_search_and_map", scMmemorySearchAndMap);
    registerSyscall(0x152, "sys_mmapper_get_shared_memory_attribute", scOk);
    registerSyscall(0x153, "sys_mmapper_allocate_shared_memory_ext", scMmemoryAllocateSharedMemory);
    registerSyscall(0x155, "sys_memory_container_create2", scCreate);
    registerSyscall(0x156, "sys_memory_container_destroy", scOk);
    registerSyscall(0x157, "sys_memory_container_get_size", scOk);
    registerSyscall(0x15C, "sys_memory_allocate", scMemoryAllocate);
    registerSyscall(0x15D, "sys_memory_free", scOk);
    registerSyscall(0x15E, "sys_memory_allocate_from_container", scMemoryAllocateFromContainer);
    registerSyscall(0x15F, "sys_memory_get_page_attribute", scOk);
    registerSyscall(0x160, "sys_memory_get_user_memory_size", scMemoryGetUserMemorySize);
    registerSyscall(0x161, "sys_memory_get_user_memory_stat", scOk);
    registerSyscall(0x18E, "sys_console_write", scOk);
    registerSyscall(0x193, "sys_tty_write", scTtyWrite);
    return true;
}

bool Runtime::findFunction(uint64_t addr, GuestFn& out) const {
    auto it = funcs_.find(addr);
    if (it == funcs_.end()) return false;
    out = it->second;
    return true;
}

void Runtime::registerSyscall(uint64_t nr, const char* name, SyscallFn fn) {
    syscalls_[nr] = SyscallEntry{name, fn};
}

void Runtime::handleSc(uint64_t addr) {
    PpuState& cur = cur_ && cur_->state ? *cur_->state : state_;
    const uint64_t nr = cur.gpr[11];
    // PS3 user-space imports call `sc` with r11 = 32-bit NID (large value);
    // LV2 system calls use small numbers below 0x2000.
    if (nr >= 0x2000) {
        std::string name;
        HleFn fn = nullptr;
        if (hle_.lookup(static_cast<uint32_t>(nr), name, fn)) {
            if (fn) {
                fn(cur);
            } else {
                log("HLE stub: " + name + " (NID " + hex(nr) + ")");
                cur.gpr[3] = 0;
            }
            return;
        }
        log("unresolved import NID at sc " + hex(addr));
        throw RuntimeError("unresolved import NID " + hex(nr) + " at sc " + hex(addr) +
                           " (add \"" + "name " + hex(nr) + "\" to nids.txt)");
    }
    auto it = syscalls_.find(nr);
    if (it != syscalls_.end()) {
        if (cur_) { cur_->lastOp = it->second.name.c_str(); cur_->opCount++; }
        it->second.fn(cur);
        return;
    }
    log("unimplemented syscall at " + hex(addr));
    throw RuntimeError("unimplemented syscall " + hex(nr) + " at " + hex(addr));
}

uint64_t Runtime::allocGuestMemory(uint64_t size) {
    if (size == 0) size = 0x10000;
    const uint64_t stackGuard = 0x10000;
    const uint64_t limit = mem_.size() > stackGuard ? mem_.size() - stackGuard : 0;
    if (heapNext_ == 0 || heapNext_ + size > limit) return 0;
    const uint64_t out = heapNext_;
    heapNext_ = (heapNext_ + size + 0xFFFF) & ~0xFFFFull;
    return out;
}

bool Runtime::loadNidTable(const std::string& path, int& mapped, int& skipped, std::string& err) {
    return hle_.loadNidFile(path, mapped, skipped, err);
}

void Runtime::bindImports() {
    if (importsBound_) return;
    importsBound_ = true;
    if (imports_.empty()) return;
    // Descriptors are 8 bytes {code, TOC} in guest memory; the import stub
    // reads them from the slot and calls `code` through bctrl.
    const uint64_t descBase = allocGuestMemory(static_cast<uint64_t>(imports_.size()) * 8 + 8);
    if (descBase == 0) {
        log("imports: no guest memory for descriptors");
        return;
    }
    size_t handlers = 0, stubs = 0;
    std::unordered_map<std::string, int> perLib;
    std::vector<std::string> libOrder;
    uint64_t idx = 0;
    for (const Ps3Import& imp : imports_) {
        std::string name;
        HleFn fn = nullptr;
        if (!hle_.lookup(imp.nid, name, fn)) {
            char b[32];
            std::snprintf(b, sizeof b, "nid_0x%08X", imp.nid);
            name = b;
        }
        if (fn) handlers++; else stubs++;
        if (!perLib.count(imp.library)) libOrder.push_back(imp.library);
        perLib[imp.library]++;
        const uint64_t tramp = 0xFFF00000ull + idx * 4;
        const uint64_t desc = descBase + idx * 8;
        hleTargets_[tramp] = HleTarget{name, fn};
        mem_.w32(desc, static_cast<uint32_t>(tramp));
        mem_.w32(desc + 4, static_cast<uint32_t>(toc_));
        if (imp.slotAddr != 0) mem_.w32(imp.slotAddr, static_cast<uint32_t>(desc));
        idx++;
    }
    // Extra HLE entry point used as the GCM command-buffer refill callback.
    // It sits right after the import trampolines and is not tied to a NID.
    gcmCbTramp_ = 0xFFF00000ull + idx * 4;
    hleTargets_[gcmCbTramp_] = HleTarget{"cellGcmCallback", Hle::handlerByName("cellGcmCallback")};
    log("imports: " + std::to_string(imports_.size()) + " NIDs bound in " +
        std::to_string(libOrder.size()) + " libraries (" + std::to_string(handlers) +
        " handlers, " + std::to_string(stubs) + " stubs)");
    for (const std::string& lib : libOrder) {
        log("imports: " + lib + ": " + std::to_string(perLib[lib]));
    }
}

const char* Runtime::hleNameAt(uint64_t target) const {
    const auto it = hleTargets_.find(target);
    return it == hleTargets_.end() ? nullptr : it->second.name.c_str();
}

bool Runtime::callHle(uint64_t target) {
    auto it = hleTargets_.find(target);
    if (it == hleTargets_.end()) return false;
    PpuState& cur = cur_ && cur_->state ? *cur_->state : state_;
    if (cur_) { cur_->lastOp = it->second.name.c_str(); cur_->opCount++; }
    std::fprintf(stderr, "HLE %s\n", it->second.name.c_str());
    cur.hleName = it->second.name.c_str();
    if (it->second.fn) {
        it->second.fn(cur);
    } else {
        { char b[260]; PpuState& st = cur_ && cur_->state ? *cur_->state : state_;
          std::snprintf(b, sizeof b, "HLE stub: %s (trampoline %s) r3=%llX r4=%llX r5=%llX r6=%llX r7=%llX lr=%llX", it->second.name.c_str(), hex(target).c_str(),
              (unsigned long long)st.gpr[3], (unsigned long long)st.gpr[4], (unsigned long long)st.gpr[5],
              (unsigned long long)st.gpr[6], (unsigned long long)st.gpr[7], (unsigned long long)st.lr);
          log(b); }
        cur.gpr[3] = 0;
    }
    cur.hleName = nullptr;
    return true;
}

void Runtime::halt(int code) {
    throw HaltException{code};
}

// ---- cooperative PPU threading -------------------------------------------

Runtime::Runtime() = default;

Runtime::~Runtime() {
    for (Thread* t : threads_) {
        if (t->stack) std::free(t->stack);
        delete t;
    }
}

static void threadTrampoline(uint32_t lo, uint32_t hi) {
    uintptr_t p = (static_cast<uintptr_t>(hi) << 32) | lo;
    Runtime::Thread* t = reinterpret_cast<Runtime::Thread*>(p);
    t->owner->dispatchThread(t);
}

static void threadFiberEntry(void* arg) {
    uintptr_t p = reinterpret_cast<uintptr_t>(arg);
    threadTrampoline(static_cast<uint32_t>(p), static_cast<uint32_t>(p >> 32));
}

void Runtime::dispatchThread(Thread* t) {
    threadMain(t);
}

uint64_t Runtime::createThread(uint64_t entry, uint64_t arg, uint64_t prio, uint64_t stackSize,
                               uint64_t flags, const std::string& name) {
    (void)prio; (void)flags;
    Thread* t = new Thread();
    t->id = nextThreadId_++;
    t->entry = entry;
    t->arg = arg;
    t->name = name.empty() ? ("thread" + std::to_string(t->id)) : name;
    t->owner = this;
    t->state = &t->st;
    t->st.mem = &mem_;
    t->st.rt = this;
    uint64_t gs = stackSize & 0xFFF00000u;
    if (gs < 0x40000) gs = 0x40000;
    if (gs > 0x100000) gs = 0x100000;
    uint64_t gbase = allocGuestMemory(gs + 0x1000);
    if (gbase == 0) {
        delete t;
        return 0;
    }
    t->st.gpr[1] = (gbase + gs - 0x40) & ~0xFull;
    t->st.gpr[2] = toc_;
    // Thread entry can be an OPD function descriptor {code, TOC}.
    if (!funcs_.count(entry) && entry >= 0x10000 && entry + 8 <= mem_.size()) {
        const uint64_t code = mem_.r32(entry);
        if (funcs_.count(code)) {
            t->st.gpr[2] = mem_.r32(entry + 4);
            t->entry = code;
        }
    }
    t->st.gpr[3] = arg;
    // Clone the main thread's TLS block so each thread has private TLS data.
    if (state_.gpr[13] != 0 && state_.gpr[13] >= 0x7030) {
        const uint64_t mainBase = state_.gpr[13] - 0x7030;
        const uint64_t tlsBytes = 0x8000;
        if (mainBase + tlsBytes <= mem_.size()) {
            uint64_t nb = allocGuestMemory(0x10000);
            if (nb != 0) {
                for (uint64_t i = 0; i < tlsBytes; i++) mem_.w8(nb + i, mem_.r8(mainBase + i));
                t->st.gpr[13] = nb + 0x7030;
            }
        }
    }
    t->stackSize = 1u << 20;
    t->stack = std::malloc(t->stackSize);
    fiberInit(t->ctx, threadFiberEntry, reinterpret_cast<void*>(reinterpret_cast<uintptr_t>(t)),
              t->stack, t->stackSize);
    threads_.push_back(t);
    {
        char b[200];
        std::snprintf(b, sizeof b, "thread %llu created: entry=0x%llX arg=0x%llX name='%s' stack=0x%llX",
                      (unsigned long long)t->id, (unsigned long long)t->entry, (unsigned long long)arg,
                      t->name.c_str(), (unsigned long long)(gbase + gs));
        log(b);
    }
    return t->id;
}

void Runtime::threadMain(Thread* t) {
    cur_ = t;
    int code = 0;
    try {
        t->state->pc = t->entry;
        t->state->dispatch(t->entry);
    } catch (const HaltException& h) {
        code = h.code;
        halt_ = true;
        haltCode_ = h.code;
    } catch (const RuntimeError& e) {
        error_ = e.what();
        std::fprintf(stderr, "runtime error (thread %llu %s): %s\n", (unsigned long long)t->id, t->name.c_str(), error_.c_str());
        halt_ = true;
        haltCode_ = 1;
        code = 1;
    } catch (...) {
        halt_ = true;
        haltCode_ = 1;
        code = 1;
    }
    t->exitStatus = static_cast<uint64_t>(static_cast<int64_t>(code));
    t->finished = true;
    t->blocked = false;
    t->kind = 0;
    for (Thread* o : threads_) {
        if (!o->finished && o->blocked && o->kind == 4 && o->waitObj == t->id) {
            o->blocked = false;
            o->kind = 0;
            o->waitObj = 0;
        }
    }
    cur_ = t;
    fiberSwitch(t->ctx, schedCtx_);
    std::fprintf(stderr, "fatal: finished thread resumed\n");
    std::abort();
}

[[noreturn]] void Runtime::exitCurrentThread(int code) {
    Thread* t = cur_;
    if (!t) halt(code);
    t->exitStatus = static_cast<uint64_t>(static_cast<int64_t>(code));
    t->finished = true;
    t->blocked = false;
    t->kind = 0;
    for (Thread* o : threads_) {
        if (!o->finished && o->blocked && o->kind == 4 && o->waitObj == t->id) {
            o->blocked = false;
            o->kind = 0;
            o->waitObj = 0;
        }
    }
    fiberSwitch(t->ctx, schedCtx_);
    std::fprintf(stderr, "fatal: exited thread resumed\n");
    std::abort();
}

void Runtime::yieldThread() {
    Thread* t = cur_;
    if (!t) return;
    fiberSwitch(t->ctx, schedCtx_);
}

void Runtime::blockCurrent(int kind, uint64_t obj, uint64_t deadline, uint64_t pendingLock) {
    Thread* t = cur_;
    if (!t) return;
    t->blocked = true;
    t->kind = kind;
    t->waitObj = obj;
    t->wakeTick = deadline;
    t->timedOut = false;
    if (pendingLock) t->pendingLock = pendingLock;
    fiberSwitch(t->ctx, schedCtx_);
}

void Runtime::sleepThread(uint64_t usec) {
    Thread* t = cur_;
    if (!t) return;
    if (usec == 0) { yieldThread(); return; }
    blockCurrent(1, 0, ticks_ + usec, 0);
}

bool Runtime::canTakeLw(Thread* t, uint64_t lw) {
    if (lw == 0) return true;
    uint32_t owner = mem_.r32(lw);
    return owner == 0xFFFFFFFFu || owner == 0xFFFFFFFEu || owner == static_cast<uint32_t>(t->id);
}

void Runtime::takeLw(Thread* t, uint64_t lw) {
    if (lw == 0) return;
    mem_.w32(lw + 0, static_cast<uint32_t>(t->id));
    mem_.w32(lw + 12, mem_.r32(lw + 12) + 1);
}

Runtime::Thread* Runtime::pickLwWaiter(uint64_t lw) {
    for (Thread* t : threads_) {
        if (t->finished) continue;
        if (t->blocked && t->kind == 2 && t->waitObj == lw) return t;
    }
    for (Thread* t : threads_) {
        if (t->finished) continue;
        if (t->blocked && t->pendingLock == lw) return t;
    }
    return nullptr;
}

void Runtime::releaseLw(Thread* t, uint64_t lw) {
    (void)t;
    if (lw == 0) return;
    uint32_t rec = mem_.r32(lw + 12);
    uint32_t attr = mem_.r32(lw + 8);
    bool recursive = (attr & 0x10u) != 0;
    if (recursive && rec > 1) {
        mem_.w32(lw + 12, rec - 1);
        return;
    }
    Thread* w = pickLwWaiter(lw);
    mem_.w32(lw + 0, 0xFFFFFFFFu);
    mem_.w32(lw + 12, 0);
    mem_.w32(lw + 4, 0);
    if (w) {
        w->pendingLock = 0;
        w->blocked = false;
        w->kind = 0;
        w->waitObj = 0;
        w->wakeTick = ~0ull;
        mem_.w32(lw + 0, static_cast<uint32_t>(w->id));
        mem_.w32(lw + 12, 1);
    }
}

void Runtime::lwmutexLock(uint64_t lw) {
    Thread* t = cur_;
    if (!t || lw == 0) return;
    if (canTakeLw(t, lw)) {
        takeLw(t, lw);
        return;
    }
    blockCurrent(2, lw, ~0ull, 0);
}

void Runtime::lwmutexUnlock(uint64_t lw) {
    Thread* t = cur_;
    if (!t || lw == 0) return;
    releaseLw(t, lw);
}

void Runtime::lwcondWait(uint64_t lwc, uint64_t timeoutUsec) {
    Thread* t = cur_;
    if (!t || lwc == 0) return;
    uint64_t lw = mem_.r32(lwc + 0);
    if (lw != 0) releaseLw(t, lw);
    uint64_t deadline = timeoutUsec ? ticks_ + timeoutUsec : ~0ull;
    t->waitA = lw;  // mutex to re-acquire after signal/timeout
    blockCurrent(3, lwc, deadline, 0);
    if (lw != 0) {
        if (mem_.r32(lw) == 0xFFFFFFFFu) takeLw(t, lw);
    }
}

void Runtime::wakeAllBlocked() {
    for (Thread* t : threads_) {
        if (t->finished) continue;
        if (t->blocked) {
            t->blocked = false;
            t->kind = 0;
            t->waitObj = 0;
            t->wakeTick = ~0ull;
            t->timedOut = false;
            t->pendingLock = 0;
        }
    }
}

void Runtime::lwcondSignal(uint64_t lwc, bool all) {
    if (lwc == 0) return;
    uint64_t lw = mem_.r32(lwc + 0);
    for (Thread* t : threads_) {
        if (t->finished) continue;
        if (t->blocked && t->kind == 3 && t->waitObj == lwc) {
            t->waitObj = 0;
            t->kind = 0;
            t->wakeTick = ~0ull;
            if (lw) t->pendingLock = lw;
            if (!all) break;
        }
    }
}

void Runtime::joinThread(uint64_t id, uint64_t statusAddr) {
    Thread* t = cur_;
    if (!t) return;
    Thread* target = nullptr;
    for (Thread* o : threads_) if (o->id == id) { target = o; break; }
    if (target && !target->finished) {
        blockCurrent(4, id, ~0ull, 0);
    }
    if (target && statusAddr) mem_.w64(statusAddr, target->exitStatus);
    if (target) target->detached = true;
}

void Runtime::detachThread(uint64_t id) {
    for (Thread* o : threads_) if (o->id == id) o->detached = true;
}

int Runtime::threadPriority(uint64_t id) {
    (void)id;
    return 1000;
}

// ---- LV2 IPC object implementations --------------------------------------

void Runtime::writeEvent(uint64_t addr, const GuestEvent& ev) {
    if (!addr) return;
    mem_.w64(addr + 0, ev.d1);
    mem_.w64(addr + 8, ev.d2);
    mem_.w64(addr + 16, ev.d3);
}

uint64_t Runtime::createEventQueue(uint32_t size, uint32_t depth) {
    uint64_t id = 0x88000000ull + nextSyncId_++;
    EventQueue& q = eventQueues_[id];
    q.size = size;
    q.depth = depth;
    return id;
}
void Runtime::destroyEventQueue(uint64_t id) { eventQueues_.erase(id); }
void Runtime::drainEventQueue(uint64_t id, uint64_t numPtr) {
    auto it = eventQueues_.find(id);
    uint32_t n = 0;
    if (it != eventQueues_.end()) { n = static_cast<uint32_t>(it->second.q.size()); it->second.q.clear(); }
    if (numPtr) mem_.w32(numPtr, n);
}
void Runtime::eventQueueSend(uint64_t id, uint64_t d1, uint64_t d2, uint64_t d3) {
    GuestEvent ev{d1, d2, d3};
    for (Thread* t : threads_) {
        if (t->finished) continue;
        if (t->blocked && t->kind == 6 && t->waitObj == id) {
            writeEvent(t->waitBuf, ev);
            t->blocked = false;
            t->kind = 0;
            t->waitObj = 0;
            t->waitBuf = 0;
            t->wakeTick = ~0ull;
            t->timedOut = false;
            return;
        }
    }
    auto& q = eventQueues_[id];
    if (q.depth == 0 || q.q.size() < q.depth) q.q.push_back(ev);
}
uint32_t Runtime::eventQueueReceive(uint64_t id, uint64_t evPtr, uint64_t timeout) {
    Thread* t = cur_;
    auto& q = eventQueues_[id];
    if (!q.q.empty()) {
        writeEvent(evPtr, q.q.front());
        q.q.pop_front();
        return 0;
    }
    if (t) {
        t->waitBuf = evPtr;
        blockCurrent(6, id, timeout ? ticks_ + timeout : ~0ull, 0);
        if (t->timedOut) return 0x8001000Bu;
    }
    return 0;
}
void Runtime::eventQueueTryReceive(uint64_t id, uint64_t evPtr, uint64_t max, uint64_t numPtr) {
    auto& q = eventQueues_[id];
    uint32_t n = 0;
    while (n < max && !q.q.empty()) {
        writeEvent(evPtr + static_cast<uint64_t>(n) * 24, q.q.front());
        q.q.pop_front();
        n++;
    }
    if (numPtr) mem_.w32(numPtr, n);
}
uint64_t Runtime::createEventPort() { return 0x89000000ull + nextSyncId_++; }
void Runtime::eventPortConnectLocal(uint64_t port, uint64_t eq) { eventPorts_[port] = eq; }
void Runtime::eventPortSend(uint64_t port, uint64_t d1, uint64_t d2, uint64_t d3) {
    auto it = eventPorts_.find(port);
    if (it != eventPorts_.end() && it->second != 0) eventQueueSend(it->second, d1, d2, d3);
}
uint64_t Runtime::createEventFlag(uint64_t initBits) {
    uint64_t id = 0x8A000000ull + nextSyncId_++;
    eventFlagBits_[id] = initBits;
    return id;
}
static bool flagReady(uint64_t bits, uint64_t pat, uint32_t mode) {
    return mode ? ((bits & pat) != 0) : ((bits & pat) == pat);
}
void Runtime::eventFlagSet(uint64_t id, uint64_t bits) {
    uint64_t& cur = eventFlagBits_[id];
    cur |= bits;
    for (Thread* t : threads_) {
        if (t->finished) continue;
        if (t->blocked && t->kind == 7 && t->waitObj == id) {
            if (flagReady(cur, t->waitA, static_cast<uint32_t>(t->waitB))) {
                if (t->waitBuf) mem_.w64(t->waitBuf, cur & t->waitA);
                t->blocked = false;
                t->kind = 0;
                t->waitObj = 0;
                t->waitBuf = 0;
                t->wakeTick = ~0ull;
                t->timedOut = false;
            }
        }
    }
}
void Runtime::eventFlagClear(uint64_t id, uint64_t bits) { eventFlagBits_[id] &= ~bits; }
uint32_t Runtime::eventFlagWait(uint64_t id, uint64_t pattern, uint32_t mode, uint64_t timeout, uint64_t resultPtr) {
    Thread* t = cur_;
    uint64_t bits = eventFlagBits_[id];
    if (flagReady(bits, pattern, mode)) {
        if (resultPtr) mem_.w64(resultPtr, bits & pattern);
        return 0;
    }
    if (t) {
        t->waitBuf = resultPtr;
        t->waitA = pattern;
        t->waitB = mode;
        blockCurrent(7, id, timeout ? ticks_ + timeout : ~0ull, 0);
        if (t->timedOut) return 0x8001000Bu;
    }
    return 0;
}
void Runtime::eventFlagTryWait(uint64_t id, uint64_t pattern, uint32_t mode, uint64_t resultPtr) {
    const uint64_t bits = eventFlagBits_[id];
    if (flagReady(bits, pattern, mode)) {
        if (resultPtr) mem_.w64(resultPtr, bits & pattern);
        cur_->state->gpr[3] = 0;
    } else {
        cur_->state->gpr[3] = 0x8001000Du;
    }
}
void Runtime::eventFlagGet(uint64_t id, uint64_t outPtr) {
    if (outPtr) mem_.w64(outPtr, eventFlagBits_[id]);
}
uint64_t Runtime::createSemaphore(uint32_t initial, uint32_t max) {
    (void)max;
    uint64_t id = 0x90000000ull + nextSyncId_++;
    semCounts_[id] = initial;
    return id;
}
uint32_t Runtime::semaphoreWait(uint64_t id, uint64_t timeout, uint64_t timeoutPtr) {
    (void)timeoutPtr;
    Thread* t = cur_;
    uint32_t& c = semCounts_[id];
    if (c > 0) { c--; return 0; }
    if (t) {
        blockCurrent(5, id, timeout ? ticks_ + timeout : ~0ull, 0);
        if (t->timedOut) return 0x8001000Bu;
    }
    return 0;
}
void Runtime::semaphorePost(uint64_t id, uint32_t count) {
    uint32_t& c = semCounts_[id];
    c += count;
    for (Thread* t : threads_) {
        if (c == 0) break;
        if (t->finished) continue;
        if (t->blocked && t->kind == 5 && t->waitObj == id) {
            t->blocked = false;
            t->kind = 0;
            t->waitObj = 0;
            t->wakeTick = ~0ull;
            t->timedOut = false;
            c--;
        }
    }
}
uint64_t Runtime::createMutex(uint32_t initial, bool recursive) {
    uint64_t id = 0x92000000ull + nextSyncId_++;
    MutexState& m = mutexes_[id];
    m.owner = 0;
    m.count = initial ? 1 : 0;
    m.recursive = recursive;
    return id;
}
uint32_t Runtime::mutexLock(uint64_t id, uint64_t timeout) {
    Thread* t = cur_;
    if (!t) return 0;
    MutexState& m = mutexes_[id];
    if (m.count == 0) { m.owner = t->id; m.count = 1; return 0; }
    if (m.recursive && m.owner == t->id) { m.count++; return 0; }
    blockCurrent(8, id, timeout ? ticks_ + timeout : ~0ull, 0);
    if (t->timedOut) return 0x8001000Bu;
    return 0;
}
void Runtime::mutexUnlock(uint64_t id) {
    MutexState& m = mutexes_[id];
    if (m.count > 1 && m.recursive) { m.count--; return; }
    for (Thread* t : threads_) {
        if (t->finished) continue;
        if (t->blocked && t->kind == 8 && t->waitObj == id) {
            m.owner = t->id;
            m.count = 1;
            t->blocked = false;
            t->kind = 0;
            t->waitObj = 0;
            t->wakeTick = ~0ull;
            t->timedOut = false;
            return;
        }
    }
    m.owner = 0;
    m.count = 0;
}
uint64_t Runtime::createCond() { return 0x97000000ull + nextSyncId_++; }
uint32_t Runtime::condWait(uint64_t cond, uint64_t mutex, uint64_t timeout) {
    Thread* t = cur_;
    if (!t) return 0;
    mutexUnlock(mutex);
    t->waitA = mutex;
    blockCurrent(9, cond, timeout ? ticks_ + timeout : ~0ull, 0);
    const bool to = t->timedOut;
    mutexLock(mutex, 0);
    return to ? 0x8001000Bu : 0;
}
void Runtime::condSignal(uint64_t cond, bool all) {
    for (Thread* t : threads_) {
        if (t->finished) continue;
        if (t->blocked && t->kind == 9 && t->waitObj == cond) {
            t->blocked = false;
            t->kind = 0;
            t->waitObj = 0;
            t->wakeTick = ~0ull;
            if (!all) break;
        }
    }
}

int Runtime::schedulerLoop() {
    for (;;) {
        if (halt_) return haltCode_;
        bool anyAlive = false;
        bool anyRunnable = false;
        uint64_t minWake = ~0ull;
        for (Thread* t : threads_) {
            if (t->finished) continue;
            anyAlive = true;
            if (t->kind == 1 && ticks_ >= t->wakeTick) {
                t->blocked = false;
                t->kind = 0;
                t->wakeTick = ~0ull;
            } else if (t->kind != 1 && t->wakeTick != ~0ull && ticks_ >= t->wakeTick) {
                if (t->kind == 3 && t->waitA) t->pendingLock = t->waitA;
                t->kind = 0;
                t->timedOut = true;
                t->wakeTick = ~0ull;
                if (!t->pendingLock) t->blocked = false;
            }
            if (t->pendingLock) {
                if (canTakeLw(t, t->pendingLock)) {
                    takeLw(t, t->pendingLock);
                    t->pendingLock = 0;
                    t->waitA = 0;
                    t->blocked = false;
                    t->kind = 0;
                    t->waitObj = 0;
                    t->wakeTick = ~0ull;
                } else {
                    t->blocked = true;
                    t->kind = 2;
                    t->waitObj = t->pendingLock;
                    t->pendingLock = 0;
                }
            }
            if (t->kind != 0 && t->wakeTick < minWake) minWake = t->wakeTick;
            if (!t->blocked) anyRunnable = true;
        }
        if (!anyRunnable) {
            if (minWake != ~0ull) {
                if (ticks_ < minWake) ticks_ = minWake;
                continue;
            }
            if (anyAlive) {
                std::string msg = "thread deadlock:";
                for (Thread* t : threads_) {
                    if (t->finished) continue;
                    char b[96];
                    std::snprintf(b, sizeof b, " [%llu '%s' kind=%d obj=0x%llX]", (unsigned long long)t->id,
                                  t->name.c_str(), t->kind, (unsigned long long)t->waitObj);
                    msg += b;
                }
                log(msg);
                error_ = msg;
                std::fprintf(stderr, "%s\n", msg.c_str());
                return 3;
            }
            return haltCode_;
        }
        Thread* pick = nullptr;
        size_t n = threads_.size();
        size_t start = 0;
        for (size_t i = 0; i < n; i++) if (threads_[i] == cur_) { start = i + 1; break; }
        for (size_t k = 0; k < n; k++) {
            Thread* t = threads_[(start + k) % n];
            if (!t->finished && !t->blocked) { pick = t; break; }
        }
        if (!pick) continue;
        cur_ = pick;
        ticks_ += 1000;
        fiberSwitch(schedCtx_, pick->ctx);
    }
}

int Runtime::run() {
    bindImports();
    GuestFn fn = nullptr;
    if (!findFunction(entry_, fn)) {
        error_ = "no lifted function at entry " + hex(entry_);
        std::fprintf(stderr, "runtime error: %s\n", error_.c_str());
        return 2;
    }
    state_.pc = entry_;
    log("run: entry " + hex(entry_));
    Thread* mainT = new Thread();
    mainT->id = 1;
    mainT->entry = entry_;
    mainT->name = "main";
    mainT->owner = this;
    mainT->state = &state_;
    mainT->stackSize = 2u << 20;
    mainT->stack = std::malloc(mainT->stackSize);
    fiberInit(mainT->ctx, threadFiberEntry, reinterpret_cast<void*>(reinterpret_cast<uintptr_t>(mainT)),
              mainT->stack, mainT->stackSize);
    threads_.push_back(mainT);
    cur_ = mainT;
    fiberSwitch(schedCtx_, mainT->ctx);  // enter main PPU thread fiber
    int rc = schedulerLoop();
    if (halt_ || rc == 0) log("run: finished code " + std::to_string(rc));
    return rc;
}

// ---- PpuState methods used by generated code ------------------------------

[[noreturn]] void PpuState::trap(uint64_t addr, const std::string& what) const {
    throw RuntimeError("trap at " + hex(addr) + ": " + what);
}

[[noreturn]] void PpuState::unsupported(uint64_t addr, uint32_t raw, const char* family) const {
    char buf[64];
    std::snprintf(buf, sizeof buf, "0x%08X", raw);
    throw RuntimeError("unsupported instruction at " + hex(addr) + " raw=" + buf + " family=" + family);
}

void PpuState::syscall(uint64_t addr) {
    if (rt == nullptr) trap(addr, "syscall without runtime");
    rt->handleSc(addr);
}

void Runtime::log(const std::string& line) {
    std::lock_guard<std::mutex> lock(logMutex_);
    if (log_.size() >= 400) log_.pop_front();
    log_.push_back(line);
}

std::string Runtime::logText() const {
    std::lock_guard<std::mutex> lock(logMutex_);
    std::string out;
    for (const std::string& l : log_) {
        out += l;
        out += '\n';
    }
    return out;
}

void Runtime::clearLog() {
    std::lock_guard<std::mutex> lock(logMutex_);
    log_.clear();
}

void Runtime::noteDispatch(uint64_t target, uint64_t lr) {
    trace_.push_back({target, lr});
    if (trace_.size() > 64) trace_.erase(trace_.begin());
}

void PpuState::dispatch(uint64_t target) {
    if (rt != nullptr) rt->noteDispatch(target, lr);
    if (rt != nullptr && rt->callHle(target)) return;
    GuestFn fn = nullptr;
    if (rt != nullptr && !rt->findFunction(target, fn) && mem != nullptr && target >= 0x10000 &&
        target + 8 <= mem->size()) {
        // PS3 function pointers are 8-byte OPD descriptors {code, TOC}.
        const uint64_t code = mem->r32(target);
        if (rt->findFunction(code, fn)) {
            gpr[2] = mem->r32(target + 4);
            target = code;
            pc = target;
        }
    }
    if (rt == nullptr || !rt->findFunction(target, fn)) {
        std::fprintf(stderr, "DISPFAIL target=%llX lr=%llX r1=%llX r2=%llX r3=%llX r4=%llX r7=%llX r9=%llX r10=%llX r11=%llX r26=%llX r27=%llX r29=%llX r31=%llX\n",
            (unsigned long long)target, (unsigned long long)lr, (unsigned long long)gpr[1],
            (unsigned long long)gpr[2], (unsigned long long)gpr[3], (unsigned long long)gpr[4],
            (unsigned long long)gpr[7], (unsigned long long)gpr[9], (unsigned long long)gpr[10],
            (unsigned long long)gpr[11], (unsigned long long)gpr[26], (unsigned long long)gpr[27],
            (unsigned long long)gpr[29], (unsigned long long)gpr[31]);
        if (rt != nullptr) {
            const auto& tr = rt->dispatchTrace();
            const size_t from = tr.size() > 64 ? tr.size() - 64 : 0;
            for (size_t i = from; i < tr.size(); i++) {
                const char* hn = rt->hleNameAt(tr[i].first);
                std::fprintf(stderr, "  dispatch[%zu] target=%llX lr=%llX%s%s\n", i, (unsigned long long)tr[i].first,
                             (unsigned long long)tr[i].second, hn ? " hle=" : "", hn ? hn : "");
            }
        }
        throw RuntimeError("no lifted function at " + hex(target));
    }
    pc = target;
    fn(*this);
}

}  // namespace port
