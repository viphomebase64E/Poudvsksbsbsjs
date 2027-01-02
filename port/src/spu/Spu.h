// SPU (Cell Synergistic Processing Unit) interpreter for SPURS tasks.
//
// This is a compact, big-endian SPU core: 128 vector registers (each 4 x
// 32-bit words, word 0 = preferred word), 256 KiB local store, the MFC DMA
// command channels, mailboxes and the stop/signal instruction. The instruction
// set covers the integer/byte/shuffle/branch operations that the SPU programs
// embedded in a game EBOOT use; an unknown opcode traps with its PC.
//
// Guest memory is accessed through a small host interface so the same core
// runs on the headless host runner and on Android.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace port {

class GuestMemory;

constexpr uint32_t kSpuLsSize = 0x40000;      // 256 KiB local store
constexpr uint32_t kSpuLsMask = kSpuLsSize - 1;

struct SpuState;

// Host services the SPU core needs (all optional except mem).
struct SpuHost {
    GuestMemory* mem = nullptr;
    // Called for SPU_WrOutMbox / SPU_WrOutIntrMbox writes (SPU -> PPU mail).
    void (*onOutMbox)(void* user, SpuState& s, uint32_t value, bool interrupt) = nullptr;
    // Called for `stop <code>`; return true to continue after the stop
    // (the PC moves on), false to keep the SPU stopped.
    bool (*onStop)(void* user, uint32_t code) = nullptr;
    // Called for an indirect branch (bi/bisl/biz/...). The hook may handle
    // the target itself (for example a SPURS taskset PM syscall address) and
    // set the new PC; it returns true when the branch was consumed.
    bool (*onBranch)(void* user, SpuState& s, uint32_t target) = nullptr;
    void* user = nullptr;
};

enum class SpuRunStatus {
    Stopped,    // executed `stop`: see SpuState::stopCode
    Blocked,    // waiting on an empty channel (see SpuState::blockedChannel)
    Error,      // unsupported opcode / bad state (see SpuState::error)
    StepLimit,  // hit the step limit; PC holds the next instruction
};

struct SpuState {
    alignas(16) uint8_t ls[kSpuLsSize] = {};
    // 128 registers x 4 words (word 0 = preferred word; bytes 0..15 in SPU
    // big-endian order, i.e. word w is bytes 4w..4w+3).
    uint32_t gpr[128][4] = {};
    uint32_t pc = 0;
    uint32_t sp = 0;  // SPR sent with mfspr 0

    // MFC command registers.
    uint32_t mfcLsa = 0;
    uint32_t mfcEah = 0;
    uint32_t mfcEal = 0;
    uint32_t mfcSize = 0;
    uint32_t mfcTag = 0;
    uint32_t mfcTagMask = 0;
    uint32_t mfcTagUpd = 0;    // 0 immediate, 1 any, 2 all
    uint32_t mfcDone = 0;      // completed tag bits
    uint32_t mfcTagStat = 0;
    bool mfcTagStatReady = false;
    uint32_t atomicStat = 0;
    bool atomicStatReady = false;

    // Mailboxes / event / signal channels.
    uint32_t outMbox = 0;
    uint32_t outIntrMbox = 0;
    uint32_t inMbox[4] = {};
    int inMboxCount = 0;
    uint32_t sigNotify[2] = {};
    bool sigNotifyReady[2] = {};
    uint32_t eventMask = 0;
    uint32_t eventStat = 0;
    uint32_t dec = 0;
    uint32_t srr0 = 0;
    bool inMboxReady = false;

    // Channels and stop state.
    bool stopped = false;
    uint32_t stopCode = 0;
    int blockedChannel = -1;
    uint32_t lastLsa = 0;
    uint32_t lastDmaEa = 0;
    uint32_t lastDmaSize = 0;
    int dmaTransfers = 0;
    uint64_t steps = 0;
    std::string error;

    // Loads an embedded SPU ELF image (ELF32, e_machine 0x17) into the local
    // store. Returns false with err set when the image is not a valid SPU ELF.
    bool loadElf(const uint8_t* image, size_t size, uint32_t& entry, std::string& err);
    // Loads an SPU ELF stored in guest memory at guestEa.
    bool loadGuestElf(GuestMemory& mem, uint32_t guestEa, uint32_t maxSize, uint32_t& entry,
                      std::string& err);

    void reset();
    // Runs until stop, a blocked channel, an error or maxSteps instructions.
    SpuRunStatus run(const SpuHost& host, uint64_t maxSteps = 20000000);

    // Pushes a value into the inbound mailbox (PPU -> SPU).
    void pushInMbox(uint32_t v);
    uint32_t popInMbox();
    bool inMboxEmpty() const { return inMboxCount == 0; }

    // Reads/writes an SPU register word / byte (for diagnostics and tests).
    uint32_t word(int r, int w) const { return gpr[r][w & 3]; }
};

}  // namespace port
