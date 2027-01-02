#include "spu/Spu.h"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <string>

#include "runtime/GuestMemory.h"

namespace port {

namespace {

inline uint32_t rd32be(const uint8_t* p) {
    return (static_cast<uint32_t>(p[0]) << 24) | (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) | static_cast<uint32_t>(p[3]);
}
inline uint16_t rd16be(const uint8_t* p) {
    return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | p[1]);
}
inline void wr32be(uint8_t* p, uint32_t v) {
    p[0] = static_cast<uint8_t>(v >> 24);
    p[1] = static_cast<uint8_t>(v >> 16);
    p[2] = static_cast<uint8_t>(v >> 8);
    p[3] = static_cast<uint8_t>(v);
}
inline int32_t sext(uint32_t v, int bits) {
    const uint32_t m = 1u << (bits - 1);
    return static_cast<int32_t>((v ^ m) - m);
}

// Register byte in SPU (big-endian) order: byte 0 is the most significant byte
// of word 0 (the preferred word).
inline uint8_t rbyte(const SpuState& s, int r, int i) {
    return static_cast<uint8_t>((s.gpr[r][(i >> 2) & 3] >> (24 - 8 * (i & 3))) & 0xFFu);
}
inline void setRbyte(SpuState& s, int r, int i, uint8_t v) {
    uint32_t& w = s.gpr[r][(i >> 2) & 3];
    const int sh = 24 - 8 * (i & 3);
    w = (w & ~(0xFFu << sh)) | (static_cast<uint32_t>(v) << sh);
}
inline uint16_t rhalf(const SpuState& s, int r, int i) {
    return static_cast<uint16_t>((s.gpr[r][(i >> 1) & 3] >> ((1 - (i & 1)) * 16)) & 0xFFFFu);
}
inline void setRhalf(SpuState& s, int r, int i, uint16_t v) {
    uint32_t& w = s.gpr[r][(i >> 1) & 3];
    const int sh = (1 - (i & 1)) * 16;
    w = (w & ~(0xFFFFu << sh)) | (static_cast<uint32_t>(v) << sh);
}
inline void setWord0(SpuState& s, int r, uint32_t v) {
    s.gpr[r][0] = v;
    s.gpr[r][1] = s.gpr[r][2] = s.gpr[r][3] = 0;
}

inline uint32_t rotl32(uint32_t v, int n) {
    n &= 31;
    return n ? ((v << n) | (v >> (32 - n))) : v;
}
inline uint16_t rotl16(uint16_t v, int n) {
    n &= 15;
    return static_cast<uint16_t>(n ? ((v << n) | (v >> (16 - n))) : v);
}
inline uint8_t rotl8(uint8_t v, int n) {
    n &= 7;
    return static_cast<uint8_t>(n ? ((v << n) | (v >> (8 - n))) : v);
}

inline uint32_t branchTarget(uint32_t pc, int32_t imm) {
    return (pc + (static_cast<uint32_t>(imm) << 2)) & 0x3FFFCu;
}
inline uint32_t lsTarget(uint32_t pc, int32_t imm) {
    return (pc + (static_cast<uint32_t>(imm) << 2)) & 0x3FFF0u;
}
inline uint32_t lsAbsTarget(int32_t imm) {
    return (static_cast<uint32_t>(imm) << 2) & 0x3FFF0u;
}

}  // namespace

void SpuState::reset() {
    std::memset(ls, 0, sizeof ls);
    std::memset(gpr, 0, sizeof gpr);
    pc = 0;
    sp = 0;
    mfcLsa = mfcEah = mfcEal = mfcSize = mfcTag = 0;
    mfcTagMask = mfcTagUpd = mfcDone = mfcTagStat = 0;
    mfcTagStatReady = false;
    atomicStat = 0;
    atomicStatReady = false;
    outMbox = outIntrMbox = 0;
    std::memset(inMbox, 0, sizeof inMbox);
    inMboxCount = 0;
    sigNotify[0] = sigNotify[1] = 0;
    sigNotifyReady[0] = sigNotifyReady[1] = false;
    eventMask = eventStat = dec = srr0 = 0;
    stopped = false;
    stopCode = 0;
    blockedChannel = -1;
    lastLsa = lastDmaEa = lastDmaSize = 0;
    dmaTransfers = 0;
    steps = 0;
    error.clear();
}

void SpuState::pushInMbox(uint32_t v) {
    if (inMboxCount >= 4) return;
    inMbox[inMboxCount++] = v;
}
uint32_t SpuState::popInMbox() {
    if (inMboxCount <= 0) return 0;
    const uint32_t v = inMbox[0];
    for (int i = 1; i < inMboxCount; i++) inMbox[i - 1] = inMbox[i];
    inMboxCount--;
    return v;
}

bool SpuState::loadElf(const uint8_t* image, size_t size, uint32_t& entry, std::string& err) {
    if (size < 52 || image[0] != 0x7F || image[1] != 'E' || image[2] != 'L' || image[3] != 'F') {
        err = "SPU ELF: bad magic";
        return false;
    }
    if (image[4] != 1) {  // ELFCLASS32
        err = "SPU ELF: not ELF32";
        return false;
    }
    const uint16_t machine = rd16be(image + 18);
    if (machine != 0x17) {  // EM_SPU
        err = "SPU ELF: e_machine is not SPU (0x17)";
        return false;
    }
    const uint32_t eEntry = rd32be(image + 24);
    const uint32_t phoff = rd32be(image + 28);
    const uint16_t phentsize = rd16be(image + 42);
    const uint16_t phnum = rd16be(image + 44);
    if (phnum == 0 || phentsize < 32 || static_cast<uint64_t>(phoff) + static_cast<uint64_t>(phnum) * phentsize > size) {
        err = "SPU ELF: bad program header table";
        return false;
    }
    reset();
    for (uint16_t i = 0; i < phnum; i++) {
        const uint8_t* ph = image + phoff + static_cast<size_t>(i) * phentsize;
        const uint32_t pType = rd32be(ph + 0);
        if (pType != 1) continue;  // PT_LOAD only
        const uint32_t pOffset = rd32be(ph + 4);
        const uint32_t pVaddr = rd32be(ph + 8);
        const uint32_t pFilesz = rd32be(ph + 16);
        const uint32_t pMemsz = rd32be(ph + 20);
        if (static_cast<uint64_t>(pOffset) + pFilesz > size) {
            err = "SPU ELF: segment exceeds image";
            return false;
        }
        if (pVaddr >= kSpuLsSize) {
            err = "SPU ELF: segment outside local store";
            return false;
        }
        const uint32_t n = std::min<uint32_t>(pFilesz, kSpuLsSize - pVaddr);
        std::memcpy(ls + pVaddr, image + pOffset, n);
        // memsz beyond filesz stays zero (reset() cleared the store)
        (void)pMemsz;
    }
    pc = eEntry & 0x3FFFCu;
    entry = pc;
    return true;
}

bool SpuState::loadGuestElf(GuestMemory& mem, uint32_t guestEa, uint32_t maxSize, uint32_t& entry,
                            std::string& err) {
    std::vector<uint8_t> bytes;
    bytes.reserve(64 * 1024);
    // Read the ELF header first, then as much as the segments need (up to
    // maxSize). Guest memory reads throw on out-of-range addresses.
    for (uint32_t off = 0; off < maxSize; off += 4096) {
        const uint32_t n = std::min<uint32_t>(4096, maxSize - off);
        bool any = false;
        for (uint32_t i = 0; i < n; i++) {
            try {
                bytes.push_back(mem.r8(guestEa + off + i));
            } catch (...) {
                i = n;
                break;
            }
            any = true;
        }
        if (!any) break;
        if (bytes.size() >= 52) {
            const uint32_t phoff = rd32be(bytes.data() + 28);
            const uint16_t phentsize = rd16be(bytes.data() + 42);
            const uint16_t phnum = rd16be(bytes.data() + 44);
            uint32_t need = phoff + static_cast<uint32_t>(phnum) * phentsize;
            for (uint16_t i = 0; i < phnum && phoff + static_cast<uint32_t>(i + 1) * phentsize <= bytes.size(); i++) {
                const uint8_t* ph = bytes.data() + phoff + static_cast<size_t>(i) * phentsize;
                if (rd32be(ph) == 1) need = std::max(need, rd32be(ph + 4) + rd32be(ph + 16));
            }
            if (bytes.size() >= need) break;
        }
    }
    return loadElf(bytes.data(), bytes.size(), entry, err);
}

SpuRunStatus SpuState::run(const SpuHost& host, uint64_t maxSteps) {
    error.clear();
    blockedChannel = -1;
    if (host.mem == nullptr) {
        error = "SPU: no guest memory";
        return SpuRunStatus::Error;
    }
    GuestMemory& mem = *host.mem;

    auto fail = [&](const char* what, uint32_t w) -> SpuRunStatus {
        char b[160];
        std::snprintf(b, sizeof b, "SPU %s at pc=0x%05X opcode=0x%03X (word 0x%08X)", what, pc & 0x3FFFCu,
                      (w >> 21) & 0x7FFu, w);
        error = b;
        return SpuRunStatus::Error;
    };

    // Evaluates a pending MFC tag update request.
    auto checkTagUpdate = [&]() {
        const uint32_t completed = mfcDone & mfcTagMask;
        if (mfcTagUpd == 0) return;
        if (mfcTagUpd == 1 && completed != 0) {
            mfcTagStat = completed;
            mfcTagStatReady = true;
            mfcTagUpd = 0;
        } else if (mfcTagUpd == 2 && completed == mfcTagMask) {
            mfcTagStat = completed;
            mfcTagStatReady = true;
            mfcTagUpd = 0;
        }
    };

    auto dmaGet = [&](uint32_t ea, uint32_t lsa, uint32_t size, bool& ok) {
        ok = true;
        if (size == 0) return;
        const uint32_t lsa0 = lsa & 0x3FFF0u;
        for (uint32_t off = 0; off < size; off += 16) {
            uint8_t buf[16] = {};
            for (uint32_t j = 0; j < 16 && (off + j) < size; j++) {
                try {
                    buf[j] = mem.r8(static_cast<uint64_t>(ea) + off + j);
                } catch (...) {
                    error = "SPU DMA GET: guest address out of range";
                    ok = false;
                    return;
                }
            }
            std::memcpy(ls + ((lsa0 + off) & kSpuLsMask), buf, 16);
        }
        lastLsa = lsa0;
        lastDmaEa = ea;
        lastDmaSize = size;
        dmaTransfers++;
    };

    auto dmaPut = [&](uint32_t ea, uint32_t lsa, uint32_t size, bool& ok) {
        ok = true;
        if (size == 0) return;
        const uint32_t lsa0 = lsa & 0x3FFF0u;
        for (uint32_t off = 0; off < size; off += 16) {
            for (uint32_t j = 0; j < 16 && (off + j) < size; j++) {
                try {
                    mem.w8(static_cast<uint64_t>(ea) + off + j, ls[(lsa0 + off + j) & kSpuLsMask]);
                } catch (...) {
                    error = "SPU DMA PUT: guest address out of range";
                    ok = false;
                    return;
                }
            }
        }
        lastLsa = lsa0;
        lastDmaEa = ea;
        lastDmaSize = size;
        dmaTransfers++;
    };

    auto atomicGet = [&](uint32_t ea, uint32_t lsa) -> bool {
        try {
            for (uint32_t j = 0; j < 128; j++) ls[((lsa & 0x3FF80u) + j) & kSpuLsMask] = mem.r8((ea & ~127u) + j);
        } catch (...) {
            error = "SPU GETLLAR: guest address out of range";
            return false;
        }
        atomicStat = 0;  // MFC_GETLLAR_SUCCESS
        atomicStatReady = true;
        dmaTransfers++;
        return true;
    };
    auto atomicPut = [&](uint32_t ea, uint32_t lsa, uint32_t stat) -> bool {
        try {
            for (uint32_t j = 0; j < 128; j++) mem.w8((ea & ~127u) + j, ls[((lsa & 0x3FF80u) + j) & kSpuLsMask]);
        } catch (...) {
            error = "SPU PUTLLC: guest address out of range";
            return false;
        }
        atomicStat = stat;
        atomicStatReady = true;
        dmaTransfers++;
        return true;
    };

    auto finishTag = [&](uint32_t tag) {
        mfcDone |= (1u << (tag & 0x1Fu));
        checkTagUpdate();
    };

    // Executes one MFC command (MFC_Cmd channel write).
    auto execMfcCmd = [&](uint32_t cmdByte) -> bool {
        const uint32_t cmd = cmdByte & 0xFFu;
        const uint32_t tag = mfcTag & 0x1Fu;
        const uint32_t ea32 = ((mfcEah & 0xFFFFu) << 16) | (mfcEal & 0xFFFFu);
        // Effective address is a 32-bit guest address built from EAH and EAL.
        // Barrier / sync commands carry no data and just complete the tag.
        if ((cmd & 0xF0u) == 0x40u && (cmd & 0x08u) == 0) {
            // MFC_GET family (GET/GETB/GETF/GETS)
            bool ok = false;
            dmaGet(ea32, mfcLsa, mfcSize, ok);
            if (!ok) return false;
            finishTag(tag);
            return true;
        }
        if ((cmd & 0xF0u) == 0x20u && (cmd & 0x08u) == 0) {
            // MFC_PUT family
            bool ok = false;
            dmaPut(ea32, mfcLsa, mfcSize, ok);
            if (!ok) return false;
            finishTag(tag);
            return true;
        }
        if (cmd == 0x24u || cmd == 0x25u || cmd == 0x26u || cmd == 0x27u) {
            // MFC_PUTL (DMA list): 16-byte entries {u32 EAH, u32 EAL, u32 size, u32 pad}
            uint32_t lsa = mfcLsa & 0x3FFF0u;
            for (int e = 0; e < 256; e++) {
                const uint8_t* p = ls + ((mfcLsa + static_cast<uint32_t>(e) * 16u) & kSpuLsMask);
                const uint32_t eah = rd32be(p + 0);
                const uint32_t eal = rd32be(p + 4);
                const uint32_t sz = rd32be(p + 8);
                if (sz == 0) break;
                bool ok = false;
                dmaPut(((eah & 0xFFFFu) << 16) | (eal & 0xFFFFu), lsa, sz, ok);
                if (!ok) return false;
                lsa = (lsa + sz + 0xFu) & ~0xFu;
            }
            finishTag(tag);
            return true;
        }
        if (cmd == 0x44u || cmd == 0x45u || cmd == 0x46u || cmd == 0x47u) {
            uint32_t lsa = mfcLsa & 0x3FFF0u;
            for (int e = 0; e < 256; e++) {
                const uint8_t* p = ls + ((mfcLsa + static_cast<uint32_t>(e) * 16u) & kSpuLsMask);
                const uint32_t eah = rd32be(p + 0);
                const uint32_t eal = rd32be(p + 4);
                const uint32_t sz = rd32be(p + 8);
                if (sz == 0) break;
                bool ok = false;
                dmaGet(((eah & 0xFFFFu) << 16) | (eal & 0xFFFFu), lsa, sz, ok);
                if (!ok) return false;
                lsa = (lsa + sz + 0xFu) & ~0xFu;
            }
            finishTag(tag);
            return true;
        }
        if (cmd == 0xD0u) {  // MFC_GETLLAR
            if (!atomicGet(ea32, mfcLsa)) return false;
            finishTag(tag);
            return true;
        }
        if (cmd == 0xB4u) {  // MFC_PUTLLC
            if (!atomicPut(ea32, mfcLsa, 0)) return false;  // success
            finishTag(tag);
            return true;
        }
        if (cmd == 0xB0u) {  // MFC_PUTLLUC
            if (!atomicPut(ea32, mfcLsa, 0x20u)) return false;  // PUTLLUC_SUCCESS
            finishTag(tag);
            return true;
        }
        if (cmd == 0xB8u) {  // MFC_PUTQLLUC
            if (!atomicPut(ea32, mfcLsa, 0x20u)) return false;
            finishTag(tag);
            return true;
        }
        if (cmd == 0xA0u || cmd == 0xA1u || cmd == 0xA2u) {  // MFC_SNDSIG
            atomicStat = 0x40u;  // MFC_SNDSIG_SUCCESS
            atomicStatReady = true;
            finishTag(tag);
            return true;
        }
        // Barrier / sync / unknown no-data commands: complete the tag.
        finishTag(tag);
        return true;
    };

    // ---- channel access ------------------------------------------------
    auto readChannel = [&](int ch, uint32_t& out) -> bool {
        switch (ch) {
            case 0:  // SPU_RdEventStat
                if ((eventStat & eventMask) == 0) {
                    blockedChannel = ch;
                    return false;
                }
                out = eventStat & eventMask;
                eventStat = 0;
                return true;
            case 8:  // SPU_RdDec
                out = dec;
                return true;
            case 11:  // SPU_RdEventMask
                out = eventMask;
                return true;
            case 12:  // MFC_RdTagMask
                out = mfcTagMask;
                return true;
            case 13:  // SPU_RdMachStat
                out = 0;
                return true;
            case 15:  // SPU_RdSRR0
                out = srr0;
                return true;
            case 24:  // MFC_RdTagStat
                if (!mfcTagStatReady) {
                    blockedChannel = ch;
                    return false;
                }
                out = mfcTagStat;
                mfcDone &= ~mfcTagStat;
                mfcTagStat = 0;
                mfcTagStatReady = false;
                return true;
            case 25:  // MFC_RdListStallStat
                out = 0;
                return true;
            case 27:  // MFC_RdAtomicStat
                if (!atomicStatReady) {
                    blockedChannel = ch;
                    return false;
                }
                out = atomicStat;
                atomicStat = 0;
                atomicStatReady = false;
                return true;
            case 29:  // SPU_RdInMbox
                if (inMboxCount == 0) {
                    blockedChannel = ch;
                    return false;
                }
                out = popInMbox();
                return true;
            case 3:
            case 4: {  // SPU_RdSigNotify1/2
                const int i = ch - 3;
                if (!sigNotifyReady[i]) {
                    blockedChannel = ch;
                    return false;
                }
                out = sigNotify[i];
                sigNotifyReady[i] = false;
                return true;
            }
            default:
                out = 0;
                return true;
        }
    };

    auto writeChannel = [&](int ch, uint32_t v) -> bool {
        switch (ch) {
            case 1:  // SPU_WrEventMask
                eventMask = v;
                return true;
            case 2:  // SPU_WrEventAck
                eventStat &= ~v;
                return true;
            case 7:  // SPU_WrDec
                dec = v;
                return true;
            case 9:  // MFC_WrMSSyncReq
                return true;
            case 14:  // SPU_WrSRR0
                srr0 = v;
                return true;
            case 16: mfcLsa = v; return true;
            case 17: mfcEah = v; return true;
            case 18: mfcEal = v; return true;
            case 19: mfcSize = v & 0xFFFFu; return true;
            case 20: mfcTag = v & 0x1Fu; return true;
            case 21: return execMfcCmd(v);
            case 22:  // MFC_WrTagMask
                mfcTagMask = v;
                checkTagUpdate();
                return true;
            case 23: {  // MFC_WrTagUpdate
                const uint32_t upd = v;
                const uint32_t completed = mfcDone & mfcTagMask;
                if (upd == 0) {
                    mfcTagUpd = 0;
                    mfcTagStat = completed;
                    mfcTagStatReady = true;
                } else if (upd == 1 && completed != 0) {
                    mfcTagUpd = 0;
                    mfcTagStat = completed;
                    mfcTagStatReady = true;
                } else if (upd == 2 && completed == mfcTagMask) {
                    mfcTagUpd = 0;
                    mfcTagStat = completed;
                    mfcTagStatReady = true;
                } else {
                    mfcTagUpd = upd;
                }
                return true;
            }
            case 26: return true;  // MFC_WrListStallAck
            case 28:  // SPU_WrOutMbox
                outMbox = v;
                if (host.onOutMbox) host.onOutMbox(host.user, *this, v, false);
                return true;
            case 30:  // SPU_WrOutIntrMbox
                outIntrMbox = v;
                if (host.onOutMbox) host.onOutMbox(host.user, *this, v, true);
                return true;
            default:
                return true;
        }
    };

    auto readChannelCount = [&](int ch) -> uint32_t {
        switch (ch) {
            case 0: return (eventStat & eventMask) ? 1u : 0u;
            case 3: return sigNotifyReady[0] ? 1u : 0u;
            case 4: return sigNotifyReady[1] ? 1u : 0u;
            case 24: return mfcTagStatReady ? 1u : 0u;
            case 27: return atomicStatReady ? 1u : 0u;
            case 29: return static_cast<uint32_t>(inMboxCount);
            case 28: return 1;
            case 30: return 1;
            default: return 1;
        }
    };

    for (uint64_t step = 0; step < maxSteps; step++) {
        steps++;
        const uint32_t at = pc & 0x3FFFCu;
        const uint32_t w = rd32be(ls + at);
        const uint32_t op = (w >> 21) & 0x7FFu;
        const int rt = static_cast<int>(w & 0x7Fu);
        const int ra = static_cast<int>((w >> 7) & 0x7Fu);
        const int rb = static_cast<int>((w >> 14) & 0x7Fu);
        const int rt4 = static_cast<int>((w >> 21) & 0x7Fu);
        const int32_t si7 = sext(static_cast<uint32_t>(w >> 14) & 0x7Fu, 7);
        const int32_t si10 = sext(static_cast<uint32_t>(w >> 14) & 0x3FFu, 10);
        const int32_t si16 = sext(static_cast<uint32_t>(w >> 7) & 0xFFFFu, 16);
        const uint32_t i16 = (w >> 7) & 0xFFFFu;

        bool branched = false;
        auto branch = [&](uint32_t target, int linkReg) -> bool {
            target &= 0x3FFFCu;
            if (linkReg >= 0) setWord0(*this, linkReg, (at + 4) & 0x3FFFCu);
            if (host.onBranch && host.onBranch(host.user, *this, target)) return true;
            pc = target;
            branched = true;
            return true;
        };

        // ---- RRR format (4-bit opcode, 0x400..0x7ff in the 11-bit space) ----
        if (op >= 0x400u && op < 0x800u) {
            const int rrr = static_cast<int>(op >> 7);  // 8..15
            if (rrr == 8) {  // selb rt4, ra, rb, rc
                for (int i = 0; i < 4; i++) {
                    const uint32_t c = gpr[rb][i];
                    gpr[rt4][i] = (gpr[ra][i] & ~c) | (gpr[rt][i] & c);
                }
            } else if (rrr == 11) {  // shufb rt4, ra, rb, rc
                uint8_t src[32];
                for (int i = 0; i < 16; i++) {
                    src[i] = rbyte(*this, ra, i);
                    src[16 + i] = rbyte(*this, rb, i);
                }
                uint8_t res[16];
                for (int i = 0; i < 16; i++) {
                    const uint8_t s = rbyte(*this, rt, i);
                    if ((s & 0xE0u) == 0xE0u) res[i] = 0x80;
                    else if ((s & 0xC0u) == 0xC0u) res[i] = 0xFF;
                    else if ((s & 0xC0u) == 0x80u) res[i] = 0x00;
                    else res[i] = src[s & 0x1Fu];
                }
                for (int i = 0; i < 16; i++) setRbyte(*this, rt4, i, res[i]);
            } else {
                return fail("unsupported RRR opcode", w);
            }
            if (!branched) pc = (at + 4) & 0x3FFFCu;
            continue;
        }

        // ---- RI7 immediates ----
        if (op == 0x78u) {  // roti
            for (int i = 0; i < 4; i++) gpr[rt][i] = rotl32(gpr[ra][i], si7 & 31);
        } else if (op == 0x79u) {  // rotmi
            const int sh = (0 - si7) & 0x3F;
            for (int i = 0; i < 4; i++) gpr[rt][i] = sh >= 32 ? 0 : (gpr[ra][i] >> sh);
        } else if (op == 0x7Au) {  // rotmai
            const int sh = (0 - si7) & 0x3F;
            for (int i = 0; i < 4; i++) {
                const int32_t v = static_cast<int32_t>(gpr[ra][i]);
                gpr[rt][i] = static_cast<uint32_t>(sh >= 32 ? (v >> 31) : (v >> sh));
            }
        } else if (op == 0x7Bu) {  // shli
            const int sh = si7 & 0x3F;
            for (int i = 0; i < 4; i++) gpr[rt][i] = sh >= 32 ? 0 : (gpr[ra][i] << sh);
        } else if (op == 0x7Cu) {  // rothi
            for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rotl16(rhalf(*this, ra, i), si7 & 15));
        } else if (op == 0x7Du) {  // rothmi
            const int sh = (0 - si7) & 0x1F;
            for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, sh >= 16 ? 0 : static_cast<uint16_t>(rhalf(*this, ra, i) >> sh));
        } else if (op == 0x7Eu) {  // rotmahi
            const int sh = (0 - si7) & 0x1F;
            for (int i = 0; i < 8; i++) {
                const int16_t v = static_cast<int16_t>(rhalf(*this, ra, i));
                setRhalf(*this, rt, i, static_cast<uint16_t>(sh >= 16 ? (v >> 15) : (v >> sh)));
            }
        } else if (op == 0x7Fu) {  // shlhi
            const int sh = si7 & 0x1F;
            for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, sh >= 16 ? 0 : static_cast<uint16_t>(rhalf(*this, ra, i) << sh));
        } else if (op >= 0x1F4u && op <= 0x1F7u) {  // cbd/chd/cwd/cdd
            uint8_t base[16];
            for (int i = 0; i < 16; i++) base[i] = static_cast<uint8_t>(0x10 + i);
            const uint32_t pos = (~(static_cast<uint32_t>(si7) + gpr[ra][0])) & 0xFu;
            if (op == 0x1F4u) {  // cbd
                base[pos] = 0x03;
            } else if (op == 0x1F5u) {  // chd
                base[(pos & 0xEu)] = 0x02;
                base[(pos & 0xEu) + 1] = 0x03;
            } else if (op == 0x1F6u) {  // cwd
                const uint32_t p = pos & 0xCu;
                base[p] = 0x00; base[p + 1] = 0x01; base[p + 2] = 0x02; base[p + 3] = 0x03;
            } else {  // cdd
                const uint32_t p = pos & 0x8u;
                for (int i = 0; i < 8; i++) base[p + i] = static_cast<uint8_t>(i);
            }
            for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, base[i]);
        } else if (op >= 0x1F8u && op <= 0x1FFu) {
            // Quadword bit/byte rotate and shift immediates.
            uint8_t a[16], res[16];
            for (int i = 0; i < 16; i++) a[i] = rbyte(*this, ra, i);
            if (op == 0x1FCu || op == 0x1FDu || op == 0x1FFu) {  // rotqbyi, rotqmbyi, shlqbyi
                int n;
                if (op == 0x1FCu) {  // rotqbyi: rotate left by bytes
                    n = si7 & 0x0F;
                    for (int i = 0; i < 16; i++) res[i] = a[(i + n) & 0x0F];
                } else if (op == 0x1FFu) {  // shlqbyi
                    n = si7 & 0x1F;
                    for (int i = 0; i < 16; i++) res[i] = (i + n < 16) ? a[i + n] : 0;
                } else {  // rotqmbyi
                    n = (0 - si7) & 0x1F;
                    for (int i = 0; i < 16; i++) res[i] = (i + n < 16) ? a[i + n] : 0;
                }
                for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
            } else {  // bit-level: rotqbii, rotqmbii, shlqbii
                __uint128_t v = 0, r128 = 0;
                for (int i = 0; i < 16; i++) v = (v << 8) | a[i];
                if (op == 0x1F8u) {  // rotqbii: rotate left by bits
                    const int n = si7 & 0x7;
                    r128 = n ? ((v << n) | (v >> (128 - n))) : v;
                } else if (op == 0x1FBu) {  // shlqbii
                    const int n = si7 & 0x7;
                    r128 = n ? (v << n) : v;
                } else {  // rotqmbii
                    const int n = (0 - si7) & 0x7F;
                    r128 = n >= 128 ? 0 : (v << n);
                }
                for (int i = 15; i >= 0; i--) { res[i] = static_cast<uint8_t>(r128 & 0xFF); r128 >>= 8; }
                for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
            }
        } else if (op >= 0x80u && op <= 0x9Fu) {
            // HBRA / HBRR: branch-target prefetch hints. No architectural
            // effect, so they behave like a NOP.
        } else if (op >= 0x210u && op <= 0x21Fu) {
            // ILA: insert literal address (18-bit immediate into all lanes).
            const uint32_t imm18 = (w >> 7) & 0x3FFFFu;
            for (int i = 0; i < 4; i++) gpr[rt][i] = imm18;
        } else if (op >= 0x20u && op <= 0x3FFu &&
                   ([](uint32_t v) {
                       switch (v) {
                           case 0x04: case 0x05: case 0x06: case 0x0C: case 0x0D:
                           case 0x14: case 0x15: case 0x16: case 0x1C: case 0x1D:
                           case 0x24: case 0x34: case 0x44: case 0x45: case 0x46:
                           case 0x4C: case 0x4D: case 0x4E: case 0x4F: case 0x5C:
                           case 0x5D: case 0x5E: case 0x5F: case 0x74: case 0x75:
                           case 0x7C: case 0x7D: case 0x7E: case 0x7F:
                               return true;
                           default:
                               return false;
                       }
                   })(op >> 3)) {
            // ---- RI10 immediates (op = v<<3 | top bits of i10) ----
            const uint32_t v = op >> 3;
            bool handled = true;
            switch (v) {
                case 0x04: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] | static_cast<uint32_t>(si10); break;
                case 0x05: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) | static_cast<uint16_t>(si10)); break;
                case 0x06: for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rbyte(*this, ra, i) | static_cast<uint8_t>(si10)); break;
                case 0x0C: for (int i = 0; i < 4; i++) gpr[rt][i] = static_cast<uint32_t>(si10) - gpr[ra][i]; break;
                case 0x0D: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<uint16_t>(si10) - rhalf(*this, ra, i)); break;
                case 0x14: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] & static_cast<uint32_t>(si10); break;
                case 0x15: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) & static_cast<uint16_t>(si10)); break;
                case 0x16: for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rbyte(*this, ra, i) & static_cast<uint8_t>(si10)); break;
                case 0x1C: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] + static_cast<uint32_t>(si10); break;
                case 0x1D: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<uint16_t>(rhalf(*this, ra, i) + static_cast<uint16_t>(si10))); break;
                case 0x24: {  // stqd
                    const uint32_t addr = (gpr[ra][0] + static_cast<uint32_t>(si10 * 16)) & 0x3FFF0u;
                    for (int i = 0; i < 16; i++) ls[(addr + i) & kSpuLsMask] = rbyte(*this, rt, i);
                    break;
                }
                case 0x34: {  // lqd
                    const uint32_t addr = (gpr[ra][0] + static_cast<uint32_t>(si10 * 16)) & 0x3FFF0u;
                    uint8_t b[16];
                    for (int i = 0; i < 16; i++) b[i] = ls[(addr + i) & kSpuLsMask];
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, b[i]);
                    break;
                }
                case 0x44: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] ^ static_cast<uint32_t>(si10); break;
                case 0x45: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) ^ static_cast<uint16_t>(si10)); break;
                case 0x46: for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rbyte(*this, ra, i) ^ static_cast<uint8_t>(si10)); break;
                case 0x4C: for (int i = 0; i < 4; i++) gpr[rt][i] = static_cast<int32_t>(gpr[ra][i]) > si10 ? 0xFFFFFFFFu : 0; break;
                case 0x4D: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<int16_t>(rhalf(*this, ra, i)) > static_cast<int16_t>(si10) ? 0xFFFF : 0); break;
                case 0x4E: for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, static_cast<int8_t>(rbyte(*this, ra, i)) > static_cast<int8_t>(si10) ? 0xFF : 0); break;
                case 0x4F: {  // hgti: halt if word0 > si10 (treated as trap)
                    if (static_cast<int32_t>(gpr[rt][0]) > si10) setWord0(*this, rt, gpr[rt][0]);
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<int16_t>(rhalf(*this, ra, i)) > static_cast<int16_t>(si10) ? 0xFFFF : 0);
                    break;
                }
                case 0x5C: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] > static_cast<uint32_t>(si10) ? 0xFFFFFFFFu : 0; break;
                case 0x5D: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) > static_cast<uint16_t>(si10) ? 0xFFFF : 0); break;
                case 0x5E: for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rbyte(*this, ra, i) > static_cast<uint8_t>(si10) ? 0xFF : 0); break;
                case 0x5F: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) > static_cast<uint16_t>(si10) ? 0xFFFF : 0); break;
                case 0x74: {  // mpyi
                    const int32_t imm = static_cast<int16_t>(si10 & 0xFFFF);
                    for (int i = 0; i < 4; i++) {
                        const uint32_t a = gpr[ra][i];
                        const int32_t lo = static_cast<int16_t>(a & 0xFFFFu);
                        const int32_t hi = static_cast<int16_t>((a >> 16) & 0xFFFFu);
                        gpr[rt][i] = static_cast<uint32_t>(lo * imm + hi * imm);
                    }
                    break;
                }
                case 0x75: {  // mpyui
                    const uint32_t imm = static_cast<uint16_t>(si10 & 0xFFFF);
                    for (int i = 0; i < 4; i++) gpr[rt][i] = (gpr[ra][i] & 0xFFFFu) * imm;
                    break;
                }
                case 0x7C: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] == static_cast<uint32_t>(si10) ? 0xFFFFFFFFu : 0; break;
                case 0x7D: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) == static_cast<uint16_t>(si10) ? 0xFFFF : 0); break;
                case 0x7E: for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rbyte(*this, ra, i) == static_cast<uint8_t>(si10) ? 0xFF : 0); break;
                case 0x7F: {  // heqi: halt if equal (assert trap) -> signal error
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rbyte(*this, ra, i) == static_cast<uint8_t>(si10) ? 0xFF : 0);
                    const bool hit = (gpr[ra][0] == static_cast<uint32_t>(si10));
                    if (hit) {
                        error = "SPU heqi trap (assert) at pc=0x" + std::to_string(at);
                        return SpuRunStatus::Error;
                    }
                    for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] == static_cast<uint32_t>(si10) ? 0xFFFFFFFFu : 0;
                    break;
                }
                default: handled = false; break;
            }
            if (!handled) return fail("unsupported RI10 opcode", w);
        } else if (op >= 0x100u && op <= 0x307u &&
                   ([](uint32_t v) {
                       return v == 0x40 || v == 0x41 || v == 0x42 || v == 0x44 || v == 0x46 || v == 0x47 ||
                              (v >= 0x60 && v <= 0x67) || v == 0x81 || v == 0x82 || v == 0x83 || v == 0xC1;
                   })(op >> 2)) {
            // ---- RI16 immediates (op = v<<2 | 2 low bits, 9-bit opcode) ----
            const uint32_t v = op >> 2;
            bool handled = true;
            switch (v) {
                case 0x40:  // brz
                    if (gpr[rt][0] == 0) branch(branchTarget(at, si16), -1);
                    break;
                case 0x41: {  // stqa
                    const uint32_t addr = lsAbsTarget(si16);
                    for (int i = 0; i < 16; i++) ls[(addr + i) & kSpuLsMask] = rbyte(*this, rt, i);
                    break;
                }
                case 0x42:  // brnz
                    if (gpr[rt][0] != 0) branch(branchTarget(at, si16), -1);
                    break;
                case 0x44:  // brhz
                    if (rhalf(*this, rt, 0) == 0) branch(branchTarget(at, si16), -1);
                    break;
                case 0x46:  // brhnz
                    if (rhalf(*this, rt, 0) != 0) branch(branchTarget(at, si16), -1);
                    break;
                case 0x47: {  // stqr
                    const uint32_t addr = lsTarget(at, si16);
                    for (int i = 0; i < 16; i++) ls[(addr + i) & kSpuLsMask] = rbyte(*this, rt, i);
                    break;
                }
                case 0x60: branch(branchTarget(at, si16), -1); break;  // bra
                case 0x61: {  // lqa
                    const uint32_t addr = lsAbsTarget(si16);
                    uint8_t b[16];
                    for (int i = 0; i < 16; i++) b[i] = ls[(addr + i) & kSpuLsMask];
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, b[i]);
                    break;
                }
                case 0x62: branch(branchTarget(at, si16), rt); break;  // brasl
                case 0x64: branch(branchTarget(at, si16), -1); break;  // br
                case 0x65: {  // fsmbi
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, ((i16 >> (15 - i)) & 1u) ? 0xFF : 0x00);
                    break;
                }
                case 0x66: branch(branchTarget(at, si16), rt); break;  // brsl
                case 0x67: {  // lqr
                    const uint32_t addr = lsTarget(at, si16);
                    uint8_t b[16];
                    for (int i = 0; i < 16; i++) b[i] = ls[(addr + i) & kSpuLsMask];
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, b[i]);
                    break;
                }
                case 0x81: for (int i = 0; i < 4; i++) gpr[rt][i] = static_cast<uint32_t>(si16); break;  // il
                case 0x82: for (int i = 0; i < 4; i++) gpr[rt][i] = i16 << 16; break;  // ilhu
                case 0x83: for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<uint16_t>(i16)); break;  // ilh
                case 0xC1: for (int i = 0; i < 4; i++) gpr[rt][i] |= i16; break;  // iohl
                default: handled = false; break;
            }
            if (!handled) return fail("unsupported RI18/RI16 opcode", w);
        } else {
            // ---- RR format (11-bit opcode) ----
            switch (op) {
                case 0x000: {  // stop
                    pc = at;
                    stopCode = w & 0x3FFFu;
                    if (host.onStop && host.onStop(host.user, stopCode)) {
                        pc = (at + 4) & 0x3FFFCu;
                        break;
                    }
                    stopped = true;
                    blockedChannel = -2;
                    return SpuRunStatus::Stopped;
                }
                case 0x001:  // lnop
                case 0x002:  // sync
                case 0x003:  // dsync
                case 0x201:  // nop
                    break;
                case 0x00C: setWord0(*this, rt, sp); break;  // mfspr (SP)
                case 0x10C: sp = gpr[rt][0]; break;          // mtspr
                case 0x00D: {  // rdch
                    uint32_t out = 0;
                    if (!readChannel(ra, out)) return SpuRunStatus::Blocked;
                    setWord0(*this, rt, out);
                    break;
                }
                case 0x10D: {  // wrch (channel = ra field, value = rt preferred word)
                    if (!writeChannel(ra, gpr[rt][0])) return SpuRunStatus::Error;
                    break;
                }
                case 0x00F:  // rchcnt
                    setWord0(*this, rt, readChannelCount(ra));
                    break;
                case 0x040: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[rb][i] - gpr[ra][i]; break;  // sf
                case 0x041: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] | gpr[rb][i]; break;  // or
                case 0x042:  // bg
                    for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] < gpr[rb][i] ? 1u : 0u;
                    break;
                case 0x048:  // sfh
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<uint16_t>(rhalf(*this, rb, i) - rhalf(*this, ra, i)));
                    break;
                case 0x049: for (int i = 0; i < 4; i++) gpr[rt][i] = ~(gpr[ra][i] | gpr[rb][i]); break;  // nor
                case 0x053:  // absdb
                    for (int i = 0; i < 16; i++) {
                        const int d = static_cast<int>(rbyte(*this, ra, i)) - static_cast<int>(rbyte(*this, rb, i));
                        setRbyte(*this, rt, i, static_cast<uint8_t>(d < 0 ? -d : d));
                    }
                    break;
                case 0x0C0: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] + gpr[rb][i]; break;  // a
                case 0x0C1: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] & gpr[rb][i]; break;  // and
                case 0x0C2:  // cg
                    for (int i = 0; i < 4; i++)
                        gpr[rt][i] = (static_cast<uint64_t>(gpr[ra][i]) + gpr[rb][i]) >> 32 ? 1u : 0u;
                    break;
                case 0x0C8:  // ah
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<uint16_t>(rhalf(*this, ra, i) + rhalf(*this, rb, i)));
                    break;
                case 0x0C9: for (int i = 0; i < 4; i++) gpr[rt][i] = ~(gpr[ra][i] & gpr[rb][i]); break;  // nand
                case 0x0D3:  // avgb
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, static_cast<uint8_t>((static_cast<unsigned>(rbyte(*this, ra, i)) + rbyte(*this, rb, i) + 1) >> 1));
                    break;
                case 0x340:  // addx
                    for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] + gpr[rb][i] + (gpr[rt][i] & 1u);
                    break;
                case 0x341:  // sfx
                    for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[rb][i] - gpr[ra][i] - ((~gpr[rt][i]) & 1u);
                    break;
                case 0x058:  // rot (byte rotate)
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rotl8(rbyte(*this, ra, i), rbyte(*this, rb, i)));
                    break;
                case 0x059:  // rotm (byte rotate & mask = left shift)
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, static_cast<uint8_t>(rbyte(*this, ra, i) << (rbyte(*this, rb, i) & 7)));
                    break;
                case 0x05A:  // rotma
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, static_cast<uint8_t>(static_cast<int8_t>(rbyte(*this, ra, i)) >> ((0 - rbyte(*this, rb, i)) & 7)));
                    break;
                case 0x05B:  // shl (word)
                    for (int i = 0; i < 4; i++) {
                        const uint32_t sh = gpr[rb][i] & 0x3Fu;
                        gpr[rt][i] = sh >= 32 ? 0 : (gpr[ra][i] << sh);
                    }
                    break;
                case 0x05C:  // roth (halfword rotate)
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rotl16(rhalf(*this, ra, i), rhalf(*this, rb, i)));
                    break;
                case 0x05D:  // rothm
                    for (int i = 0; i < 8; i++) {
                        const uint32_t sh = rhalf(*this, rb, i) & 0x1Fu;
                        setRhalf(*this, rt, i, sh >= 16 ? 0 : static_cast<uint16_t>(rhalf(*this, ra, i) << sh));
                    }
                    break;
                case 0x05E:  // rotmah
                    for (int i = 0; i < 8; i++) {
                        const int sh = (0 - rhalf(*this, rb, i)) & 0x1F;
                        const int16_t v = static_cast<int16_t>(rhalf(*this, ra, i));
                        setRhalf(*this, rt, i, static_cast<uint16_t>(sh >= 16 ? (v >> 15) : (v >> sh)));
                    }
                    break;
                case 0x05F:  // shlh
                    for (int i = 0; i < 8; i++) {
                        const uint32_t sh = rhalf(*this, rb, i) & 0x1Fu;
                        setRhalf(*this, rt, i, sh >= 16 ? 0 : static_cast<uint16_t>(rhalf(*this, ra, i) << sh));
                    }
                    break;
                case 0x1CC: {  // rotqbybi
                    const int n = (gpr[rb][0] >> 3) & 0x0F;
                    uint8_t a[16], res[16];
                    for (int i = 0; i < 16; i++) a[i] = rbyte(*this, ra, i);
                    for (int i = 0; i < 16; i++) res[i] = a[(i + n) & 0x0F];
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
                    break;
                }
                case 0x1CD: {  // rotqmbybi
                    const int n = (0 - static_cast<int>(gpr[rb][0] >> 3)) & 0x1F;
                    uint8_t a[16], res[16];
                    for (int i = 0; i < 16; i++) a[i] = rbyte(*this, ra, i);
                    for (int i = 0; i < 16; i++) res[i] = (i + n < 16) ? a[i + n] : 0;
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
                    break;
                }
                case 0x1CF: {  // shlqbybi
                    const int n = (gpr[rb][0] >> 3) & 0x1F;
                    uint8_t a[16], res[16];
                    for (int i = 0; i < 16; i++) a[i] = rbyte(*this, ra, i);
                    for (int i = 0; i < 16; i++) res[i] = (i + n < 16) ? a[i + n] : 0;
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
                    break;
                }
                case 0x1D8:  // rotqbi
                case 0x1D9:  // rotqmbi
                case 0x1DB: {  // shlqbi
                    uint8_t a[16], res[16];
                    for (int i = 0; i < 16; i++) a[i] = rbyte(*this, ra, i);
                    __uint128_t v = 0, r128 = 0;
                    for (int i = 0; i < 16; i++) v = (v << 8) | a[i];
                    if (op == 0x1D8u) {
                        const int n = gpr[rb][0] & 0x7;
                        r128 = n ? ((v << n) | (v >> (128 - n))) : v;
                    } else if (op == 0x1DBu) {
                        const int n = gpr[rb][0] & 0x7;
                        r128 = n ? (v << n) : v;
                    } else {
                        const int n = (0 - static_cast<int>(gpr[rb][0])) & 0x7F;
                        r128 = n >= 128 ? 0 : (v << n);
                    }
                    for (int i = 15; i >= 0; i--) { res[i] = static_cast<uint8_t>(r128 & 0xFF); r128 >>= 8; }
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
                    break;
                }
                case 0x1DC: {  // rotqby
                    const int n = gpr[rb][0] & 0x0F;
                    uint8_t a[16], res[16];
                    for (int i = 0; i < 16; i++) a[i] = rbyte(*this, ra, i);
                    for (int i = 0; i < 16; i++) res[i] = a[(i + n) & 0x0F];
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
                    break;
                }
                case 0x1DD: {  // rotqmby
                    const int n = (0 - static_cast<int>(gpr[rb][0])) & 0x1F;
                    uint8_t a[16], res[16];
                    for (int i = 0; i < 16; i++) a[i] = rbyte(*this, ra, i);
                    for (int i = 0; i < 16; i++) res[i] = (i + n < 16) ? a[i + n] : 0;
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
                    break;
                }
                case 0x1DF: {  // shlqby
                    const int n = gpr[rb][0] & 0x1F;
                    uint8_t a[16], res[16];
                    for (int i = 0; i < 16; i++) a[i] = rbyte(*this, ra, i);
                    for (int i = 0; i < 16; i++) res[i] = (i + n < 16) ? a[i + n] : 0;
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, res[i]);
                    break;
                }
                case 0x1B0: {  // gb
                    uint32_t v = 0;
                    for (int i = 0; i < 8; i++) v |= static_cast<uint32_t>(rbyte(*this, ra, i) & 1u) << (7 - i);
                    setWord0(*this, rt, v);
                    break;
                }
                case 0x1B1: {  // gbh
                    uint32_t v = 0;
                    for (int i = 0; i < 8; i++) v |= static_cast<uint32_t>(rhalf(*this, ra, i) & 1u) << (7 - i);
                    setWord0(*this, rt, v);
                    break;
                }
                case 0x1B2: {  // gbb
                    uint32_t v = 0;
                    for (int i = 0; i < 16; i++) v |= static_cast<uint32_t>(rbyte(*this, ra, i) & 1u) << (15 - i);
                    setWord0(*this, rt, v);
                    break;
                }
                case 0x1B4:  // fsm
                    for (int i = 0; i < 4; i++) gpr[rt][i] = (gpr[ra][0] & (1u << i)) ? 0xFFFFFFFFu : 0;
                    break;
                case 0x1B5: {  // fsmh
                    const uint32_t v = gpr[ra][0] & 0xFFu;
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, ((v >> (7 - i)) & 1u) ? 0xFFFF : 0);
                    break;
                }
                case 0x1B6: {  // fsmb
                    const uint32_t v = gpr[ra][0] & 0xFFFFu;
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, ((v >> (15 - i)) & 1u) ? 0xFF : 0);
                    break;
                }
                case 0x2A5:  // clz
                    for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] == 0 ? 32u : static_cast<uint32_t>(__builtin_clz(gpr[ra][i]));
                    break;
                case 0x2A6:  // xswd
                    for (int i = 0; i < 4; i += 2) {
                        const uint32_t lo = static_cast<uint32_t>(static_cast<int32_t>(gpr[ra][i]));
                        gpr[rt][i] = lo;
                        gpr[rt][i + 1] = lo >= 0x80000000u ? 0xFFFFFFFFu : 0;  // sign extend as (hi, lo) words
                    }
                    break;
                case 0x2AE:  // xshw
                    for (int i = 0; i < 4; i++) gpr[rt][i] = static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>(gpr[ra][i] & 0xFFFFu)));
                    break;
                case 0x2B4:  // cntb
                    for (int i = 0; i < 16; i++) {
                        const uint8_t b = rbyte(*this, ra, i);
                        setRbyte(*this, rt, i, static_cast<uint8_t>(__builtin_popcount(b)));
                    }
                    break;
                case 0x2B6:  // xsbh
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<uint16_t>(static_cast<int16_t>(static_cast<int8_t>(rhalf(*this, ra, i) & 0xFFu))));
                    break;
                case 0x1F0: {  // orx
                    uint32_t v = 0;
                    for (int i = 0; i < 4; i++) v |= gpr[ra][i];
                    setWord0(*this, rt, v);
                    break;
                }
                case 0x1C4: {  // lqx
                    const uint32_t addr = (gpr[ra][0] + gpr[rb][0]) & 0x3FFF0u;
                    uint8_t b[16];
                    for (int i = 0; i < 16; i++) b[i] = ls[(addr + i) & kSpuLsMask];
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, b[i]);
                    break;
                }
                case 0x144: {  // stqx
                    const uint32_t addr = (gpr[ra][0] + gpr[rb][0]) & 0x3FFF0u;
                    for (int i = 0; i < 16; i++) ls[(addr + i) & kSpuLsMask] = rbyte(*this, rt, i);
                    break;
                }
                case 0x1A8:  // bi
                {
                    const uint32_t target = gpr[ra][0] & 0x3FFFCu;
                    branch(target, -1);
                    break;
                }
                case 0x1A9:  // bisl
                {
                    const uint32_t target = gpr[ra][0] & 0x3FFFCu;
                    branch(target, rt);
                    break;
                }
                case 0x128: if (gpr[rt][0] == 0) branch(gpr[ra][0], -1); break;  // biz
                case 0x129: if (gpr[rt][0] != 0) branch(gpr[ra][0], -1); break;  // binz
                case 0x12A: if (rhalf(*this, rt, 0) == 0) branch(gpr[ra][0], -1); break;  // bihz
                case 0x12B: if (rhalf(*this, rt, 0) != 0) branch(gpr[ra][0], -1); break;  // bihnz
                case 0x1AC: break;  // hbr (hint only)
                case 0x241: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] ^ gpr[rb][i]; break;
                case 0x249: for (int i = 0; i < 4; i++) gpr[rt][i] = ~(gpr[ra][i] ^ gpr[rb][i]); break;
                case 0x2C1: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] & ~gpr[rb][i]; break;
                case 0x2C9: for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] | ~gpr[rb][i]; break;
                case 0x240:  // cgt
                    for (int i = 0; i < 4; i++) gpr[rt][i] = static_cast<int32_t>(gpr[ra][i]) > static_cast<int32_t>(gpr[rb][i]) ? 0xFFFFFFFFu : 0;
                    break;
                case 0x248:  // cgth
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<int16_t>(rhalf(*this, ra, i)) > static_cast<int16_t>(rhalf(*this, rb, i)) ? 0xFFFF : 0);
                    break;
                case 0x250:  // cgtb
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, static_cast<int8_t>(rbyte(*this, ra, i)) > static_cast<int8_t>(rbyte(*this, rb, i)) ? 0xFF : 0);
                    break;
                case 0x258:  // hgt
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, static_cast<int16_t>(rhalf(*this, ra, i)) > static_cast<int16_t>(rhalf(*this, rb, i)) ? 0xFFFF : 0);
                    break;
                case 0x2C0:  // clgt
                    for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] > gpr[rb][i] ? 0xFFFFFFFFu : 0;
                    break;
                case 0x2C8:  // clgth
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) > rhalf(*this, rb, i) ? 0xFFFF : 0);
                    break;
                case 0x2D0:  // clgtb
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rbyte(*this, ra, i) > rbyte(*this, rb, i) ? 0xFF : 0);
                    break;
                case 0x2D8:  // hlgt
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) > rhalf(*this, rb, i) ? 0xFFFF : 0);
                    break;
                case 0x3C0:  // ceq
                    for (int i = 0; i < 4; i++) gpr[rt][i] = gpr[ra][i] == gpr[rb][i] ? 0xFFFFFFFFu : 0;
                    break;
                case 0x3C8:  // ceqh
                    for (int i = 0; i < 8; i++) setRhalf(*this, rt, i, rhalf(*this, ra, i) == rhalf(*this, rb, i) ? 0xFFFF : 0);
                    break;
                case 0x3D0:  // ceqb
                    for (int i = 0; i < 16; i++) setRbyte(*this, rt, i, rbyte(*this, ra, i) == rbyte(*this, rb, i) ? 0xFF : 0);
                    break;
                case 0x3D8: {  // heq
                    const bool hit = gpr[ra][0] == gpr[rb][0];
                    if (hit) {
                        error = "SPU heq trap (assert) at pc=0x" + std::to_string(at);
                        return SpuRunStatus::Error;
                    }
                    break;
                }
                case 0x3C4:  // mpy
                    for (int i = 0; i < 4; i++)
                        gpr[rt][i] = static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>(gpr[ra][i] & 0xFFFFu)) *
                                                           static_cast<int32_t>(static_cast<int16_t>(gpr[rb][i] & 0xFFFFu)));
                    break;
                case 0x3CC:  // mpyu
                    for (int i = 0; i < 4; i++) gpr[rt][i] = (gpr[ra][i] & 0xFFFFu) * (gpr[rb][i] & 0xFFFFu);
                    break;
                case 0x3C5:  // mpyh
                    for (int i = 0; i < 4; i++)
                        gpr[rt][i] = static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>(gpr[ra][i] >> 16)) *
                                                           static_cast<int32_t>(static_cast<int16_t>(gpr[rb][i] & 0xFFFFu))) << 16;
                    break;
                case 0x3C7:  // mpys
                    for (int i = 0; i < 4; i++) {
                        const int32_t prod = static_cast<int32_t>(static_cast<int16_t>(gpr[ra][i] & 0xFFFFu)) *
                                             static_cast<int32_t>(static_cast<int16_t>(gpr[rb][i] & 0xFFFFu));
                        gpr[rt][i] = static_cast<uint32_t>(prod >> 16);
                    }
                    break;
                case 0x3C6:  // mpyhh
                    for (int i = 0; i < 4; i++) {
                        const int64_t prod = static_cast<int64_t>(static_cast<int16_t>(gpr[ra][i] & 0xFFFFu)) *
                                             static_cast<int16_t>(gpr[rb][i] >> 16);
                        gpr[rt][i] = static_cast<uint32_t>(prod);
                    }
                    break;
                case 0x3CE:  // mpyhhu
                    for (int i = 0; i < 4; i++) {
                        const uint64_t prod = static_cast<uint64_t>(gpr[ra][i] & 0xFFFFu) * (gpr[rb][i] >> 16);
                        gpr[rt][i] = static_cast<uint32_t>(prod);
                    }
                    break;
                default:
                    return fail("unsupported opcode", w);
            }
        }
        if (stopped) return SpuRunStatus::Stopped;
        if (blockedChannel >= 0) {
            if (blockedChannel == 100) {  // parked by a hook, not by a channel read
                blockedChannel = 100;
            }
            return SpuRunStatus::Blocked;
        }
        if (!branched) pc = (at + 4) & 0x3FFFCu;
    }
    return SpuRunStatus::StepLimit;
}

}  // namespace port
