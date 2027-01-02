// Standalone host test for the SPU interpreter (src/spu/Spu.cpp).
// No game files are involved: the program is assembled by hand below.
#include <cstdio>
#include <cstring>

#include "runtime/GuestMemory.h"
#include "spu/Spu.h"

using namespace port;

namespace {

int failed = 0;
void check(bool ok, const char* what) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", what);
        failed++;
    }
}

void putWord(SpuState& s, uint32_t addr, uint32_t w) {
    s.ls[addr + 0] = static_cast<uint8_t>(w >> 24);
    s.ls[addr + 1] = static_cast<uint8_t>(w >> 16);
    s.ls[addr + 2] = static_cast<uint8_t>(w >> 8);
    s.ls[addr + 3] = static_cast<uint8_t>(w);
}
uint32_t getLsWord(const SpuState& s, uint32_t addr) {
    return (static_cast<uint32_t>(s.ls[addr]) << 24) | (static_cast<uint32_t>(s.ls[addr + 1]) << 16) |
           (static_cast<uint32_t>(s.ls[addr + 2]) << 8) | s.ls[addr + 3];
}

}  // namespace

int main() {
    GuestMemory mem;
    mem.init(0x4000);

    SpuState spu;
    spu.reset();

    // Program at LS 0x100:
    //   il   $3, 0x1234
    //   il   $4, 0x1111
    //   a    $5, $3, $4        ; 0x2345
    //   ai   $5, $5, -1        ; 0x2344
    //   stqd $5, 0($1)         ; LS[0x200]
    //   lqd  $6, 0($1)
    //   shufb $10, $5, $5, $7  ; $7 = control set below
    //   stop 0
    const uint32_t base = 0x100;
    uint32_t pc = base;
    auto emit = [&](uint32_t w) {
        putWord(spu, pc, w);
        pc += 4;
    };
    auto il = [&](int rt, int16_t imm) { return (0x81u << 23) | ((uint32_t)imm << 7) | (uint32_t)rt; };
    auto ai = [&](int rt, int ra, int imm) {
        return (0x1Cu << 24) | ((static_cast<uint32_t>(imm) & 0x3FFu) << 14) | (static_cast<uint32_t>(ra) << 7) |
               (uint32_t)rt;
    };
    auto a = [&](int rt, int ra, int rb) {
        return (0xC0u << 21) | (static_cast<uint32_t>(rb) << 14) | (static_cast<uint32_t>(ra) << 7) | (uint32_t)rt;
    };
    auto stqd = [&](int rt, int ra, int off16) {
        const int si10 = off16 / 16;
        return (0x24u << 24) | ((static_cast<uint32_t>(si10) & 0x3FFu) << 14) | (static_cast<uint32_t>(ra) << 7) |
               (uint32_t)rt;
    };
    auto lqd = [&](int rt, int ra, int off16) {
        const int si10 = off16 / 16;
        return (0x34u << 24) | ((static_cast<uint32_t>(si10) & 0x3FFu) << 14) | (static_cast<uint32_t>(ra) << 7) |
               (uint32_t)rt;
    };
    auto shufb = [&](int rt, int ra, int rb, int rc) {
        return (0xBu << 28) | (static_cast<uint32_t>(rt) << 21) | (static_cast<uint32_t>(rb) << 14) |
               (static_cast<uint32_t>(ra) << 7) | (uint32_t)rc;
    };
    emit(il(3, 0x1234));
    emit(il(4, 0x1111));
    emit(a(5, 3, 4));
    emit(ai(5, 5, -1));
    emit(stqd(5, 1, 0));
    emit(lqd(6, 1, 0));
    emit(shufb(10, 5, 5, 7));
    emit(0x00000000u);  // stop 0

    spu.pc = base;
    spu.gpr[1][0] = 0x200;  // stack pointer used by stqd/lqd
    // shufb control: byte 0..3 = 0x03,0x00,0x13,0xE4:
    //   0x03 -> a byte 3 (0x44), 0x00 -> a byte 0 (0x00), 0x13 -> b byte 3 (0x44),
    //   0xE4 -> 0x80 (bit pattern select).
    for (int i = 0; i < 4; i++) spu.gpr[7][i] = 0x030013E4u;

    SpuHost host;
    host.mem = &mem;
    const SpuRunStatus st = spu.run(host, 10000);
    check(st == SpuRunStatus::Stopped, "program should stop");
    check(spu.stopCode == 0, "stop code 0");
    check(spu.steps == 8, "eight instructions executed");
    check(spu.gpr[5][0] == 0x2344u, "a/ai result in r5");
    check(getLsWord(spu, 0x200) == 0x2344u, "stqd stored r5 word 0");
    check(spu.gpr[6][0] == 0x2344u, "lqd loaded r6 word 0");
    check(spu.gpr[10][0] == 0x44004480u, "shufb select/zero/80 bytes");

    // DMA GET through the MFC channels: guest 0x1000 -> LS 0x300.
    for (int i = 0; i < 16; i++) mem.w8(0x1000 + i, static_cast<uint8_t>(0xA0 + i));
    spu.reset();
    pc = base;
    auto wrch = [&](int ch, int rt) {
        return (0x10Du << 21) | (static_cast<uint32_t>(ch) << 7) | (uint32_t)rt;
    };
    auto rdch = [&](int rt, int ch) {
        return (0x00Du << 21) | (static_cast<uint32_t>(ch) << 7) | (uint32_t)rt;
    };
    emit(il(20, 0x300));        // LSA
    emit(il(21, 0));            // EAH
    emit(il(22, 0x1000));       // EAL
    emit(il(23, 16));           // Size
    emit(il(24, 0));            // TagID
    emit(il(25, 0x40));         // MFC_GET_CMD
    emit(wrch(16, 20));
    emit(wrch(17, 21));
    emit(wrch(18, 22));
    emit(wrch(19, 23));
    emit(wrch(20, 24));
    emit(wrch(21, 25));         // Command
    emit(il(26, 1));
    emit(wrch(22, 26));         // WrTagMask = 1
    emit(il(27, 1));
    emit(wrch(23, 27));         // WrTagUpdate = ANY
    emit(rdch(28, 24));         // RdTagStat
    emit(0x00000000u);          // stop 0
    spu.pc = base;
    const SpuRunStatus st2 = spu.run(host, 10000);
    check(st2 == SpuRunStatus::Stopped, "DMA program should stop");
    check(spu.gpr[28][0] == 1u, "RdTagStat reports the completed tag");
    bool bytesOk = true;
    for (int i = 0; i < 16; i++) {
        if (spu.ls[0x300 + i] != static_cast<uint8_t>(0xA0 + i)) bytesOk = false;
    }
    check(bytesOk, "MFC GET copied 16 bytes to LS");

    if (failed) {
        std::fprintf(stderr, "%d SPU test(s) failed\n", failed);
        return 1;
    }
    std::printf("SPU interpreter tests passed\n");
    return 0;
}
