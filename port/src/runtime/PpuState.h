// Cell PPU (PowerPC64 big-endian) guest state and inline semantic helpers.
// Included by generated lifted code.
#pragma once

#include <cstdint>
#include <limits>
#include <string>

#include "runtime/GuestMemory.h"
#include "runtime/Vmx.h"

namespace port {

class Runtime;

struct PpuState {
    uint64_t gpr[32] = {};
    double fpr[32] = {};
    alignas(16) Vr vr[32] = {};  // AltiVec / VMX vector registers
    uint32_t fpscr = 0;          // FPU status/control; exceptions are not modeled
    uint64_t vrsave = 0;
    uint64_t lr = 0;
    uint64_t ctr = 0;
    uint64_t xer = 0;   // only SO (0x80000000) and CA (0x20000000) are modeled so far
    uint64_t cr = 0;    // 32-bit condition register, CR0 in bits 28..31
    uint64_t pc = 0;
    uint64_t reserveAddr = 0;   // lwarx reservation (single-thread runtime)
    bool reserveValid = false;
    uint64_t tb = 0;            // synthetic time base for mftb
    GuestMemory* mem = nullptr;
    Runtime* rt = nullptr;
    const char* hleName = nullptr;

    static constexpr uint64_t CA = 0x20000000ull;
    static constexpr uint64_t SO = 0x80000000ull;

    [[noreturn]] void trap(uint64_t addr, const std::string& what) const;
    [[noreturn]] void unsupported(uint64_t addr, uint32_t raw, const char* family) const;
    void syscall(uint64_t addr);
    void dispatch(uint64_t target);
};

// ---- XER / CR / branch helpers -------------------------------------------

inline void ppu_set_ca(PpuState& s, bool ca) {
    if (ca) s.xer |= PpuState::CA;
    else s.xer &= ~PpuState::CA;
}

inline bool ppu_get_ca(const PpuState& s) {
    return (s.xer & PpuState::CA) != 0;
}

inline void ppu_set_cr_field(PpuState& s, int crf, bool lt, bool gt, bool eq) {
    uint64_t v = (static_cast<uint64_t>(lt) << 3) | (static_cast<uint64_t>(gt) << 2) |
                 (static_cast<uint64_t>(eq) << 1) | ((s.xer & PpuState::SO) ? 1ull : 0ull);
    int shift = 28 - 4 * (crf & 7);
    s.cr = (s.cr & ~(0xFull << shift)) | (v << shift);
}

inline void ppu_set_cr_field_raw(PpuState& s, int crf, int v) {
    int shift = 28 - 4 * (crf & 7);
    s.cr = (s.cr & ~(0xFull << shift)) | ((static_cast<uint64_t>(v) & 0xFull) << shift);
}

inline int ppu_cr_field(const PpuState& s, int crf) {
    return static_cast<int>((s.cr >> (28 - 4 * (crf & 7))) & 0xFull);
}

inline void ppu_cr0(PpuState& s, uint64_t result) {
    int64_t v = static_cast<int64_t>(result);
    ppu_set_cr_field(s, 0, v < 0, v > 0, v == 0);
}

inline bool ppu_cr_bit(const PpuState& s, uint32_t bi) {
    return ((s.cr >> (31 - (bi & 31))) & 1ull) != 0;
}

inline void ppu_set_cr_bit(PpuState& s, uint32_t bi, bool v) {
    uint64_t mask = 1ull << (31 - (bi & 31));
    if (v) s.cr |= mask;
    else s.cr &= ~mask;
}

// Branch condition (BO/BI) evaluation. Decrements CTR when BO[2] (0x04) is clear.
inline bool ppu_bc(PpuState& s, uint32_t bo, uint32_t bi) {
    bool cr_ok;
    if (bo & 0x10u) {
        cr_ok = true;
    } else {
        bool bit = ppu_cr_bit(s, bi);
        cr_ok = (bit == ((bo & 0x08u) != 0));
    }
    bool ctr_ok;
    if (bo & 0x04u) {
        ctr_ok = true;
    } else {
        s.ctr--;
        ctr_ok = ((s.ctr != 0) == ((bo & 0x02u) == 0));
    }
    return cr_ok && ctr_ok;
}

// ---- Rotate / mask helpers ------------------------------------------------

inline uint32_t ppu_mask32(int mb, int me) {
    uint32_t m = 0;
    if (mb <= me) {
        for (int i = mb; i <= me; i++) m |= (1u << (31 - i));
    } else {
        for (int i = mb; i <= 31; i++) m |= (1u << (31 - i));
        for (int i = 0; i <= me; i++) m |= (1u << (31 - i));
    }
    return m;
}

inline uint64_t ppu_mask64(int mb, int me) {
    uint64_t m = 0;
    if (mb <= me) {
        for (int i = mb; i <= me; i++) m |= (1ull << (63 - i));
    } else {
        for (int i = mb; i <= 63; i++) m |= (1ull << (63 - i));
        for (int i = 0; i <= me; i++) m |= (1ull << (63 - i));
    }
    return m;
}

inline uint32_t ppu_rotl32(uint32_t v, unsigned n) {
    n &= 31u;
    return n == 0 ? v : static_cast<uint32_t>((v << n) | (v >> (32 - n)));
}

inline uint64_t ppu_rotl64(uint64_t v, unsigned n) {
    n &= 63u;
    return n == 0 ? v : (v << n) | (v >> (64 - n));
}

inline uint64_t ppu_rlwinm(uint64_t rs, int sh, int mb, int me) {
    return ppu_rotl32(static_cast<uint32_t>(rs), static_cast<unsigned>(sh)) & ppu_mask32(mb, me);
}

inline uint64_t ppu_rlwimi(uint64_t ra, uint64_t rs, int sh, int mb, int me) {
    uint32_t m = ppu_mask32(mb, me);
    uint32_t r = ppu_rotl32(static_cast<uint32_t>(rs), static_cast<unsigned>(sh)) & m;
    return static_cast<uint32_t>(r | (static_cast<uint32_t>(ra) & ~m));
}

inline uint64_t ppu_rlwnm(uint64_t rs, uint64_t rb, int mb, int me) {
    return ppu_rotl32(static_cast<uint32_t>(rs), static_cast<unsigned>(rb & 0x1Fu)) & ppu_mask32(mb, me);
}

inline uint64_t ppu_rldicl(uint64_t rs, int sh, int mb) {
    return ppu_rotl64(rs, static_cast<unsigned>(sh)) & ppu_mask64(mb, 63);
}

inline uint64_t ppu_rldicr(uint64_t rs, int sh, int me) {
    return ppu_rotl64(rs, static_cast<unsigned>(sh)) & ppu_mask64(0, me);
}

inline uint64_t ppu_rldic(uint64_t rs, int sh, int mb) {
    return ppu_rotl64(rs, static_cast<unsigned>(sh)) & ppu_mask64(mb, 63 - sh);
}

inline uint64_t ppu_rldimi(uint64_t ra, uint64_t rs, int sh, int mb) {
    uint64_t m = ppu_mask64(mb, 63 - sh);
    return (ppu_rotl64(rs, static_cast<unsigned>(sh)) & m) | (ra & ~m);
}

// ---- Shifts (with XER[CA] where the ISA defines it) -----------------------

inline uint64_t ppu_slw(uint64_t ra, uint64_t rb) {
    unsigned n = static_cast<unsigned>(rb & 0x3Fu);
    return n >= 32 ? 0 : static_cast<uint64_t>(static_cast<uint32_t>(ra) << n);
}

inline uint64_t ppu_srw(uint64_t ra, uint64_t rb) {
    unsigned n = static_cast<unsigned>(rb & 0x3Fu);
    return n >= 32 ? 0 : static_cast<uint64_t>(static_cast<uint32_t>(ra) >> n);
}

inline uint64_t ppu_sraw(PpuState& s, uint64_t rs, uint64_t rb) {
    unsigned n = static_cast<unsigned>(rb & 0x3Fu);
    int32_t v = static_cast<int32_t>(static_cast<uint32_t>(rs));
    bool ca;
    if (n == 0) {
        ca = false;
    } else if (n >= 32) {
        ca = v < 0;
    } else {
        ca = (v < 0) && ((static_cast<uint32_t>(v) & ((1u << n) - 1u)) != 0);
    }
    ppu_set_ca(s, ca);
    if (n >= 32) return static_cast<uint64_t>(static_cast<int64_t>(v < 0 ? -1 : 0));
    return static_cast<uint64_t>(static_cast<int64_t>(v >> n));
}

inline uint64_t ppu_srawi(PpuState& s, uint64_t rs, int sh) {
    unsigned n = static_cast<unsigned>(sh & 31);
    int32_t v = static_cast<int32_t>(static_cast<uint32_t>(rs));
    bool ca = n != 0 && v < 0 && ((static_cast<uint32_t>(v) & ((1u << n) - 1u)) != 0);
    ppu_set_ca(s, ca);
    return static_cast<uint64_t>(static_cast<int64_t>(v >> n));
}

// Time base read (mftb): a monotonic synthetic tick; no real clock is needed.
inline uint64_t ppu_mftb(PpuState& s) {
    s.tb += 1000;
    return s.tb;
}

// Rotate left doubleword then clear left/right (rldcl / rldcr).
inline uint64_t ppu_rldcl(uint64_t rs, uint64_t rb, int mb) {
    return ppu_rotl64(rs, static_cast<unsigned>(rb & 0x3Fu)) & ppu_mask64(mb & 63, 63);
}

inline uint64_t ppu_rldcr(uint64_t rs, uint64_t rb, int me) {
    return ppu_rotl64(rs, static_cast<unsigned>(rb & 0x3Fu)) & ppu_mask64(0, me & 63);
}

inline uint64_t ppu_sld(uint64_t rs, uint64_t rb) {
    unsigned n = static_cast<unsigned>(rb & 0x7Fu);
    return n >= 64 ? 0 : (rs << n);
}

inline uint64_t ppu_srd(uint64_t rs, uint64_t rb) {
    unsigned n = static_cast<unsigned>(rb & 0x7Fu);
    return n >= 64 ? 0 : (rs >> n);
}

inline uint64_t ppu_srad(PpuState& s, uint64_t rs, uint64_t rb) {
    unsigned n = static_cast<unsigned>(rb & 0x7Fu);
    int64_t v = static_cast<int64_t>(rs);
    bool ca;
    if (n == 0) {
        ca = false;
    } else if (n >= 64) {
        ca = v < 0;
    } else {
        ca = (v < 0) && ((rs & ((1ull << n) - 1ull)) != 0);
    }
    ppu_set_ca(s, ca);
    if (n >= 64) return static_cast<uint64_t>(v < 0 ? -1 : 0);
    return static_cast<uint64_t>(v >> n);
}

inline uint64_t ppu_sradi(PpuState& s, uint64_t rs, int sh) {
    unsigned n = static_cast<unsigned>(sh & 63);
    int64_t v = static_cast<int64_t>(rs);
    bool ca = n != 0 && v < 0 && ((rs & ((1ull << n) - 1ull)) != 0);
    ppu_set_ca(s, ca);
    return static_cast<uint64_t>(v >> n);
}

// ---- Count / extend / divide helpers --------------------------------------

inline uint64_t ppu_cntlzw(uint64_t rs) {
    uint32_t v = static_cast<uint32_t>(rs);
    return v == 0 ? 32 : static_cast<uint64_t>(__builtin_clz(v));
}

inline uint64_t ppu_cntlzd(uint64_t rs) {
    return rs == 0 ? 64 : static_cast<uint64_t>(__builtin_clzll(rs));
}

inline uint64_t ppu_divw(uint64_t a, uint64_t b) {
    int32_t x = static_cast<int32_t>(static_cast<uint32_t>(a));
    int32_t y = static_cast<int32_t>(static_cast<uint32_t>(b));
    if (y == 0 || (x == std::numeric_limits<int32_t>::min() && y == -1)) return 0;
    return static_cast<uint64_t>(static_cast<int64_t>(x / y));
}

inline uint64_t ppu_divwu(uint64_t a, uint64_t b) {
    uint32_t x = static_cast<uint32_t>(a);
    uint32_t y = static_cast<uint32_t>(b);
    if (y == 0) return 0;
    return static_cast<uint64_t>(x / y);
}

inline uint64_t ppu_divd(uint64_t a, uint64_t b) {
    int64_t x = static_cast<int64_t>(a);
    int64_t y = static_cast<int64_t>(b);
    if (y == 0 || (x == std::numeric_limits<int64_t>::min() && y == -1)) return 0;
    return static_cast<uint64_t>(x / y);
}

inline uint64_t ppu_divdu(uint64_t a, uint64_t b) {
    return b == 0 ? 0 : a / b;
}

inline uint64_t ppu_bswap16(uint64_t v) {
    return static_cast<uint64_t>((v >> 8) & 0xFFu) | ((v & 0xFFu) << 8);
}

inline uint64_t ppu_bswap32(uint64_t v) {
    uint32_t x = static_cast<uint32_t>(v);
    return static_cast<uint64_t>(((x & 0x000000FFu) << 24) | ((x & 0x0000FF00u) << 8) |
                                 ((x & 0x00FF0000u) >> 8) | ((x & 0xFF000000u) >> 24));
}

inline uint64_t ppu_bswap64(uint64_t v) {
    return (static_cast<uint64_t>(ppu_bswap32(v & 0xFFFFFFFFu)) << 32) |
           ppu_bswap32(v >> 32);
}

// ---- FPU helpers -----------------------------------------------------------
// FPRs hold doubles; single-precision instructions round through float.

inline double ppu_f32(double v) { return static_cast<double>(static_cast<float>(v)); }

inline double ppu_f32_from_bits(uint32_t bits) {
    float f = 0;
    std::memcpy(&f, &bits, 4);
    return static_cast<double>(f);
}

inline uint32_t ppu_f32_to_bits(double v) {
    float f = static_cast<float>(v);
    uint32_t bits = 0;
    std::memcpy(&bits, &f, 4);
    return bits;
}

inline uint64_t ppu_frsp(double v) {
    float f = static_cast<float>(v);
    uint32_t bits = 0;
    std::memcpy(&bits, &f, 4);
    double d = static_cast<double>(f);
    uint64_t out = 0;
    std::memcpy(&out, &d, 8);
    return out;
}

inline double ppu_fpr_from_bits(uint64_t b) {
    double d = 0;
    std::memcpy(&d, &b, 8);
    return d;
}

inline uint64_t ppu_fpr_to_bits(double d) {
    uint64_t b = 0;
    std::memcpy(&b, &d, 8);
    return b;
}

// fctiw / fctiwz: double -> signed 32-bit integer, saturated, sign-extended.
inline uint64_t ppu_fctiw(double v) {
    int32_t out;
    if (v != v) {
        out = static_cast<int32_t>(0x80000000u);
    } else if (v >= 2147483647.0) {
        out = 2147483647;
    } else if (v <= -2147483648.0) {
        out = static_cast<int32_t>(0x80000000u);
    } else {
        out = static_cast<int32_t>(v);  // truncates toward zero (fctiwz)
    }
    return static_cast<uint64_t>(static_cast<int64_t>(out));
}

inline uint64_t ppu_fctiw_round(double v) {
    if (v != v) return static_cast<uint64_t>(0xFFFFFFFF80000000ull);
    double r = v >= 0 ? v + 0.5 : v - 0.5;
    return ppu_fctiw(r);
}

// fctid / fctidz: double -> signed 64-bit integer, saturated.
inline uint64_t ppu_fctid(double v) {
    if (v != v) return 0x8000000000000000ull;
    if (v >= 9223372036854775807.0) return 0x7FFFFFFFFFFFFFFFull;
    if (v <= -9223372036854775808.0) return 0x8000000000000000ull;
    return static_cast<uint64_t>(static_cast<int64_t>(v));
}

inline uint64_t ppu_fctid_round(double v) {
    if (v != v) return 0x8000000000000000ull;
    double r = v >= 0 ? v + 0.5 : v - 0.5;
    return ppu_fctid(r);
}

// FPU compare: sets crfD = {LT, GT, EQ, UN} with a summary bit in CR bit 6.
inline void ppu_fpu_compare(PpuState& s, int crf, double a, double b) {
    bool lt = false, gt = false, eq = false, un = false;
    if (a != a || b != b) {
        un = true;
    } else if (a < b) {
        lt = true;
    } else if (a > b) {
        gt = true;
    } else {
        eq = true;
    }
    int shift = 28 - 4 * (crf & 7);
    uint64_t v = (static_cast<uint64_t>(lt) << 3) | (static_cast<uint64_t>(gt) << 2) |
                 (static_cast<uint64_t>(eq) << 1) | (un ? 1ull : 0ull);
    s.cr = (s.cr & ~(0xFull << shift)) | (v << shift);
    ppu_set_cr_bit(s, 6, lt || gt || un);
}

}  // namespace port
