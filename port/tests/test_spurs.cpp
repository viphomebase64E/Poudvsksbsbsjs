// Synthetic host test for the SPURS wake-up path (no game files involved).
//
// Covers: taskset/TaskInfo layout written by cellSpursCreateTask, the SPU ELF
// loader, task parking on SPU_RdInMbox (channel 29), task parking in the
// 0xA70 WAIT_SIGNAL PM syscall (rewind to the caller's branch), and wake-up by
// Spurs::signalTask / Spurs::pump through the taskset SIGNALLED bitset (guest
// memory + LS mirror).
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "runtime/Runtime.h"
#include "spurs/Spurs.h"
#include "spu/Spu.h"

using namespace port;

namespace {

int failed = 0;
constexpr int kBlockedParkedChan = 100;
void check(bool ok, const char* what) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", what);
        failed++;
    } else {
        std::printf("ok: %s\n", what);
    }
}

// --- SPU instruction encoders ------------------------------------------------
uint32_t encIl(int rt, int16_t imm) { return (0x81u << 23) | ((uint32_t)imm << 7) | (uint32_t)rt; }
uint32_t encAi(int rt, int ra, int imm) {
    return (0x1Cu << 24) | ((static_cast<uint32_t>(imm) & 0x3FFu) << 14) | (static_cast<uint32_t>(ra) << 7) |
           (uint32_t)rt;
}
uint32_t encBr(int rt, int16_t si16) { return (0x64u << 23) | ((uint32_t)si16 << 7) | (uint32_t)rt; }
uint32_t encWrch(int ch, int rt) { return (0x10Du << 21) | (static_cast<uint32_t>(ch) << 7) | (uint32_t)rt; }
uint32_t encRdch(int rt, int ch) { return (0x00Du << 21) | (static_cast<uint32_t>(ch) << 7) | (uint32_t)rt; }

// Writes a minimal SPU ELF32 (EM_SPU = 0x17) with one PT_LOAD segment at LS
// 0x100 and returns its guest address.
uint32_t putSpuElf(GuestMemory& mem, uint32_t ea, const std::vector<uint32_t>& code) {
    const uint32_t segOff = 0x100;
    const uint32_t segLen = static_cast<uint32_t>(code.size()) * 4;
    std::vector<uint8_t> img(segOff + segLen, 0);
    img[0] = 0x7F;
    img[1] = 'E';
    img[2] = 'L';
    img[3] = 'F';
    img[4] = 1;  // ELFCLASS32
    img[5] = 2;  // ELFDATA2MSB
    img[18] = 0x00;
    img[19] = 0x17;  // e_machine = EM_SPU
    auto put32 = [&](size_t off, uint32_t v) {
        img[off] = static_cast<uint8_t>(v >> 24);
        img[off + 1] = static_cast<uint8_t>(v >> 16);
        img[off + 2] = static_cast<uint8_t>(v >> 8);
        img[off + 3] = static_cast<uint8_t>(v);
    };
    auto put16 = [&](size_t off, uint16_t v) {
        img[off] = static_cast<uint8_t>(v >> 8);
        img[off + 1] = static_cast<uint8_t>(v);
    };
    put32(24, 0x100);  // e_entry
    put32(28, 52);     // e_phoff
    put16(42, 32);     // e_phentsize
    put16(44, 1);      // e_phnum
    // Program header: PT_LOAD, offset 0x100, vaddr 0x100, filesz=memsz=segLen.
    put32(52 + 0, 1);
    put32(52 + 4, segOff);
    put32(52 + 8, 0x100);
    put32(52 + 12, 0x100);
    put32(52 + 16, segLen);
    put32(52 + 20, segLen);
    for (size_t i = 0; i < code.size(); i++) put32(segOff + i * 4, code[i]);
    for (size_t i = 0; i < img.size(); i++) mem.w8(static_cast<uint64_t>(ea) + i, img[i]);
    return ea;
}

// Program A: out-intr mailbox, then block reading the inbound mailbox (ch 29).
//   0x100 il   $3, 0x55
//   0x104 wrch 30, $3          ; out-intr mailbox
//   0x108 rdch $4, 29          ; in mailbox (parks here while empty)
//   0x10C wrch 28, $4          ; out mailbox = value read
//   0x110 stop 0
std::vector<uint32_t> programMailbox() {
    return {encIl(3, 0x55), encWrch(30, 3), encRdch(4, 29), encWrch(28, 4), 0x00000000u};
}

// Program D: stores the start registers r3 (task argument) and r4 (taskset
// args + spurs EA) to LS so the start ABI can be checked.
//   0x100 stqd $3, 0($1)       ; LS[0x3FFF0]
//   0x104 ai   $1, $1, -16
//   0x108 stqd $4, 0($1)       ; LS[0x3FFE0]
//   0x10C stop 0
std::vector<uint32_t> programAbi() {
    auto stqd = [](int rt, int ra, int off16) {
        const uint32_t si10 = static_cast<uint32_t>(off16 / 16) & 0x3FFu;
        return (0x24u << 24) | (si10 << 14) | (static_cast<uint32_t>(ra) << 7) | (uint32_t)rt;
    };
    return {stqd(3, 1, 0), encAi(1, 1, -16), stqd(4, 1, 0), 0x00000000u};
}

// Program B: WAIT_SIGNAL through the 0xA70 PM syscall.
//   0x100 il   $0, 0x10C       ; return address (syscall returns to 0x10C)
//   0x104 il   $3, 0x12        ; raw syscall word: num = 0x12 & 0xF = 2 (WAIT_SIGNAL)
//   0x108 br   0xA70           ; branch to the PM syscall address
//   0x10C ai   $3, $3, 7       ; r3 = 0 on success -> 7
//   0x110 wrch 28, $3          ; out mailbox = 7
//   0x114 stop 0
std::vector<uint32_t> programWaitSignal() {
    const int16_t off = static_cast<int16_t>((0xA70 - 0x108) / 4);
    return {encIl(0, 0x10C), encIl(3, 0x12), encBr(0, off), encAi(3, 3, 7), encWrch(28, 3), 0x00000000u};
}

struct Fixture {
    Runtime rt;
    PpuState s;
    Spurs spurs;
    uint32_t spursEa = 0x200000;
    uint32_t tsEa = 0x210000;
    uint32_t idEa = 0x220000;
    uint32_t argEa = 0x220100;

    void setup(const char* elfPath) {
        std::string err;
        const bool loaded = rt.loadElf(elfPath, err);
        if (!loaded) {
            std::fprintf(stderr, "FAIL: cannot load fixture ELF: %s\n", err.c_str());
            failed++;
        }
        s.mem = &rt.mem();
        s.rt = &rt;
        s.gpr[3] = spursEa;
        s.gpr[4] = 0;
        spurs.handle("cellSpursInitializeWithAttribute", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "cellSpursInitializeWithAttribute returns 0");
        s.gpr[3] = spursEa;
        s.gpr[4] = tsEa;
        s.gpr[5] = 0;
        spurs.handle("cellSpursCreateTaskset", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "cellSpursCreateTaskset returns 0");
        check(rt.mem().r32(tsEa + 0x60) == 0 && rt.mem().r32(tsEa + 0x64) == spursEa,
              "taskset header: spurs EA at +0x60..+0x67 (be u64, high word 0)");
        check(rt.mem().r32(tsEa + 0x1890) == 0x1900, "taskset size field = 0x1900");
    }

    uint32_t createTask(uint32_t elfEa, const uint32_t arg[4]) {
        for (int i = 0; i < 4; i++) rt.mem().w32(argEa + i * 4, arg[i]);
        rt.mem().w32(idEa, 0xFFFFFFFFu);
        s.gpr[3] = tsEa;
        s.gpr[4] = idEa;
        s.gpr[5] = elfEa;
        s.gpr[6] = 0;  // context
        s.gpr[7] = 0;  // sizeContext
        s.gpr[8] = 0;  // lsPattern
        s.gpr[9] = argEa;
        spurs.handle("cellSpursCreateTask", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "cellSpursCreateTask returns 0");
        return rt.mem().r32(idEa);
    }
};

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: test_spurs <fixture.elf>\n");
        return 2;
    }
    Fixture f;
    f.setup(argv[1]);

    // ---- A: channel 29 mailbox wait and wake-up ---------------------------
    const uint32_t elfA = putSpuElf(f.rt.mem(), 0x300000, programMailbox());
    const uint32_t argA[4] = {0x11111111u, 0x22222222u, 0x33333333u, 0x44444444u};
    const uint32_t idA = f.createTask(elfA, argA);
    check(idA == 0, "task A gets id 0");
    // TaskInfo: args at +0, ELF EA in the low word at +0x14, context at +0x1C.
    const uint32_t infoA = f.tsEa + 0x80 + idA * 48;
    bool argsOk = true;
    for (int i = 0; i < 4; i++) {
        if (f.rt.mem().r32(infoA + i * 4) != argA[i]) argsOk = false;
    }
    check(argsOk, "TaskInfo args copied at +0x80+id*0x30");
    check(f.rt.mem().r32(infoA + 0x10) == 0 && f.rt.mem().r32(infoA + 0x14) == elfA,
          "TaskInfo ELF EA stored in the low word (+0x14)");
    {
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idA);
        check(sp != nullptr, "task A SPU state exists");
        if (sp) {
            check(f.spurs.taskStatus(f.tsEa, idA) == "blocked", "task A parked: status blocked");
            check(sp->blockedChannel == 29, "task A parked on channel 29 (SPU_RdInMbox)");
            check(sp->pc == 0x108, "task A PC at the rdch 29 instruction");
            check(sp->outIntrMbox == 0x55 && sp->outMbox == 0, "task A wrote out-intr mailbox 0x55, out mailbox 0");
            // LS mirrors: taskset header at 0x2700, spurs EA at 0x2764.
            check(sp->ls[0x2764] == 0 && sp->ls[0x2765] == 0x20 && sp->ls[0x2766] == 0x00 && sp->ls[0x2767] == 0x00,
                  "LS taskset header mirror has spurs EA 0x200000 at 0x2764");
            check(sp->ls[0x2700 + 0x40] == 0, "LS SIGNALLED word initially clear");
            check(sp->gpr[1][0] == 0x3FFF0 || sp->gpr[1][0] == 0x3FFF0, "start register r1 = 0x3FFF0 (before task code)");
        }
    }
    check(f.rt.mem().r32(f.tsEa + 0x40) == 0, "guest SIGNALLED word initially 0");

    // pump() without input must not run the task again.
    {
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idA);
        const uint64_t stepsBefore = sp ? sp->steps : 0;
        f.spurs.pump(f.s);
        sp = f.spurs.taskSpu(f.tsEa, idA);
        check(sp && sp->steps == stepsBefore && f.spurs.taskStatus(f.tsEa, idA) == "blocked",
              "pump() without mailbox input leaves task A blocked");
    }

    f.spurs.signalTask(f.s, f.tsEa, idA);
    {
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idA);
        check(f.rt.mem().r32(f.tsEa + 0x40) == 0x80000000u, "signalTask sets task A bit in guest SIGNALLED bitset");
        check(sp && sp->ls[0x2700 + 0x40] == 0x80 && sp->ls[0x2701 + 0x40] == 0, "LS SIGNALLED mirror has bit 0 set");
        check(sp && f.spurs.taskStatus(f.tsEa, idA) == "stopped", "signalTask wakes task A: it stops");
        check(sp && sp->outMbox == 1, "A: inbound mailbox value 1 read and echoed to out mailbox");
        check(sp && sp->blockedChannel != 29, "A: no longer waiting on channel 29 after wake");
    }

    // ---- D: task start ABI (r3 = 16-byte argument, r4 = {args, spurs EA}) --
    {
        const uint32_t elfD = putSpuElf(f.rt.mem(), 0x320000, programAbi());
        const uint32_t idD = f.createTask(elfD, argA);
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idD);
        check(sp != nullptr && f.spurs.taskStatus(f.tsEa, idD) == "stopped", "task D runs to stop");
        if (sp) {
            auto lsW = [&](uint32_t off) {
                return (static_cast<uint32_t>(sp->ls[off]) << 24) | (static_cast<uint32_t>(sp->ls[off + 1]) << 16) |
                       (static_cast<uint32_t>(sp->ls[off + 2]) << 8) | sp->ls[off + 3];
            };
            check(lsW(0x3FFF0) == argA[0], "ABI: r3 word0 = task argument word 0 (stored at LS 0x3FFF0)");
            check(lsW(0x3FFE0) == 0 && lsW(0x3FFE4) == 0, "ABI: r4 words 0..1 = taskset args (0)");
            check(lsW(0x3FFE8) == 0 && lsW(0x3FFEC) == f.spursEa, "ABI: r4 words 2..3 = spurs EA 0x200000");
        }
    }

    // ---- B: 0xA70 WAIT_SIGNAL rewind and wake-up --------------------------
    const uint32_t elfB = putSpuElf(f.rt.mem(), 0x310000, programWaitSignal());
    const uint32_t argB[4] = {0, 0, 0, 0};
    const uint32_t idB = f.createTask(elfB, argB);
    check(idB == 2, "task B gets id 2 (after task D)");
    {
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idB);
        check(sp != nullptr, "task B SPU state exists");
        if (sp) {
            check(f.spurs.taskStatus(f.tsEa, idB) == "blocked", "task B parked: status blocked");
            check(sp->blockedChannel == 100, "task B parked in WAIT_SIGNAL (channel 100)");
            check(sp->pc == 0x108, "task B PC rewound to the branch instruction 0x108");
            check(sp->gpr[0][0] == 0x10C, "task B return address kept in r0");
            check(sp->gpr[3][0] == 0x12, "parked WAIT_SIGNAL keeps raw syscall word in r3 for re-execution");
            check(sp->outMbox == 0, "task B has not run past the wait yet");
            {
                const uint32_t w = (static_cast<uint32_t>(sp->ls[0x2740]) << 24) |
                                   (static_cast<uint32_t>(sp->ls[0x2741]) << 16) |
                                   (static_cast<uint32_t>(sp->ls[0x2742]) << 8) | sp->ls[0x2743];
                check((w & (0x80000000u >> idB)) == 0, "LS SIGNALLED bit for task B clear");
            }
        }
    }
    check((f.rt.mem().r32(f.tsEa + 0x40) & (0x80000000u >> idB)) == 0, "guest SIGNALLED bit for task B initially 0");

    f.spurs.pump(f.s);
    {
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idB);
        check(sp && f.spurs.taskStatus(f.tsEa, idB) == "blocked" && sp->blockedChannel == 100 && sp->pc == 0x108,
              "pump() without pending signal leaves WAIT_SIGNAL task parked");
    }

    f.spurs.signalTask(f.s, f.tsEa, idB);
    {
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idB);
        check(sp != nullptr, "task B SPU state still exists");
        if (sp) {
            check(f.spurs.taskStatus(f.tsEa, idB) == "stopped", "signalTask wakes WAIT_SIGNAL task: it stops");
            check(sp->outMbox == 7, "B: consumed signal returned r3=0, ai +7, out mailbox = 7");
            check(sp->blockedChannel != kBlockedParkedChan, "B: parked flag cleared");
            {
                const uint32_t w = (static_cast<uint32_t>(sp->ls[0x2740]) << 24) |
                                   (static_cast<uint32_t>(sp->ls[0x2741]) << 16) |
                                   (static_cast<uint32_t>(sp->ls[0x2742]) << 8) | sp->ls[0x2743];
                check((w & (0x80000000u >> idB)) == 0, "B: LS SIGNALLED bit consumed (cleared)");
            }
        }
    }
    check((f.rt.mem().r32(f.tsEa + 0x40) & (0x80000000u >> idB)) == 0, "B: guest SIGNALLED bit consumed (cleared)");

    // A second signal on a stopped task must not run it again.
    {
        const SpuState* sp0 = f.spurs.taskSpu(f.tsEa, idB);
        const uint64_t stepsBefore = sp0 ? sp0->steps : 0;
        f.spurs.signalTask(f.s, f.tsEa, idB);
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idB);
        check(sp && sp->steps == stepsBefore && f.spurs.taskStatus(f.tsEa, idB) == "stopped",
              "signalTask on a stopped task does not run it again");
    }

    // ---- C: signal already pending at task start --------------------------
    // Task id 2 uses the same program B; set its SIGNALLED bit in the taskset
    // before creation so the task copies it into LS and consumes it at once.
    const uint32_t idSlot = 3;
    f.rt.mem().w32(f.tsEa + 0x40, f.rt.mem().r32(f.tsEa + 0x40) | (0x80000000u >> idSlot));
    const uint32_t idC = f.createTask(elfB, argB);
    check(idC == idSlot, "task C gets id 3");
    {
        const SpuState* sp = f.spurs.taskSpu(f.tsEa, idC);
        check(sp != nullptr, "task C SPU state exists");
        if (sp) {
            check(f.spurs.taskStatus(f.tsEa, idC) == "stopped", "pre-signaled task C never parks: stopped");
            check(sp->outMbox == 7, "C: pending signal consumed at first syscall, out mailbox = 7");
            {
                const uint32_t w = (static_cast<uint32_t>(sp->ls[0x2740]) << 24) |
                                   (static_cast<uint32_t>(sp->ls[0x2741]) << 16) |
                                   (static_cast<uint32_t>(sp->ls[0x2742]) << 8) | sp->ls[0x2743];
                check((w & (0x80000000u >> idC)) == 0, "C: LS SIGNALLED bit cleared");
            }
        }
    }
    check((f.rt.mem().r32(f.tsEa + 0x40) & (0x80000000u >> idSlot)) == 0, "C: guest SIGNALLED bit cleared");

    // ---- E: event flag (128-byte guest line, modes, auto clear) ---------
    const uint32_t efEa = 0x230000;
    {
        PpuState& s = f.s;
        s.gpr[3] = f.spursEa;
        s.gpr[4] = f.tsEa;
        s.gpr[5] = efEa;
        s.gpr[6] = 0;  // CLEAR_AUTO
        s.gpr[7] = 3;  // ANY2ANY
        f.spurs.handle("_cellSpursEventFlagInitialize", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "EventFlagInitialize returns 0");
        check(f.rt.mem().r8(efEa + 0x0E) == 3 && f.rt.mem().r8(efEa + 0x0F) == 0,
              "EventFlag line: direction=3 at +0x0E, clearMode=0 at +0x0F");
        check(f.rt.mem().r32(efEa + 0x70) == 0 && f.rt.mem().r32(efEa + 0x74) == f.tsEa,
              "EventFlag line: owning taskset EA in be u64 at +0x70");

        // GetDirection / GetClearMode read the line back.
        s.gpr[3] = efEa;
        s.gpr[4] = efEa + 0x80;
        s.gpr[5] = s.gpr[6] = s.gpr[7] = 0;
        f.spurs.handle("cellSpursEventFlagGetDirection", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0 && f.rt.mem().r32(efEa + 0x80) == 3,
              "EventFlagGetDirection returns direction 3");

        // TryWait on an unset flag must not report success.
        const uint16_t want1 = 0x000A;
        f.rt.mem().w8(efEa + 0x100, static_cast<uint8_t>(want1 >> 8));
        f.rt.mem().w8(efEa + 0x101, static_cast<uint8_t>(want1));
        s.gpr[3] = efEa;
        s.gpr[4] = efEa + 0x100;
        s.gpr[5] = 0;  // OR
        f.spurs.handle("cellSpursEventFlagTryWait", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0x8041090Au, "EventFlagTryWait on unset flag returns BUSY (not 0)");
        check(f.rt.mem().r8(efEa + 0x100) == 0x00 && f.rt.mem().r8(efEa + 0x101) == 0x0A,
              "EventFlagTryWait on unset flag leaves the bits mask unchanged");

        // Set 0x0002, TryWait OR 0x0006 -> gets 0x0002, AUTO clear empties events.
        s.gpr[3] = efEa;
        s.gpr[4] = 0x0002;
        s.gpr[5] = s.gpr[6] = s.gpr[7] = 0;
        f.spurs.handle("cellSpursEventFlagSet", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0 && f.rt.mem().r8(efEa) == 0x00 && f.rt.mem().r8(efEa + 1) == 0x02,
              "EventFlagSet writes events be u16 at +0x00");
        f.rt.mem().w8(efEa + 0x100, 0x00);
        f.rt.mem().w8(efEa + 0x101, 0x06);
        s.gpr[3] = efEa;
        s.gpr[4] = efEa + 0x100;
        s.gpr[5] = 0;  // OR
        f.spurs.handle("cellSpursEventFlagTryWait", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "EventFlagTryWait OR returns 0 when a bit is set");
        check(f.rt.mem().r8(efEa + 0x100) == 0x00 && f.rt.mem().r8(efEa + 0x101) == 0x02,
              "EventFlagTryWait writes the matched bits (0x0002)");
        check(f.rt.mem().r8(efEa) == 0x00 && f.rt.mem().r8(efEa + 1) == 0x00,
              "EventFlagWait AUTO clear removes the delivered bits from events");

        // AND mode: 0x0005 requires all bits; with only 0x0003 set it must fail.
        s.gpr[3] = efEa;
        s.gpr[4] = 0x0003;
        s.gpr[5] = s.gpr[6] = s.gpr[7] = 0;
        f.spurs.handle("cellSpursEventFlagSet", s);
        f.rt.mem().w8(efEa + 0x100, 0x00);
        f.rt.mem().w8(efEa + 0x101, 0x05);
        s.gpr[3] = efEa;
        s.gpr[4] = efEa + 0x100;
        s.gpr[5] = 1;  // AND
        f.spurs.handle("cellSpursEventFlagWait", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0x80410901u, "EventFlagWait AND not satisfied returns AGAIN (not 0)");
        check(f.rt.mem().r8(efEa + 1) == 0x03 && f.rt.mem().r8(efEa + 0x101) == 0x05,
              "unsatisfied AND wait keeps events and the mask");
        // AND satisfied with 0x0003.
        f.rt.mem().w8(efEa + 0x100, 0x00);
        f.rt.mem().w8(efEa + 0x101, 0x03);
        s.gpr[3] = efEa;
        s.gpr[4] = efEa + 0x100;
        s.gpr[5] = 1;
        f.spurs.handle("cellSpursEventFlagWait", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0 && f.rt.mem().r8(efEa + 0x101) == 0x03,
              "EventFlagWait AND returns 0 and delivers 0x0003");
        check(f.rt.mem().r8(efEa + 1) == 0x00, "AND wait AUTO clear empties events");

        // Permission check: PPU Set is rejected on a PPU2SPU flag.
        s.gpr[3] = f.spursEa;
        s.gpr[4] = f.tsEa;
        s.gpr[5] = efEa + 0x400;
        s.gpr[6] = 1;  // MANUAL
        s.gpr[7] = 2;  // PPU2SPU
        f.spurs.handle("_cellSpursEventFlagInitialize", s);
        s.gpr[3] = efEa + 0x400;
        s.gpr[4] = 0x0001;
        s.gpr[5] = s.gpr[6] = s.gpr[7] = 0;
        f.spurs.handle("cellSpursEventFlagSet", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0x80410909u, "EventFlagSet on PPU2SPU flag returns PERM");
    }

    // ---- F: lock-free queue (guest line, push/pop, full/empty errors) ---
    const uint32_t qEa = 0x240000;
    const uint32_t qBuf = 0x250000;
    const uint32_t entEa = 0x250400;
    {
        PpuState& s = f.s;
        s.gpr[3] = f.tsEa;
        s.gpr[4] = qEa;
        s.gpr[5] = qBuf;
        s.gpr[6] = 16;  // entry size
        s.gpr[7] = 2;   // depth
        s.gpr[8] = 2;   // PPU2SPU
        f.spurs.handle("_cellSpursLFQueueInitialize", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "LFQueueInitialize returns 0");
        check(f.rt.mem().r32(qEa + 0x2C) == 2 && f.rt.mem().r32(qEa + 0x10) == 16 &&
                  f.rt.mem().r32(qEa + 0x14) == 2 && f.rt.mem().r32(qEa + 0x24) == 2,
              "LFQueue line: init=2, size=16, depth=2, dir=2");
        check(f.rt.mem().r32(qEa + 0x70) == 0 && f.rt.mem().r32(qEa + 0x74) == f.tsEa,
              "LFQueue line: signal target be u64 = owner taskset at +0x70");

        // Push entry 0 and entry 1.
        for (uint32_t n = 0; n < 2; n++) {
            for (uint32_t i = 0; i < 16; i++)
                f.rt.mem().w8(entEa + i, static_cast<uint8_t>(0x10 * (n + 1) + i));
            s.gpr[3] = qEa;
            s.gpr[4] = entEa;
            s.gpr[5] = 0;
            f.spurs.handle("_cellSpursLFQueuePushBody", s);
            check(static_cast<uint32_t>(s.gpr[3]) == 0, n == 0 ? "LFQueuePushBody entry 0 returns 0"
                                                               : "LFQueuePushBody entry 1 returns 0");
        }
        check(f.rt.mem().r8(qBuf + 0) == 0x10 && f.rt.mem().r8(qBuf + 16) == 0x20,
              "LFQueue buffer slots hold the pushed entries");
        check(f.rt.mem().r32(qEa + 0x08) >> 16 == 2 && (f.rt.mem().r32(qEa + 0x0C) & 0xFFFFu) == 2,
              "LFQueue push done=2 and push next=2 in the line");

        // Third push must fail (queue full), not fake success.
        s.gpr[3] = qEa;
        s.gpr[4] = entEa;
        s.gpr[5] = 0;
        f.spurs.handle("_cellSpursLFQueuePushBody", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0x80410901u, "LFQueuePushBody full returns AGAIN (not 0)");

        // Pop is not allowed on a PPU2SPU queue.
        s.gpr[3] = qEa;
        s.gpr[4] = entEa;
        s.gpr[5] = 0;
        f.spurs.handle("_cellSpursLFQueuePopBody", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0x80410909u, "LFQueuePopBody on PPU2SPU queue returns PERM");

        // Second queue: SPU2PPU (1) - PPU pops what the SPU pushed.
        const uint32_t q2 = qEa + 0x80;
        const uint32_t q2Buf = qBuf + 0x100;
        s.gpr[3] = f.tsEa;
        s.gpr[4] = q2;
        s.gpr[5] = q2Buf;
        s.gpr[6] = 16;
        s.gpr[7] = 2;
        s.gpr[8] = 1;
        f.spurs.handle("_cellSpursLFQueueInitialize", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "LFQueueInitialize SPU2PPU returns 0");

        // Empty pop must fail (non-blocking).
        s.gpr[3] = q2;
        s.gpr[4] = entEa;
        s.gpr[5] = 0;
        f.spurs.handle("_cellSpursLFQueuePopBody", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0x80410901u, "LFQueuePopBody empty returns AGAIN (not 0)");

        // Simulate an SPU push committing slot 0, then PPU pop reads it.
        for (uint32_t i = 0; i < 16; i++) f.rt.mem().w8(q2Buf + i, static_cast<uint8_t>(0xA0 + i));
        f.rt.mem().w8(q2 + 0x08, 0x00);
        f.rt.mem().w8(q2 + 0x09, 0x01);  // push done = 1
        f.rt.mem().w8(q2 + 0x0E, 0x00);
        f.rt.mem().w8(q2 + 0x0F, 0x01);  // push next = 1
        for (uint32_t i = 0; i < 16; i++) f.rt.mem().w8(entEa + i, 0);
        s.gpr[3] = q2;
        s.gpr[4] = entEa;
        s.gpr[5] = 0;
        f.spurs.handle("_cellSpursLFQueuePopBody", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "LFQueuePopBody with one pushed entry returns 0");
        bool copyOk = true;
        for (uint32_t i = 0; i < 16; i++) {
            if (f.rt.mem().r8(entEa + i) != static_cast<uint8_t>(0xA0 + i)) copyOk = false;
        }
        check(copyOk, "LFQueuePopBody copies the slot into the caller buffer");
        check(f.rt.mem().r32(q2 + 0x00) >> 16 == 1 && (f.rt.mem().r32(q2 + 0x04) & 0xFFFFu) == 1,
              "LFQueue pop done=1 and pop next=1 in the line");
        s.gpr[3] = q2;
        s.gpr[4] = entEa;
        s.gpr[5] = 0;
        f.spurs.handle("_cellSpursLFQueuePopBody", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0x80410901u, "LFQueuePopBody after draining returns AGAIN");
    }

    // ---- G: CreateTask failure path and Finalize cleanup -----------------
    {
        PpuState& s = f.s;
        // Garbage at the ELF EA: must fail with NOEXEC and consume no task id.
        for (uint32_t i = 0; i < 0x100; i++) f.rt.mem().w8(0x330000 + i, 0);
        s.gpr[3] = f.tsEa;
        s.gpr[4] = f.idEa;
        s.gpr[5] = 0x330000;
        s.gpr[6] = s.gpr[7] = s.gpr[8] = s.gpr[9] = 0;
        f.spurs.handle("cellSpursCreateTask", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0x80410907u, "CreateTask with a bad SPU ELF returns NOEXEC (not 0)");
        const uint32_t idAfter = f.createTask(elfA, argA);
        check(idAfter == 4, "CreateTask after a failed load still hands out id 4");
        check(f.spurs.taskStatus(f.tsEa, idAfter) == "blocked", "task id 4 runs and parks on channel 29");

        // Finalize drops the tasksets owned by this spurs instance.
        s.gpr[3] = f.spursEa;
        s.gpr[4] = s.gpr[5] = s.gpr[6] = s.gpr[7] = s.gpr[8] = s.gpr[9] = 0;
        f.spurs.handle("cellSpursFinalize", s);
        check(static_cast<uint32_t>(s.gpr[3]) == 0, "cellSpursFinalize returns 0");
        check(f.spurs.taskSpu(f.tsEa, 0) == nullptr, "Finalize removes the taskset (task lookup returns null)");
    }

    if (failed) {
        std::fprintf(stderr, "%d SPURS wake-up test(s) failed\n", failed);
        return 1;
    }
    std::printf("SPURS wake-up tests passed\n");
    return 0;
}
