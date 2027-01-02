// Compatibility runtime for statically recompiled PS3 PPU code:
// guest memory, PPU state, lifted function dispatch, LV2 syscalls, HLE
// library imports and the RSX command stream.
#pragma once

#include <cstdint>
#include <deque>
#include <map>
#include <mutex>
#include <set>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "elf/Ps3Elf.h"
#include "hle/Hle.h"
#include "rsx/Rsx.h"
#include "runtime/Fiber.h"
#include "runtime/GuestMemory.h"
#include "runtime/PpuState.h"
#include "runtime/RuntimeError.h"

namespace port {

using GuestFn = void (*)(PpuState&);
using SyscallFn = void (*)(PpuState&);

class Runtime {
public:
    // Loads PT_LOAD segments into a flat guest memory and sets up the stack.
    bool loadElf(const std::string& path, std::string& err);
    bool loadElf(const Ps3Elf& elf, std::string& err);

    void registerFunction(uint64_t addr, GuestFn fn) { funcs_[addr] = fn; }
    void setEntry(uint64_t addr) { entry_ = addr; }
    uint64_t entry() const { return entry_; }
    bool findFunction(uint64_t addr, GuestFn& out) const;

    // Runs the entry function. Returns the halt code (0 = normal return).
    int run();
    bool hasEntryFunction() const { return funcs_.count(entry_) != 0; }

    GuestMemory& mem() { return mem_; }
    const PpuState& state() const { return state_; }
    PpuState& state() { return state_; }
    const std::string& error() const { return error_; }
    size_t functionCount() const { return funcs_.size(); }
    // Ring of the last indirect branch targets (dispatch calls), for diagnostics.
    void noteDispatch(uint64_t target, uint64_t lr);
    const std::vector<std::pair<uint64_t, uint64_t>>& dispatchTrace() const { return trace_; }

    Hle& hle() { return hle_; }
    Rsx& rsx() { return rsx_; }
    void setRenderer(Renderer* r) { rsx_.setRenderer(r); }

    // Loads a "name nid" table. Returns false with err set if the file is bad.
    bool loadNidTable(const std::string& path, int& mapped, int& skipped, std::string& err);

    // Points every imported function slot of the loaded ELF at an HLE
    // trampoline for its NID (called from run() before execution starts).
    void bindImports();
    size_t boundImportCount() const { return hleTargets_.size(); }
    const std::vector<Ps3Import>& imports() const { return imports_; }
    // Calls the HLE handler registered for a trampoline address. True if found.
    bool callHle(uint64_t target);
    // Name of the import bound at an HLE trampoline address, or nullptr.
    const char* hleNameAt(uint64_t target) const;

    // Minimal in-memory file system used by cellFs* handlers. A read-only file
    // opened from the host data folder keeps its host path and is streamed from
    // disk (hostSize bytes), so large game archives do not need to fit in RAM.
    struct GuestFile {
        std::string path;
        std::vector<uint8_t> data;
        uint64_t pos = 0;
        bool isDir = false;
        std::string hostPath;   // non-empty: content streamed from this host file
        uint64_t hostSize = 0;
    };
    std::map<int, GuestFile>& files() { return files_; }
    std::set<std::string>& dirs() { return dirs_; }
    int allocFd() { return nextFd_++; }

    // LV2-style syscalls keyed by the value of r11 at `sc`.
    void registerSyscall(uint64_t nr, const char* name, SyscallFn fn);
    void handleSc(uint64_t addr);

    // Services used by HLE handlers.
    uint64_t allocGuestMemory(uint64_t size);   // 64 KiB aligned; 0 = out of memory
    void setHeapStart(uint64_t addr) { heapNext_ = (addr + 0xFFFF) & ~0xFFFFull; }
    uint64_t ticks() const { return ticks_; }
    void setTicks(uint64_t t) { ticks_ = t; }

    void setPadEnabled(bool on) { padEnabled_ = on; }
    bool padEnabled() const { return padEnabled_; }
    void setPadButtons(uint32_t mask) { padButtons_ = mask; }
    uint32_t padButtons() const { return padButtons_; }
    void setDisplayBuffer(uint32_t offset, uint32_t width, uint32_t height, uint32_t pitch) {
        displayOffset_ = offset;
        displayWidth_ = width;
        displayHeight_ = height;
        displayPitch_ = pitch;
    }
    uint32_t displayWidth() const { return displayWidth_; }
    uint32_t displayHeight() const { return displayHeight_; }

    // Native log ring shown in the app's log screen.
    void log(const std::string& line);
    uint64_t gcmCallbackTrampoline() const { return gcmCbTramp_; }
    std::string logText() const;
    void clearLog();

    [[noreturn]] void halt(int code);

    // ---- cooperative PPU threads ------------------------------------------
    struct Thread {
        uint64_t id = 0;
        uint64_t entry = 0;
        uint64_t arg = 0;
        std::string name;
        std::string waitName;
        bool finished = false;
        bool detached = false;
        bool blocked = false;
        int kind = 0;            // 0 none, 1 sleep, 2 mutex, 3 cond, 4 join, 5 sem, 6 event
        uint64_t waitObj = 0;
        uint64_t wakeTick = ~0ull;
        uint64_t pendingLock = 0;
        uint64_t waitBuf = 0;
        uint64_t waitA = 0;
        uint64_t waitB = 0;
        bool timedOut = false;
        const char* lastOp = "";
        uint64_t opCount = 0;
        uint64_t exitStatus = 0;
        PpuState st;
        PpuState* state = nullptr;
        Runtime* owner = nullptr;
        FiberCtx ctx{};
        void* stack = nullptr;
        size_t stackSize = 0;
    };
    Runtime();
    ~Runtime();
    uint64_t currentThreadId() const { return cur_ ? cur_->id : 1; }
    uint64_t createThread(uint64_t entry, uint64_t arg, uint64_t prio, uint64_t stackSize,
                          uint64_t flags, const std::string& name);
    [[noreturn]] void exitCurrentThread(int code);
    void yieldThread();
    void wakeAllBlocked();
    void sleepThread(uint64_t usec);
    void lwmutexLock(uint64_t lw);
    void lwmutexUnlock(uint64_t lw);
    void lwcondWait(uint64_t lwc, uint64_t timeoutUsec);
    void lwcondSignal(uint64_t lwc, bool all);
    void joinThread(uint64_t id, uint64_t statusAddr);
    void detachThread(uint64_t id);
    int threadPriority(uint64_t id);
    // Event queues / ports / flags / semaphores / mutexes (LV2 IPC objects).
    uint64_t createEventQueue(uint32_t size, uint32_t depth);
    void destroyEventQueue(uint64_t id);
    void drainEventQueue(uint64_t id, uint64_t numPtr);
    void eventQueueSend(uint64_t id, uint64_t d1, uint64_t d2, uint64_t d3);
    uint32_t eventQueueReceive(uint64_t id, uint64_t evPtr, uint64_t timeout);
    void eventQueueTryReceive(uint64_t id, uint64_t evPtr, uint64_t max, uint64_t numPtr);
    uint64_t createEventPort();
    void eventPortConnectLocal(uint64_t port, uint64_t eq);
    void eventPortSend(uint64_t port, uint64_t d1, uint64_t d2, uint64_t d3);
    uint64_t createEventFlag(uint64_t initBits);
    void eventFlagSet(uint64_t id, uint64_t bits);
    void eventFlagClear(uint64_t id, uint64_t bits);
    uint32_t eventFlagWait(uint64_t id, uint64_t pattern, uint32_t mode, uint64_t timeout, uint64_t resultPtr);
    void eventFlagTryWait(uint64_t id, uint64_t pattern, uint32_t mode, uint64_t resultPtr);
    void eventFlagGet(uint64_t id, uint64_t outPtr);
    uint64_t createSemaphore(uint32_t initial, uint32_t max);
    uint32_t semaphoreWait(uint64_t id, uint64_t timeout, uint64_t timeoutPtr);
    void semaphorePost(uint64_t id, uint32_t count);
    uint64_t createMutex(uint32_t initial, bool recursive);
    uint32_t mutexLock(uint64_t id, uint64_t timeout);
    void mutexUnlock(uint64_t id);
    uint64_t createCond();
    uint32_t condWait(uint64_t cond, uint64_t mutex, uint64_t timeout);
    void condSignal(uint64_t cond, bool all);

private:
    GuestMemory mem_;
    PpuState state_;
    std::unordered_map<uint64_t, GuestFn> funcs_;
    struct SyscallEntry {
        std::string name;
        SyscallFn fn;
    };
    std::unordered_map<uint64_t, SyscallEntry> syscalls_;
    Hle hle_;
    Rsx rsx_;
    uint64_t entry_ = 0;
    uint64_t heapNext_ = 0;
    uint64_t ticks_ = 0;
    bool padEnabled_ = false;
    uint32_t padButtons_ = 0;
    uint32_t displayOffset_ = 0;
    uint32_t displayWidth_ = 1280;
    uint32_t displayHeight_ = 720;
    uint32_t displayPitch_ = 1280 * 4;
    std::string error_;
    std::vector<std::pair<uint64_t, uint64_t>> trace_;  // (target, lr)
    mutable std::mutex logMutex_;
    std::deque<std::string> log_;
    // Added after the original layout so prebuilt lifted objects stay ABI compatible.
    struct HleTarget {
        std::string name;
        HleFn fn;
    };
    std::unordered_map<uint64_t, HleTarget> hleTargets_;
    std::vector<Ps3Import> imports_;
    uint64_t toc_ = 0;
    uint64_t gcmCbTramp_ = 0;
    bool importsBound_ = false;
    std::map<int, GuestFile> files_;
    std::set<std::string> dirs_;
    int nextFd_ = 3;
    // Thread scheduler state (appended to keep existing object layout stable).
    Thread* cur_ = nullptr;
    std::vector<Thread*> threads_;
    uint64_t nextThreadId_ = 2;
    int haltCode_ = 0;
    bool halt_ = false;
    FiberCtx schedCtx_{};
    void threadMain(Thread* t);
    int schedulerLoop();
    bool canTakeLw(Thread* t, uint64_t lw);
    void takeLw(Thread* t, uint64_t lw);
    Thread* pickLwWaiter(uint64_t lw);
    void releaseLw(Thread* t, uint64_t lw);
    void blockCurrent(int kind, uint64_t obj, uint64_t deadline, uint64_t pendingLock);
    struct GuestEvent { uint64_t d1 = 0, d2 = 0, d3 = 0; };
    struct EventQueue { std::deque<GuestEvent> q; uint32_t size = 0, depth = 0; };
    std::map<uint64_t, EventQueue> eventQueues_;
    std::map<uint64_t, uint64_t> eventPorts_;
    std::map<uint64_t, uint64_t> eventFlagBits_;
    std::map<uint64_t, uint32_t> semCounts_;
    struct MutexState { uint64_t owner = 0; uint32_t count = 0; bool recursive = false; };
    std::map<uint64_t, MutexState> mutexes_;
    uint64_t nextSyncId_ = 1;
    void writeEvent(uint64_t addr, const GuestEvent& ev);
public:
    void dispatchThread(Thread* t);
private:
};

}  // namespace port
