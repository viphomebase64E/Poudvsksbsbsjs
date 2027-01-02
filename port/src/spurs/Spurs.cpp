#include "spurs/Spurs.h"

#include <cstdio>
#include <cstring>

#include "runtime/GuestMemory.h"
#include "runtime/PpuState.h"
#include "runtime/Runtime.h"

namespace port {

namespace {

// SPURS taskset layout in guest memory (CellSpursTaskset, big-endian).
constexpr uint32_t TS_RUNNING = 0x00;
constexpr uint32_t TS_READY = 0x10;
constexpr uint32_t TS_PENDING_READY = 0x20;
constexpr uint32_t TS_ENABLED = 0x30;
constexpr uint32_t TS_SIGNALLED = 0x40;
constexpr uint32_t TS_WAITING = 0x50;
constexpr uint32_t TS_SPURS = 0x60;       // be u64
constexpr uint32_t TS_ARGS = 0x68;        // be u64
constexpr uint32_t TS_LAST_SCHED = 0x73;  // u8
constexpr uint32_t TS_WID = 0x74;         // be u32
constexpr uint32_t TS_TASKINFO = 0x80;    // TaskInfo[128], 48 bytes each
constexpr uint32_t TS_TASKINFO_SIZE = 48;
constexpr uint32_t TS_SIZE_FIELD = 0x1890;
constexpr uint32_t TS_EVENT_FLAG_ID1 = 0x1898;
constexpr uint32_t TS_EVENT_FLAG_ID2 = 0x189C;
constexpr uint32_t TS_STRUCT_SIZE = 0x1900;

// SpursTasksetContext planted in the task's local store.
constexpr uint32_t LS_CTX = 0x2700;
constexpr uint32_t LS_CTX_TASKINFO = 0x2780;
constexpr uint32_t LS_CTX_TASKSET_PTR = 0x27B8;  // be u64 taskset EA
constexpr uint32_t LS_CTX_KERNEL_MGMT = 0x27C0;
constexpr uint32_t LS_CTX_SYSCALL_ADDR = 0x27C4;  // PM syscall entry (0xA70)
constexpr uint32_t LS_CTX_SPU_NUM = 0x27CC;
constexpr uint32_t LS_CTX_DMA_TAG = 0x27D0;
constexpr uint32_t LS_CTX_TASK_ID = 0x27D4;
constexpr uint32_t LS_MODULE_ID = 0x2840;
constexpr uint32_t LS_SAVED_EVENT_MASK = 0x2FB4;
constexpr uint32_t LS_TASKSET_MGMT = 0x2FB8;
constexpr uint32_t kPmSyscallAddr = 0xA70;

// Task syscall numbers (task branches to LS 0xA70 with r3 & 0xF).
constexpr uint32_t kSyscallExit = 0;
constexpr uint32_t kSyscallYield = 1;
constexpr uint32_t kSyscallWaitSignal = 2;
constexpr uint32_t kSyscallPoll = 3;
constexpr uint32_t kSyscallRecvWklFlag = 4;

constexpr int kBlockedParked = 100;  // parked in WAIT_SIGNAL, not a channel

// SPURS task/status return codes (CellSpursTaskError).
constexpr uint32_t kSpursAgain = 0x80410901u;
constexpr uint32_t kSpursInval = 0x80410902u;
constexpr uint32_t kSpursNomem = 0x80410904u;
constexpr uint32_t kSpursNoexec = 0x80410907u;
constexpr uint32_t kSpursPerm = 0x80410909u;
constexpr uint32_t kSpursBusy = 0x8041090Au;
constexpr uint32_t kSpursStat = 0x8041090Fu;
constexpr uint32_t kSpursAlign = 0x80410910u;
constexpr uint32_t kSpursNull = 0x80410911u;

// CellSpursEventFlag: 128-byte big-endian line shared with the SPU task.
constexpr uint32_t EF_EVENTS = 0x00;
constexpr uint32_t EF_SPU_PENDING_RECV = 0x02;
constexpr uint32_t EF_PPU_WAIT_MASK = 0x04;
constexpr uint32_t EF_PPU_WAIT_SLOTMODE = 0x06;
constexpr uint32_t EF_PPU_PENDING_RECV = 0x07;
constexpr uint32_t EF_SPU_USED_SLOTS = 0x08;
constexpr uint32_t EF_SPU_WAIT_MODE = 0x0A;
constexpr uint32_t EF_SPU_PORT = 0x0C;
constexpr uint32_t EF_IS_IWL = 0x0D;
constexpr uint32_t EF_DIRECTION = 0x0E;
constexpr uint32_t EF_CLEAR_MODE = 0x0F;
constexpr uint32_t EF_SPU_WAIT_MASK = 0x10;
constexpr uint32_t EF_PENDING_RECV_EVENTS = 0x30;
constexpr uint32_t EF_WAITING_TASK_ID = 0x50;
constexpr uint32_t EF_ADDR = 0x70;  // be u64 taskset (or spurs) EA

// CellSpursLFQueue: 128-byte big-endian line (CellSyncLFQueue layout).
constexpr uint32_t LQ_POP_DONE = 0x00;
constexpr uint32_t LQ_POP_MASK = 0x02;
constexpr uint32_t LQ_POP_NEXT = 0x06;
constexpr uint32_t LQ_PUSH_DONE = 0x08;
constexpr uint32_t LQ_PUSH_MASK = 0x0A;
constexpr uint32_t LQ_PUSH_WAIT = 0x0C;
constexpr uint32_t LQ_PUSH_NEXT = 0x0E;
constexpr uint32_t LQ_SIZE = 0x10;
constexpr uint32_t LQ_DEPTH = 0x14;
constexpr uint32_t LQ_BUFFER = 0x18;  // be u64
constexpr uint32_t LQ_PORT = 0x20;
constexpr uint32_t LQ_DIR = 0x24;
constexpr uint32_t LQ_V1 = 0x28;
constexpr uint32_t LQ_INIT = 0x2C;
constexpr uint32_t LQ_PUSH_RING = 0x30;
constexpr uint32_t LQ_PUSH_IDS = 0x32;
constexpr uint32_t LQ_POP_RING = 0x50;
constexpr uint32_t LQ_POP_IDS = 0x52;
constexpr uint32_t LQ_SIGNAL = 0x70;  // be u64 owner EA
constexpr uint32_t LQ_V2 = 0x78;
constexpr uint32_t LQ_EQ = 0x7C;
constexpr uint32_t LQ_NO_PORT = 0xFFFFFFFFu;
constexpr uint32_t LQ_RING_SPAN = 30;
constexpr uint32_t LQ_INIT_DONE = 2;

struct TaskCtx {
    PpuState* s = nullptr;
    Spurs* spurs = nullptr;
    uint32_t tasksetEa = 0;
    uint32_t taskId = 0;
};

void outMboxCb(void* user, SpuState& spu, uint32_t value, bool interrupt) {
    TaskCtx* c = static_cast<TaskCtx*>(user);
    (void)spu;
    char b[160];
    std::snprintf(b, sizeof b, "spu: task %u %s 0x%08X", c->taskId, interrupt ? "out-intr-mailbox" : "out-mailbox",
                  value);
    c->spurs->logLine(*c->s, b);
}

bool stopCb(void* user, uint32_t code) {
    TaskCtx* c = static_cast<TaskCtx*>(user);
    char b[96];
    std::snprintf(b, sizeof b, "spu: task %u stop 0x%X", c->taskId, code);
    c->spurs->logLine(*c->s, b);
    return false;
}

bool branchCb(void* user, SpuState& spu, uint32_t target) {
    TaskCtx* c = static_cast<TaskCtx*>(user);
    if (target != kPmSyscallAddr) return false;
    const uint32_t raw = spu.gpr[3][0];
    const uint32_t num = raw & 0x0Fu;
    const uint32_t ret = spu.gpr[0][0] & 0x3FFFCu;  // bisl wrote the link into r0
    char b[160];
    std::snprintf(b, sizeof b, "spu: task %u taskset syscall num=%u raw=0x%X r4=0x%X", c->taskId, num, raw,
                  spu.gpr[4][0]);
    c->spurs->logLine(*c->s, b);
    switch (num) {
        case kSyscallExit:
            spu.gpr[3][0] = 0;
            spu.pc = ret;
            spu.stopped = true;
            spu.stopCode = 0xFFF0;  // task exit
            break;
        case kSyscallWaitSignal:
            if (c->spurs->consumeSignal(*c->s, c->tasksetEa, c->taskId)) {
                spu.gpr[3][0] = 0;
                spu.pc = ret;
            } else {
                // Park: re-execute the caller's branch to the syscall on wake,
                // so keep the raw syscall word in r3 for that re-execution.
                spu.gpr[3][0] = raw;
                spu.blockedChannel = kBlockedParked;
                spu.pc = (ret - 4) & 0x3FFFCu;
            }
            break;
        case kSyscallYield:
        case kSyscallPoll:
        case kSyscallRecvWklFlag:
        default:
            spu.gpr[3][0] = 0;
            spu.pc = ret;
            break;
    }
    return true;
}

inline uint32_t readGuestWord(GuestMemory& mem, uint32_t addr) {
    try {
        return mem.r32(addr);
    } catch (...) {
        return 0;
    }
}
inline void writeGuestWord(GuestMemory& mem, uint32_t addr, uint32_t v) {
    try {
        mem.w32(addr, v);
    } catch (...) {
    }
}
inline uint16_t readGuestHalf(GuestMemory& mem, uint32_t addr) {
    try {
        return static_cast<uint16_t>((static_cast<uint16_t>(mem.r8(addr)) << 8) | mem.r8(addr + 1));
    } catch (...) {
        return 0;
    }
}
inline void writeGuestHalf(GuestMemory& mem, uint32_t addr, uint16_t v) {
    try {
        mem.w8(addr, static_cast<uint8_t>(v >> 8));
        mem.w8(addr + 1, static_cast<uint8_t>(v));
    } catch (...) {
    }
}
inline uint8_t readGuestByte(GuestMemory& mem, uint32_t addr) {
    try {
        return mem.r8(addr);
    } catch (...) {
        return 0;
    }
}
inline void writeGuestByte(GuestMemory& mem, uint32_t addr, uint8_t v) {
    try {
        mem.w8(addr, v);
    } catch (...) {
    }
}

inline void ls32(SpuState& spu, uint32_t off, uint32_t v) {
    spu.ls[off + 0] = static_cast<uint8_t>(v >> 24);
    spu.ls[off + 1] = static_cast<uint8_t>(v >> 16);
    spu.ls[off + 2] = static_cast<uint8_t>(v >> 8);
    spu.ls[off + 3] = static_cast<uint8_t>(v);
}

unsigned leadOnes16(unsigned m) {
    unsigned n = 0;
    while (n < 16 && (m & (0x8000u >> n))) n++;
    return n;
}

}  // namespace

void Spurs::logLine(PpuState& s, const std::string& line) {
    if (s.rt) s.rt->log(line);
    std::fprintf(stderr, "SPURS %s\n", line.c_str());
}

bool Spurs::consumeSignal(PpuState& s, uint32_t tasksetEa, uint32_t taskId) {
    auto it = tasksets_.find(tasksetEa);
    if (it == tasksets_.end() || taskId >= 128) return false;
    const uint32_t off = TS_SIGNALLED + (taskId / 32) * 4;
    const uint32_t mask = 0x80000000u >> (taskId % 32);
    GuestMemory& mem = s.rt->mem();
    const uint32_t guest = readGuestWord(mem, tasksetEa + off);
    std::unique_ptr<SpuState>* sp = nullptr;
    for (auto& kv : it->second.tasks) {
        if (kv.second.used && kv.second.id == taskId && kv.second.spu) sp = &kv.second.spu;
    }
    bool pending = (guest & mask) != 0;
    if (sp != nullptr) {
        const uint32_t lsOff = LS_CTX + off;
        const uint32_t lsWord = (static_cast<uint32_t>((*sp)->ls[lsOff]) << 24) |
                                (static_cast<uint32_t>((*sp)->ls[lsOff + 1]) << 16) |
                                (static_cast<uint32_t>((*sp)->ls[lsOff + 2]) << 8) | (*sp)->ls[lsOff + 3];
        if (lsWord & mask) pending = true;
        ls32(**sp, lsOff, lsWord & ~mask);
    }
    if (!pending) return false;
    writeGuestWord(mem, tasksetEa + off, guest & ~mask);
    return true;
}

const SpuState* Spurs::taskSpu(uint32_t tasksetEa, uint32_t taskId) const {
    auto it = tasksets_.find(tasksetEa);
    if (it == tasksets_.end()) return nullptr;
    auto tit = it->second.tasks.find(taskId);
    if (tit == it->second.tasks.end() || !tit->second.used || !tit->second.spu) return nullptr;
    return tit->second.spu.get();
}

std::string Spurs::taskStatus(uint32_t tasksetEa, uint32_t taskId) const {
    auto it = tasksets_.find(tasksetEa);
    if (it == tasksets_.end()) return "none";
    auto tit = it->second.tasks.find(taskId);
    if (tit == it->second.tasks.end() || !tit->second.used) return "none";
    return tit->second.lastStatus;
}

void Spurs::runTask(PpuState& s, Taskset& ts, Task& t) {
    if (!t.spu) return;
    SpuState& spu = *t.spu;
    t.everRan = true;

    TaskCtx ctx;
    ctx.s = &s;
    ctx.spurs = this;
    ctx.tasksetEa = t.tasksetEa;
    ctx.taskId = t.id;

    SpuHost host;
    host.mem = &s.rt->mem();
    host.user = &ctx;
    host.onOutMbox = &outMboxCb;
    host.onStop = &stopCb;
    host.onBranch = &branchCb;

    const SpuRunStatus st = spu.run(host, 200000);
    const char* stName = st == SpuRunStatus::Stopped    ? "stopped"
                         : st == SpuRunStatus::Blocked  ? "blocked"
                         : st == SpuRunStatus::Error    ? "error"
                                                        : "step-limit";
    char b[280];
    if (st == SpuRunStatus::Error) {
        std::snprintf(b, sizeof b, "task %u (taskset 0x%X): %s pc=0x%04X: %s", t.id, ts.spursEa, stName, spu.pc,
                      spu.error.c_str());
        t.lastStatus = "error";
    } else {
        std::snprintf(b, sizeof b,
                      "task %u (taskset 0x%X): %s pc=0x%04X steps=%llu dma=%d mbox=0x%X intr=0x%X stop=0x%X ch=%d", t.id,
                      ts.spursEa, stName, spu.pc, static_cast<unsigned long long>(spu.steps), spu.dmaTransfers,
                      spu.outMbox, spu.outIntrMbox, spu.stopCode, spu.blockedChannel);
        t.lastStatus = stName;
    }
    logLine(s, b);
    (void)TS_LAST_SCHED;
}

void Spurs::signalTask(PpuState& s, uint32_t tasksetEa, uint32_t taskId) {
    auto it = tasksets_.find(tasksetEa);
    if (it == tasksets_.end() || taskId >= 128) return;
    Taskset& ts = it->second;
    // Set the signalled bit in the guest taskset and in the task's LS mirror.
    const uint32_t off = TS_SIGNALLED + (taskId / 32) * 4;
    const uint32_t mask = 0x80000000u >> (taskId % 32);
    GuestMemory& mem = s.rt->mem();
    writeGuestWord(mem, tasksetEa + off, readGuestWord(mem, tasksetEa + off) | mask);
    auto tit = ts.tasks.find(taskId);
    if (tit != ts.tasks.end() && tit->second.used && tit->second.spu) {
        Task& t = tit->second;
        ls32(*t.spu, LS_CTX + off, readGuestWord(mem, tasksetEa + off));
        char b[128];
        std::snprintf(b, sizeof b, "signal task %u (taskset 0x%X)", taskId, tasksetEa);
        logLine(s, b);
        // Wake a task parked on the inbound mailbox or in WAIT_SIGNAL.
        if (t.lastStatus == "blocked") {
            if (t.spu->blockedChannel == 29) t.spu->pushInMbox(1);
            runTask(s, ts, t);
        }
    }
}

void Spurs::pump(PpuState& s) {
    for (auto& kv : tasksets_) {
        Taskset& ts = kv.second;
        for (auto& tkv : ts.tasks) {
            Task& t = tkv.second;
            if (!t.used || !t.spu) continue;
            if (!t.everRan) {
                runTask(s, ts, t);
            } else if (t.lastStatus == "blocked") {
                // Wake only on real new input: a mailbox value (channel 29) or
                // a pending SIGNALLED bit for a WAIT_SIGNAL-parked task.
                bool wake = false;
                if (t.spu->blockedChannel == kBlockedParked) {
                    const uint32_t off = LS_CTX + TS_SIGNALLED + (t.id / 32) * 4;
                    const uint32_t w = (static_cast<uint32_t>(t.spu->ls[off]) << 24) |
                                       (static_cast<uint32_t>(t.spu->ls[off + 1]) << 16) |
                                       (static_cast<uint32_t>(t.spu->ls[off + 2]) << 8) | t.spu->ls[off + 3];
                    wake = (w & (0x80000000u >> (t.id % 32))) != 0;
                } else {
                    wake = !t.spu->inMboxEmpty();
                }
                if (wake) runTask(s, ts, t);
            }
        }
    }
}

bool Spurs::handle(const std::string& name, PpuState& s) {
    GuestMemory& mem = s.rt->mem();
    const uint32_t r3 = static_cast<uint32_t>(s.gpr[3]);
    const uint32_t r4 = static_cast<uint32_t>(s.gpr[4]);
    const uint32_t r5 = static_cast<uint32_t>(s.gpr[5]);
    const uint32_t r6 = static_cast<uint32_t>(s.gpr[6]);
    const uint32_t r7 = static_cast<uint32_t>(s.gpr[7]);
    const uint32_t r8 = static_cast<uint32_t>(s.gpr[8]);
    const uint32_t r9 = static_cast<uint32_t>(s.gpr[9]);

    auto ok = [&](uint32_t code) {
        s.gpr[3] = code;
        return true;
    };
    auto nameStr = [&](uint32_t ea) -> std::string {
        std::string out;
        if (!ea) return out;
        for (int i = 0; i < 32; i++) {
            uint8_t c = 0;
            try {
                c = mem.r8(ea + i);
            } catch (...) {
                break;
            }
            if (!c) break;
            out.push_back(static_cast<char>(c));
        }
        return out;
    };

    // ---- attributes ----------------------------------------------------
    if (name == "_cellSpursAttributeInitialize" || name == "_cellSpursTasksetAttributeInitialize" ||
        name == "cellSpursAttributeSetNamePrefix" || name == "cellSpursAttributeEnableSpuPrintfIfAvailable" ||
        name == "cellSpursAttributeSetSpuThreadGroupType" || name == "cellSpursTasksetAttributeSetName" ||
        name == "cellSpursTasksetAttributeSetTasksetSize" || name == "cellSpursAttributeSetName" ||
        name == "cellSpursTasksetAttributeEnableSpuPrintfIfAvailable") {
        char b[200];
        const std::string nm = nameStr(r4);
        std::snprintf(b, sizeof b, "%s r3=0x%X r4=0x%X r5=0x%X r6=0x%X%s%s", name.c_str(), r3, r4, r5, r6,
                      nm.empty() ? "" : " name=", nm.c_str());
        logLine(s, b);
        return ok(0);
    }

    // ---- SPURS instance ------------------------------------------------
    if (name == "cellSpursInitializeWithAttribute" || name == "cellSpursInitialize") {
        uint32_t nSpus = r4 ? readGuestWord(mem, r4) : 5;
        if (nSpus < 1 || nSpus > 8) nSpus = 5;
        spurs_[r3] = nSpus;
        char b[128];
        std::snprintf(b, sizeof b, "%s spurs=0x%X attr=0x%X nSpus=%u -> OK", name.c_str(), r3, r4, nSpus);
        logLine(s, b);
        return ok(0);
    }
    if (name == "cellSpursGetNumSpuThread") {
        auto it = spurs_.find(r3);
        if (r4) writeGuestWord(mem, r4, it == spurs_.end() ? 5 : it->second);
        return ok(0);
    }
    if (name == "cellSpursFinalize") {
        spurs_.erase(r3);
        // Tasksets are keyed by taskset EA; drop the ones owned by this spurs.
        for (auto it = tasksets_.begin(); it != tasksets_.end();) {
            if (it->second.spursEa == r3) {
                const uint32_t tsEa = it->first;
                for (auto fit = flags_.begin(); fit != flags_.end();) {
                    if (fit->second.tasksetEa == tsEa) fit = flags_.erase(fit);
                    else ++fit;
                }
                it = tasksets_.erase(it);
            } else {
                ++it;
            }
        }
        return ok(0);
    }

    // ---- taskset -------------------------------------------------------
    if (name == "cellSpursCreateTasksetWithAttribute" || name == "cellSpursCreateTaskset") {
        // (CellSpurs* spurs, CellSpursTaskset* taskset, const attr*)
        if (spurs_.count(r3) == 0) {
            logLine(s, "createTaskset: unknown spurs pointer 0x" + std::to_string(r3));
            return ok(kSpursStat);
        }
        if (!r4) return ok(kSpursNull);
        Taskset ts;
        ts.used = true;
        ts.spursEa = r3;
        // Bitsets (running/ready/pending_ready/enabled/signalled/waiting).
        for (uint32_t off = 0; off < 0x60; off += 4) writeGuestWord(mem, r4 + off, 0);
        writeGuestWord(mem, r4 + TS_SPURS + 0, 0);       // spurs be u64 hi
        writeGuestWord(mem, r4 + TS_SPURS + 4, r3);      // spurs be u64 lo
        writeGuestWord(mem, r4 + TS_ARGS + 0, 0);
        writeGuestWord(mem, r4 + TS_ARGS + 4, 0);
        writeGuestWord(mem, r4 + 0x70, 0);               // enable_clear_ls/wkl_flag_wait/last_sched
        writeGuestWord(mem, r4 + TS_WID, 0);             // workload id
        writeGuestWord(mem, r4 + 0x78, 0);
        writeGuestWord(mem, r4 + 0x7C, 0);
        writeGuestWord(mem, r4 + TS_SIZE_FIELD, TS_STRUCT_SIZE);
        writeGuestWord(mem, r4 + TS_EVENT_FLAG_ID1, 0);
        writeGuestWord(mem, r4 + TS_EVENT_FLAG_ID2, 0);
        tasksets_[r4] = std::move(ts);
        char b[128];
        std::snprintf(b, sizeof b, "%s spurs=0x%X taskset=0x%X -> OK", name.c_str(), r3, r4);
        logLine(s, b);
        return ok(0);
    }
    if (name == "cellSpursShutdownTaskset" || name == "cellSpursJoinTaskset") {
        auto it = tasksets_.find(r3);
        if (it != tasksets_.end()) {
            it->second.tasks.clear();
            if (name == "cellSpursJoinTaskset") {
                for (auto fit = flags_.begin(); fit != flags_.end();) {
                    if (fit->second.tasksetEa == r3) fit = flags_.erase(fit);
                    else ++fit;
                }
                tasksets_.erase(it);
            }
        }
        return ok(0);
    }

    // ---- tasks ---------------------------------------------------------
    if (name == "cellSpursCreateTask") {
        // (taskset, CellSpursTaskId* taskId, void* elf, void* context,
        //  u32 sizeContext, u64 lsPattern, CellSpursTaskArgument* arg)
        auto it = tasksets_.find(r3);
        if (it == tasksets_.end()) {
            logLine(s, "createTask: unknown taskset 0x" + std::to_string(r3));
            return ok(kSpursStat);
        }
        Taskset& ts = it->second;
        while (ts.nextId < 128 && ts.tasks.count(ts.nextId)) ts.nextId++;
        if (ts.nextId >= 128) {
            logLine(s, "createTask: taskset 0x" + std::to_string(r3) + " is full (128 tasks)");
            return ok(kSpursNomem);
        }
        // Load the SPU ELF before touching the taskset bookkeeping, so a bad
        // image returns an error instead of consuming a task id.
        auto spu = std::make_unique<SpuState>();
        uint32_t entry = 0;
        std::string err;
        const bool loaded = spu->loadGuestElf(mem, r5, kSpuLsSize, entry, err);
        if (!loaded) {
            char b[300];
            std::snprintf(b, sizeof b, "createTask taskset=0x%X elf=0x%X: SPU ELF load failed:%s%s", r3, r5,
                          err.empty() ? "" : " ", err.c_str());
            logLine(s, b);
            return ok(kSpursNoexec);
        }
        const uint32_t id = ts.nextId++;

        Task& t = ts.tasks[id];
        t.used = true;
        t.id = id;
        t.tasksetEa = r3;
        t.elfEa = r5;
        if (r9) {
            for (int i = 0; i < 4; i++) t.arg[i] = readGuestWord(mem, r9 + static_cast<uint32_t>(i) * 4);
        }
        if (r4) writeGuestWord(mem, r4, id);

        // TaskInfo entry in the taskset: args(16), elf(be u64), context(be u64),
        // lsPattern(16). The ELF/context EAs are stored in the low words.
        const uint32_t info = r3 + TS_TASKINFO + id * TS_TASKINFO_SIZE;
        for (int i = 0; i < 4; i++) writeGuestWord(mem, info + static_cast<uint32_t>(i) * 4, t.arg[i]);
        writeGuestWord(mem, info + 0x10, 0);
        writeGuestWord(mem, info + 0x14, r5);  // elf EA
        writeGuestWord(mem, info + 0x18, 0);
        writeGuestWord(mem, info + 0x1C, r6);  // context EA
        for (int i = 0; i < 4; i++)
            writeGuestWord(mem, info + 0x20 + static_cast<uint32_t>(i) * 4,
                           r8 ? readGuestWord(mem, r8 + static_cast<uint32_t>(i) * 4) : 0);

        t.spu = std::move(spu);
        char b[300];
        std::snprintf(b, sizeof b,
                      "createTask taskset=0x%X id=%u elf=0x%X ctx=0x%X ctxSize=0x%X lsPat=0x%X arg=[%08X %08X %08X %08X] "
                      "spuElf=yes entry=0x%X",
                      r3, id, r5, r6, r7, r8, t.arg[0], t.arg[1], t.arg[2], t.arg[3], entry);
        logLine(s, b);
        SpuState& spuRef = *t.spu;

        // SpursTasksetContext at LS 0x2700: copy the taskset header mirror
        // (bitsets + spurs/args/wid), then the TaskInfo at 0x2780.
        for (uint32_t off = 0; off < 0x80; off += 4) ls32(spuRef, LS_CTX + off, readGuestWord(mem, r3 + off));
        for (uint32_t off = 0; off < TS_TASKINFO_SIZE; off += 4)
            ls32(spuRef, LS_CTX_TASKINFO + off, readGuestWord(mem, info + off));
        // Full-coverage LS pattern: this runtime gives each task its own whole
        // local store, so every LS block belongs to the task.
        for (uint32_t i = 0; i < 4; i++) ls32(spuRef, LS_CTX_TASKINFO + 0x20 + i * 4, 0xFFFFFFFFu);

        ls32(spuRef, LS_CTX_TASKSET_PTR + 0, 0);
        ls32(spuRef, LS_CTX_TASKSET_PTR + 4, r3);
        ls32(spuRef, LS_CTX_KERNEL_MGMT, 0x100);
        ls32(spuRef, LS_CTX_SYSCALL_ADDR, kPmSyscallAddr);
        ls32(spuRef, LS_CTX_SPU_NUM, 0);
        ls32(spuRef, LS_CTX_DMA_TAG, 0);
        ls32(spuRef, LS_CTX_TASK_ID, id);
        for (int i = 0; i < 16; i++) spuRef.ls[LS_MODULE_ID + i] = (i & 1) ? 'K' : 'T';
        ls32(spuRef, 0x2FB0, 0xFFFFFFFFu);
        ls32(spuRef, LS_SAVED_EVENT_MASK, 0x400);
        ls32(spuRef, LS_TASKSET_MGMT, LS_CTX);
        ls32(spuRef, LS_TASKSET_MGMT + 4, 0x3000);

        // SPURS kernel context at LS 0x100.
        ls32(spuRef, 0x1C0, 0);
        ls32(spuRef, 0x1C4, ts.spursEa);  // spurs be u64
        ls32(spuRef, 0x1C8, 0);           // spuNum
        ls32(spuRef, 0x1CC, 0);           // dmaTagId
        ls32(spuRef, 0x1DC, readGuestWord(mem, r3 + TS_WID));
        for (int i = 0; i < 6; i++) spuRef.ls[0x1E4 + i] = (i & 1) ? 'K' : 'T';

        // SPURS leaf task start ABI: r1 = top of LS, r3 = the 16-byte task
        // argument (four words), r4 = {taskset args (d0), spurs EA (d1)} from
        // the taskset header mirror at LS 0x2760/0x2768.
        auto rdLs = [&](uint32_t off) -> uint32_t {
            return (static_cast<uint32_t>(spuRef.ls[off]) << 24) |
                   (static_cast<uint32_t>(spuRef.ls[off + 1]) << 16) |
                   (static_cast<uint32_t>(spuRef.ls[off + 2]) << 8) | spuRef.ls[off + 3];
        };
        spuRef.gpr[1][0] = 0x3FFF0u;
        for (int i = 0; i < 4; i++) spuRef.gpr[3][i] = rdLs(LS_CTX_TASKINFO + static_cast<uint32_t>(i) * 4);
        if (rdLs(0x2764) != 0) {
            spuRef.gpr[4][0] = rdLs(0x2768);  // taskset args hi
            spuRef.gpr[4][1] = rdLs(0x276C);  // taskset args lo
            spuRef.gpr[4][2] = rdLs(0x2760);  // spurs hi
            spuRef.gpr[4][3] = rdLs(0x2764);  // spurs lo (CellSpurs EA)
        }
        spuRef.pc = entry;

        // A SPURS task starts running as soon as it is created and then waits
        // for work: run it until it stops, blocks or uses its step budget.
        runTask(s, ts, t);
        return ok(0);
    }
    if (name == "cellSpursSendSignal" || name == "_cellSpursSendSignal") {
        signalTask(s, r3, r4 & 0x7F);
        return ok(0);
    }

    // ---- event flags ---------------------------------------------------
    // A CellSpursEventFlag is a 128-byte big-endian line shared with the SPU
    // task; the event bits at +0x00 are the source of truth.
    if (name == "_cellSpursEventFlagInitialize" || name == "cellSpursEventFlagInitialize") {
        // (CellSpurs* spurs, CellSpursTaskset* taskset, eventFlag, clearMode, direction)
        const uint32_t flagEa = r5;
        if (!flagEa) return ok(kSpursNull);
        if (flagEa & 0x7F) return ok(kSpursAlign);
        if (r6 > 1 || r7 > 3) return ok(kSpursInval);
        EventFlag& f = flags_[flagEa];
        f.used = true;
        f.tasksetEa = r4;
        f.clearMode = r6;
        f.direction = r7;
        if (s.rt) f.rtId = s.rt->createEventFlag(0);
        for (uint32_t off = 0; off < 128; off += 4) writeGuestWord(mem, flagEa + off, 0);
        writeGuestByte(mem, flagEa + EF_SPU_PORT, 0xFF);
        writeGuestByte(mem, flagEa + EF_IS_IWL, r4 == 0 ? 1 : 0);
        writeGuestByte(mem, flagEa + EF_DIRECTION, static_cast<uint8_t>(r7));
        writeGuestByte(mem, flagEa + EF_CLEAR_MODE, static_cast<uint8_t>(r6));
        writeGuestWord(mem, flagEa + EF_ADDR + 0, 0);
        writeGuestWord(mem, flagEa + EF_ADDR + 4, r4 ? r4 : r3);  // owning taskset (or spurs for IWL)
        char b[200];
        std::snprintf(b, sizeof b,
                      "%s spurs=0x%X taskset=0x%X flag=0x%X clearMode=%u direction=%u%s -> OK", name.c_str(), r3,
                      r4, flagEa, r6, r7, r4 == 0 ? " (IWL)" : "");
        logLine(s, b);
        return ok(0);
    }
    if (name == "cellSpursEventFlagAttachLv2EventQueue" || name == "cellSpursEventFlagDetachLv2EventQueue") {
        return ok(0);
    }
    if (name == "cellSpursEventFlagGetDirection") {
        // (eventFlag, CellSpursEventFlagDirection* out)
        if (!r3) return ok(kSpursNull);
        if (r3 & 0x7F) return ok(kSpursAlign);
        if (r4) {
            try {
                mem.w32(r4, readGuestByte(mem, r3 + EF_DIRECTION));
            } catch (...) {
            }
        }
        return ok(0);
    }
    if (name == "cellSpursEventFlagGetClearMode") {
        // (eventFlag, CellSpursEventFlagClearMode* out)
        if (!r3) return ok(kSpursNull);
        if (r3 & 0x7F) return ok(kSpursAlign);
        if (r4) {
            try {
                mem.w32(r4, readGuestByte(mem, r3 + EF_CLEAR_MODE));
            } catch (...) {
            }
        }
        return ok(0);
    }
    if (name == "cellSpursEventFlagGetTasksetAddress") {
        // (eventFlag, CellSpursTaskset** out) - be u64 taskset EA
        if (!r3) return ok(kSpursNull);
        if (r3 & 0x7F) return ok(kSpursAlign);
        if (r4) {
            writeGuestWord(mem, r4 + 0, 0);
            writeGuestWord(mem, r4 + 4, readGuestWord(mem, r3 + EF_ADDR + 4));
        }
        return ok(0);
    }
    if (name == "cellSpursEventFlagSet") {
        // (eventFlag, u16 bits)
        if (!r3) return ok(kSpursNull);
        if (r3 & 0x7F) return ok(kSpursAlign);
        auto it = flags_.find(r3);
        if (it == flags_.end()) return ok(kSpursStat);
        EventFlag& f = it->second;
        if (f.direction != 1 && f.direction != 3) return ok(kSpursPerm);  // SPU2PPU / ANY2ANY
        const uint16_t bits = static_cast<uint16_t>(r4 & 0xFFFFu);
        const uint16_t cur = readGuestHalf(mem, r3 + EF_EVENTS);
        writeGuestHalf(mem, r3 + EF_EVENTS, static_cast<uint16_t>(cur | bits));
        // Wake SPU tasks waiting on this flag (slots recorded in the line).
        const uint16_t usedSlots = readGuestHalf(mem, r3 + EF_SPU_USED_SLOTS);
        const uint16_t waitModes = readGuestHalf(mem, r3 + EF_SPU_WAIT_MODE);
        const uint32_t tasksetEa = readGuestWord(mem, r3 + EF_ADDR + 4);
        uint16_t pending = 0;
        for (int slot = 0; slot < 16; slot++) {
            const uint16_t bit = static_cast<uint16_t>(0x8000u >> slot);
            if (!(usedSlots & bit)) continue;
            const uint16_t mask = readGuestHalf(mem, r3 + EF_SPU_WAIT_MASK + static_cast<uint32_t>(slot) * 2);
            if (!mask) continue;
            const uint16_t ev = readGuestHalf(mem, r3 + EF_EVENTS);
            const uint16_t got = static_cast<uint16_t>(ev & mask);
            const bool andMode = (waitModes & bit) != 0;
            const bool ready = andMode ? (got == mask) : (got != 0);
            if (!ready) continue;
            writeGuestHalf(mem, r3 + EF_PENDING_RECV_EVENTS + static_cast<uint32_t>(slot) * 2, got);
            pending = static_cast<uint16_t>(pending | bit);
            if (f.clearMode == 0) {
                const uint16_t ev2 = readGuestHalf(mem, r3 + EF_EVENTS);
                writeGuestHalf(mem, r3 + EF_EVENTS, static_cast<uint16_t>(ev2 & ~got));
            }
            const uint8_t tid = readGuestByte(mem, r3 + EF_WAITING_TASK_ID + static_cast<uint32_t>(slot));
            if (tasksetEa) signalTask(s, tasksetEa, tid & 0x7F);
        }
        if (pending) {
            writeGuestHalf(mem, r3 + EF_SPU_PENDING_RECV,
                           static_cast<uint16_t>(readGuestHalf(mem, r3 + EF_SPU_PENDING_RECV) | pending));
        }
        // Wake a PPU thread blocked in cellSpursEventFlagWait.
        if (s.rt && f.rtId) s.rt->eventFlagSet(f.rtId, bits);
        char b[160];
        std::snprintf(b, sizeof b, "cellSpursEventFlagSet flag=0x%X bits=0x%X events=0x%X", r3, bits,
                      readGuestHalf(mem, r3 + EF_EVENTS));
        logLine(s, b);
        return ok(0);
    }
    if (name == "cellSpursEventFlagClear") {
        // (eventFlag, u16 bits)
        if (!r3) return ok(kSpursNull);
        if (r3 & 0x7F) return ok(kSpursAlign);
        auto it = flags_.find(r3);
        if (it == flags_.end()) return ok(kSpursStat);
        const uint16_t bits = static_cast<uint16_t>(r4 & 0xFFFFu);
        const uint16_t ev = readGuestHalf(mem, r3 + EF_EVENTS);
        writeGuestHalf(mem, r3 + EF_EVENTS, static_cast<uint16_t>(ev & ~bits));
        if (s.rt && it->second.rtId) s.rt->eventFlagClear(it->second.rtId, bits);
        return ok(0);
    }
    if (name == "cellSpursEventFlagWait" || name == "cellSpursEventFlagTryWait") {
        // (eventFlag, u16* bits, u8 mode): mode 0 = OR (any), 1 = AND (all)
        const bool tryOnly = name.find("Try") != std::string::npos;
        if (!r3 || !r4) return ok(kSpursNull);
        if (r3 & 0x7F) return ok(kSpursAlign);
        if (r5 > 1) return ok(kSpursInval);
        auto it = flags_.find(r3);
        if (it == flags_.end()) return ok(kSpursStat);
        EventFlag& f = it->second;
        if (f.direction != 1 && f.direction != 3) return ok(kSpursPerm);  // PPU waits in SPU2PPU / ANY2ANY
        const uint16_t pattern = readGuestHalf(mem, r4);
        if (!pattern) return ok(kSpursInval);
        const uint32_t mode = r5;
        auto ready = [&](uint16_t ev, uint16_t& got) -> bool {
            got = static_cast<uint16_t>(ev & pattern);
            return mode == 1 ? (got == pattern) : (got != 0);
        };
        uint16_t ev = readGuestHalf(mem, r3 + EF_EVENTS);
        uint16_t got = 0;
        bool satisfied = ready(ev, got);
        if (!satisfied && !tryOnly && s.rt && f.rtId) {
            // Block the PPU thread on the runtime event flag; runtime mode
            // 1 = any (OR), 0 = all (AND).
            const uint32_t rtMode = (mode == 0) ? 1u : 0u;
            const uint32_t wrc = s.rt->eventFlagWait(f.rtId, pattern, rtMode, 0, 0);
            if (wrc != 0) {
                char b[128];
                std::snprintf(b, sizeof b, "%s flag=0x%X wait failed rc=0x%X", name.c_str(), r3, wrc);
                logLine(s, b);
                return ok(wrc);
            }
            ev = readGuestHalf(mem, r3 + EF_EVENTS);
            satisfied = ready(ev, got);
        }
        if (!satisfied) {
            char b[160];
            std::snprintf(b, sizeof b, "%s flag=0x%X bits=0x%X mode=%u not signaled (events=0x%X) -> 0x%X",
                          name.c_str(), r3, pattern, mode, ev, tryOnly ? kSpursBusy : kSpursAgain);
            logLine(s, b);
            return ok(tryOnly ? kSpursBusy : kSpursAgain);
        }
        if (f.clearMode == 0) {  // AUTO clear the delivered bits
            writeGuestHalf(mem, r3 + EF_EVENTS, static_cast<uint16_t>(ev & ~got));
            if (s.rt && f.rtId) s.rt->eventFlagClear(f.rtId, got);
        }
        writeGuestHalf(mem, r4, got);
        char b[160];
        std::snprintf(b, sizeof b, "%s flag=0x%X bits=0x%X mode=%u -> bits=0x%X OK", name.c_str(), r3, pattern, mode,
                      got);
        logLine(s, b);
        return ok(0);
    }

    // ---- lock-free queues ----------------------------------------------
    if (name == "_cellSpursLFQueueInitialize" || name == "cellSpursLFQueueInitialize") {
        // (u32 owner, queue, buffer, size, depth, direction)
        if (!r4 || (r6 && !r5)) return ok(kSpursNull);
        if (r4 & 0x7F) return ok(kSpursAlign);
        if (r6 > 0x4000u || (r6 & 15u) || !r7 || r7 > 0x7FFFu || r8 > 3) return ok(kSpursInval);
        if (r5 & 15u) return ok(kSpursAlign);
        const uint32_t init = readGuestWord(mem, r4 + LQ_INIT);
        if (init) {
            // Already initialised: the same parameters are fine, anything else
            // is someone else's object.
            LfQueue& old = queues_[r4];
            if (old.used && old.owner == r3 && old.buffer == r5 && old.size == r6 && old.depth == r7 &&
                old.direction == r8) {
                return ok(0);
            }
            return ok(kSpursStat);
        }
        LfQueue& q = queues_[r4];
        q.used = true;
        q.owner = r3;
        q.buffer = r5;
        q.size = r6;
        q.depth = r7;
        q.direction = r8;
        q.pushCount = 0;
        q.popCount = 0;
        for (uint32_t off = 0; off < 0x80; off += 4) writeGuestWord(mem, r4 + off, 0);
        writeGuestWord(mem, r4 + LQ_SIZE, r6);
        writeGuestWord(mem, r4 + LQ_DEPTH, r7);
        writeGuestWord(mem, r4 + LQ_BUFFER + 0, 0);
        writeGuestWord(mem, r4 + LQ_BUFFER + 4, r5 | (r8 == 3 ? 1u : 0u));
        writeGuestWord(mem, r4 + LQ_DIR, r8);
        if (r8 == 3) {
            // ANY2ANY: two port bytes unset, rings marked unused.
            writeGuestByte(mem, r4 + LQ_PORT, 0xFF);
            writeGuestByte(mem, r4 + LQ_PORT + 1, 0xFF);
            writeGuestWord(mem, r4 + LQ_V1, 0xFFFFFFFFu);
            writeGuestWord(mem, r4 + LQ_PUSH_RING, 0xFFFF0000u);  // u16 0xFFFF at +0x30
            writeGuestWord(mem, r4 + LQ_POP_RING, 0xFFFF0000u);   // u16 0xFFFF at +0x50
        } else {
            writeGuestWord(mem, r4 + LQ_PORT, LQ_NO_PORT);
        }
        writeGuestWord(mem, r4 + LQ_SIGNAL + 0, 0);
        writeGuestWord(mem, r4 + LQ_SIGNAL + 4, r3);  // be u64 signal target (owner)
        writeGuestWord(mem, r4 + LQ_EQ, 0);
        writeGuestWord(mem, r4 + LQ_INIT, LQ_INIT_DONE);
        char b[200];
        std::snprintf(b, sizeof b, "%s owner=0x%X q=0x%X buf=0x%X size=0x%X depth=%u dir=%u -> OK", name.c_str(), r3,
                      r4, r5, r6, r7, r8);
        logLine(s, b);
        return ok(0);
    }
    if (name == "cellSpursLFQueueAttachLv2EventQueue" || name == "cellSpursLFQueueDetachLv2EventQueue") {
        return ok(0);
    }
    if (name == "_cellSpursLFQueuePushBody" || name == "cellSpursLFQueuePushBody") {
        // (queue, const void* entry, u32 isBlocking)
        if (!r3 || !r4) return ok(kSpursNull);
        if (r3 & 0x7F) return ok(kSpursAlign);
        if (r4 & 15) return ok(kSpursAlign);
        auto it = queues_.find(r3);
        if (it == queues_.end()) {
            logLine(s, "LFQueuePushBody: unknown queue 0x" + std::to_string(r3));
            return ok(kSpursStat);
        }
        LfQueue& q = it->second;
        if (q.direction != 2 && q.direction != 3) return ok(kSpursPerm);  // PPU2SPU / ANY2ANY
        if (readGuestWord(mem, r3 + LQ_INIT) != LQ_INIT_DONE) return ok(kSpursStat);
        const uint32_t depth = q.depth;
        const uint32_t span = depth * 2u;
        for (int attempt = 0; attempt < 2; attempt++) {
            const uint16_t popDone = readGuestHalf(mem, r3 + LQ_POP_DONE);
            const uint16_t done = readGuestHalf(mem, r3 + LQ_PUSH_DONE);
            const uint16_t mask = readGuestHalf(mem, r3 + LQ_PUSH_MASK);
            const uint16_t waiting = readGuestHalf(mem, r3 + LQ_PUSH_WAIT);
            const uint16_t next = readGuestHalf(mem, r3 + LQ_PUSH_NEXT);
            if (done != next || waiting) return ok(kSpursBusy);
            if ((next + span - popDone) % span >= depth) {
                // Full: let the SPU consumers run, then re-check once.
                if (attempt == 0) {
                    pump(s);
                    continue;
                }
                char b[128];
                std::snprintf(b, sizeof b, "LFQueuePushBody q=0x%X: queue full (depth=%u) -> 0x%X", r3, depth,
                              r5 ? kSpursBusy : kSpursAgain);
                logLine(s, b);
                return ok(r5 ? kSpursBusy : kSpursAgain);
            }
            const uint32_t slot = next;
            writeGuestHalf(mem, r3 + LQ_PUSH_NEXT, static_cast<uint16_t>((next + 1u) % span));
            const uint32_t src = r4;
            const uint32_t dst = q.buffer + (slot % depth) * q.size;
            try {
                for (uint32_t i = 0; i < q.size; i++) mem.w8(dst + i, mem.r8(src + i));
            } catch (...) {
            }
            // Complete the push: done moves over the finished run, mask keeps
            // finished slots after a gap.
            const uint32_t off = (slot + span - done) % span;
            const uint16_t m = static_cast<uint16_t>(mask | (off <= 15 ? (0x8000u >> off) : 0));
            const unsigned run = leadOnes16(m);
            const uint16_t newMask = run >= 16 ? 0 : static_cast<uint16_t>((m << run) & 0xFFFFu);
            const uint16_t newDone = static_cast<uint16_t>((done + run) % span);
            writeGuestHalf(mem, r3 + LQ_PUSH_MASK, newMask);
            writeGuestHalf(mem, r3 + LQ_PUSH_DONE, newDone);
            // Wake the first SPU consumer recorded in the push ring, if any.
            uint16_t ring = readGuestHalf(mem, r3 + LQ_PUSH_RING);
            const uint32_t rd = (ring >> 10) & 31u;
            const uint32_t wr = ring & 31u;
            if (rd != wr) {
                const uint32_t idx = rd >= 15 ? rd - 15 : rd;
                const uint32_t tid = readGuestHalf(mem, r3 + LQ_PUSH_IDS + 2u * idx);
                const uint32_t newRd = (rd + 1u) % LQ_RING_SPAN;
                ring = static_cast<uint16_t>((ring & 0x83FFu) | (newRd << 10));
                writeGuestHalf(mem, r3 + LQ_PUSH_RING, ring);
                const uint32_t owner = readGuestWord(mem, r3 + LQ_SIGNAL + 4);
                if (owner) {
                    bool done = false;
                    for (auto& kv : tasksets_) {
                        if (kv.second.spursEa == owner || kv.second.spursEa + 1 == owner) {
                            signalTask(s, kv.first, tid & 0x7F);
                            done = true;
                            break;
                        }
                    }
                    if (!done) {
                        // Fall back: wake any task with this id across all tasksets.
                        for (auto& kv : tasksets_) {
                            auto tit = kv.second.tasks.find(tid & 0x7F);
                            if (tit != kv.second.tasks.end() && tit->second.used && tit->second.spu) {
                                if (tit->second.spu->blockedChannel == 29) tit->second.spu->pushInMbox(1);
                                signalTask(s, kv.first, tid & 0x7F);
                                done = true;
                                break;
                            }
                        }
                    }
                    if (!done) pump(s);
                }
            }
            q.pushCount++;
            char b[160];
            std::snprintf(b, sizeof b, "LFQueuePushBody q=0x%X entry=0x%X size=0x%X slot=%u pushes=%u blocking=%u",
                          r3, r4, q.size, slot, q.pushCount, r5);
            logLine(s, b);
            pump(s);
            return ok(0);
        }
        return ok(kSpursAgain);
    }
    if (name == "_cellSpursLFQueuePopBody" || name == "cellSpursLFQueuePopBody") {
        // (queue, void* entry, u32 isBlocking)
        if (!r3 || !r4) return ok(kSpursNull);
        if (r3 & 0x7F) return ok(kSpursAlign);
        if (r4 & 15) return ok(kSpursAlign);
        auto it = queues_.find(r3);
        if (it == queues_.end()) {
            logLine(s, "LFQueuePopBody: unknown queue 0x" + std::to_string(r3));
            return ok(kSpursStat);
        }
        LfQueue& q = it->second;
        if (q.direction != 1 && q.direction != 3) return ok(kSpursPerm);  // SPU2PPU / ANY2ANY
        if (readGuestWord(mem, r3 + LQ_INIT) != LQ_INIT_DONE) return ok(kSpursStat);
        const uint32_t depth = q.depth;
        const uint32_t span = depth * 2u;
        for (int attempt = 0; attempt < 2; attempt++) {
            const uint16_t pushDone = readGuestHalf(mem, r3 + LQ_PUSH_DONE);
            const uint16_t popDone = readGuestHalf(mem, r3 + LQ_POP_DONE);
            const uint16_t popMask = readGuestHalf(mem, r3 + LQ_POP_MASK);
            const uint16_t popNext = readGuestHalf(mem, r3 + LQ_POP_NEXT);
            if (popDone != popNext) return ok(kSpursBusy);
            if ((pushDone + span - popNext) % span == 0) {
                // Empty: let the SPU producers run, then re-check once.
                if (attempt == 0) {
                    pump(s);
                    continue;
                }
                char b[128];
                std::snprintf(b, sizeof b, "LFQueuePopBody q=0x%X: queue empty -> 0x%X", r3,
                              r5 ? kSpursBusy : kSpursAgain);
                logLine(s, b);
                return ok(r5 ? kSpursBusy : kSpursAgain);
            }
            const uint32_t slot = popNext;
            writeGuestHalf(mem, r3 + LQ_POP_NEXT, static_cast<uint16_t>((popNext + 1u) % span));
            const uint32_t src = q.buffer + (slot % depth) * q.size;
            const uint32_t dst = r4;
            try {
                for (uint32_t i = 0; i < q.size; i++) mem.w8(dst + i, mem.r8(src + i));
            } catch (...) {
            }
            const uint32_t off = (slot + span - popDone) % span;
            const uint16_t m = static_cast<uint16_t>(popMask | (off <= 15 ? (0x8000u >> off) : 0));
            const unsigned run = leadOnes16(m);
            const uint16_t newMask = run >= 16 ? 0 : static_cast<uint16_t>((m << run) & 0xFFFFu);
            const uint16_t newDone = static_cast<uint16_t>((popDone + run) % span);
            writeGuestHalf(mem, r3 + LQ_POP_MASK, newMask);
            writeGuestHalf(mem, r3 + LQ_POP_DONE, newDone);
            q.popCount++;
            char b[160];
            std::snprintf(b, sizeof b, "LFQueuePopBody q=0x%X entry=0x%X size=0x%X slot=%u pops=%u blocking=%u", r3,
                          r4, q.size, slot, q.popCount, r5);
            logLine(s, b);
            return ok(0);
        }
        return ok(kSpursAgain);
    }

    // ---- attach Lv2 event queues --------------------------------------
    if (name == "cellSpursAttachLv2EventQueue" || name == "cellSpursDetachLv2EventQueue") {
        return ok(0);
    }

    // Job chains are not used by this game; keep them explicitly unsupported.
    if (name.find("JobChain") != std::string::npos) {
        logLine(s, "HLE unsupported: " + name + " (job chains not emulated) -> ENOSYS");
        return ok(0x8001003Cu);  // CELL_ENOSYS
    }
    return false;
}

}  // namespace port
