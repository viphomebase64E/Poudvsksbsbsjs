// AltiVec / VMX (128-bit vector) helpers for lifted Cell PPU code.
// Vector registers hold 16 bytes in big-endian element order (bp[0] = MSB),
// the same byte order as guest memory, so lvx/stvx are plain byte copies.
#pragma once

#include <cmath>
#include <cstdint>
#include <cstring>

namespace port {

using Vr = uint8_t[16];

inline void v_copy(uint8_t* d, const uint8_t* a) { std::memcpy(d, a, 16); }

inline void v_zero(uint8_t* d) { std::memset(d, 0, 16); }

inline uint16_t v_ld16(const uint8_t* p) {
    return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | p[1]);
}
inline uint32_t v_ld32(const uint8_t* p) {
    return (static_cast<uint32_t>(p[0]) << 24) | (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) | p[3];
}
inline uint64_t v_ld64(const uint8_t* p) {
    uint64_t v = 0;
    for (int i = 0; i < 8; i++) v = (v << 8) | p[i];
    return v;
}
inline void v_st16(uint8_t* p, uint16_t v) {
    p[0] = static_cast<uint8_t>(v >> 8);
    p[1] = static_cast<uint8_t>(v);
}
inline void v_st32(uint8_t* p, uint32_t v) {
    p[0] = static_cast<uint8_t>(v >> 24);
    p[1] = static_cast<uint8_t>(v >> 16);
    p[2] = static_cast<uint8_t>(v >> 8);
    p[3] = static_cast<uint8_t>(v);
}
inline void v_st64(uint8_t* p, uint64_t v) {
    for (int i = 0; i < 8; i++) p[i] = static_cast<uint8_t>(v >> (56 - 8 * i));
}

// ---- Logical ---------------------------------------------------------------

inline void v_and(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = a[i] & b[i];
}
inline void v_andc(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = a[i] & ~b[i];
}
inline void v_or(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = a[i] | b[i];
}
inline void v_xor(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = a[i] ^ b[i];
}
inline void v_nor(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = static_cast<uint8_t>(~(a[i] | b[i]));
}
inline void v_sel(uint8_t* d, const uint8_t* a, const uint8_t* b, const uint8_t* c) {
    for (int i = 0; i < 16; i++) d[i] = (c[i] & 0x80u) ? a[i] : b[i];
}

// ---- Permute / merge / splat ----------------------------------------------

inline void v_perm(uint8_t* d, const uint8_t* a, const uint8_t* b, const uint8_t* c) {
    uint8_t out[16];
    for (int i = 0; i < 16; i++) {
        unsigned idx = c[i] & 0x1Fu;
        out[i] = idx < 16 ? a[idx] : b[idx - 16];
    }
    std::memcpy(d, out, 16);
}

inline void v_sldoi(uint8_t* d, const uint8_t* a, const uint8_t* b, int shb) {
    uint8_t out[16];
    for (int i = 0; i < 16; i++) {
        int j = i + shb;
        out[i] = j < 16 ? a[j] : b[j - 16];
    }
    std::memcpy(d, out, 16);
}

inline void v_mrghb(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        d[2 * i] = a[i];
        d[2 * i + 1] = b[i];
    }
}
inline void v_mrglb(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        d[2 * i] = a[8 + i];
        d[2 * i + 1] = b[8 + i];
    }
}
inline void v_mrghh(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        d[4 * i] = a[2 * i];
        d[4 * i + 1] = a[2 * i + 1];
        d[4 * i + 2] = b[2 * i];
        d[4 * i + 3] = b[2 * i + 1];
    }
}
inline void v_mrglh(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        d[4 * i] = a[8 + 2 * i];
        d[4 * i + 1] = a[8 + 2 * i + 1];
        d[4 * i + 2] = b[8 + 2 * i];
        d[4 * i + 3] = b[8 + 2 * i + 1];
    }
}
inline void v_mrghw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 2; i++) {
        d[8 * i] = a[4 * i];
        d[8 * i + 1] = a[4 * i + 1];
        d[8 * i + 2] = a[4 * i + 2];
        d[8 * i + 3] = a[4 * i + 3];
        d[8 * i + 4] = b[4 * i];
        d[8 * i + 5] = b[4 * i + 1];
        d[8 * i + 6] = b[4 * i + 2];
        d[8 * i + 7] = b[4 * i + 3];
    }
}
inline void v_mrglw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 2; i++) {
        d[8 * i] = a[8 + 4 * i];
        d[8 * i + 1] = a[8 + 4 * i + 1];
        d[8 * i + 2] = a[8 + 4 * i + 2];
        d[8 * i + 3] = a[8 + 4 * i + 3];
        d[8 * i + 4] = b[8 + 4 * i];
        d[8 * i + 5] = b[8 + 4 * i + 1];
        d[8 * i + 6] = b[8 + 4 * i + 2];
        d[8 * i + 7] = b[8 + 4 * i + 3];
    }
}

inline void v_spltb(uint8_t* d, const uint8_t* a, int idx) {
    std::memset(d, a[idx & 15], 16);
}
inline void v_splth(uint8_t* d, const uint8_t* a, int idx) {
    const uint8_t* p = a + 2 * (idx & 7);
    for (int i = 0; i < 8; i++) {
        d[2 * i] = p[0];
        d[2 * i + 1] = p[1];
    }
}
inline void v_spltw(uint8_t* d, const uint8_t* a, int idx) {
    const uint8_t* p = a + 4 * (idx & 3);
    for (int i = 0; i < 4; i++) std::memcpy(d + 4 * i, p, 4);
}
inline void v_spltisb(uint8_t* d, int8_t v) { std::memset(d, static_cast<uint8_t>(v), 16); }
inline void v_spltish(uint8_t* d, int16_t v) {
    for (int i = 0; i < 8; i++) v_st16(d + 2 * i, static_cast<uint16_t>(v));
}
inline void v_spltisw(uint8_t* d, int32_t v) {
    for (int i = 0; i < 4; i++) v_st32(d + 4 * i, static_cast<uint32_t>(v));
}

// ---- Integer arithmetic (modulo) -----------------------------------------

inline void v_addubm(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = static_cast<uint8_t>(a[i] + b[i]);
}
inline void v_adduhm(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) v_st16(d + 2 * i, static_cast<uint16_t>(v_ld16(a + 2 * i) + v_ld16(b + 2 * i)));
}
inline void v_adduwm(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_st32(d + 4 * i, v_ld32(a + 4 * i) + v_ld32(b + 4 * i));
}
inline void v_addudm(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 2; i++) v_st64(d + 8 * i, v_ld64(a + 8 * i) + v_ld64(b + 8 * i));
}
inline void v_sububm(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = static_cast<uint8_t>(a[i] - b[i]);
}
inline void v_subuhm(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) v_st16(d + 2 * i, static_cast<uint16_t>(v_ld16(a + 2 * i) - v_ld16(b + 2 * i)));
}
inline void v_subuwm(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_st32(d + 4 * i, v_ld32(a + 4 * i) - v_ld32(b + 4 * i));
}
inline void v_subudm(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 2; i++) v_st64(d + 8 * i, v_ld64(a + 8 * i) - v_ld64(b + 8 * i));
}

inline void v_maxub(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = a[i] > b[i] ? a[i] : b[i];
}
inline void v_minub(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = a[i] < b[i] ? a[i] : b[i];
}
inline void v_maxuh(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        uint16_t x = v_ld16(a + 2 * i), y = v_ld16(b + 2 * i);
        v_st16(d + 2 * i, x > y ? x : y);
    }
}
inline void v_minuh(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        uint16_t x = v_ld16(a + 2 * i), y = v_ld16(b + 2 * i);
        v_st16(d + 2 * i, x < y ? x : y);
    }
}
inline void v_maxsw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        int32_t x = static_cast<int32_t>(v_ld32(a + 4 * i)), y = static_cast<int32_t>(v_ld32(b + 4 * i));
        v_st32(d + 4 * i, static_cast<uint32_t>(x > y ? x : y));
    }
}
inline void v_maxuw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        uint32_t x = v_ld32(a + 4 * i), y = v_ld32(b + 4 * i);
        v_st32(d + 4 * i, x > y ? x : y);
    }
}
inline void v_minuw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        uint32_t x = v_ld32(a + 4 * i), y = v_ld32(b + 4 * i);
        v_st32(d + 4 * i, x < y ? x : y);
    }
}

// ---- Shifts -----------------------------------------------------------------

inline void v_slb(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = static_cast<uint8_t>(a[i] << (b[i] & 7u));
}
inline void v_srb(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = static_cast<uint8_t>(a[i] >> (b[i] & 7u));
}
inline void v_srab(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = static_cast<uint8_t>(static_cast<int8_t>(a[i]) >> (b[i] & 7u));
}
inline void v_slh(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        uint16_t x = v_ld16(a + 2 * i);
        unsigned n = b[2 * i + 1] & 15u;
        v_st16(d + 2 * i, static_cast<uint16_t>(x << n));
    }
}
inline void v_srh(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        uint16_t x = v_ld16(a + 2 * i);
        unsigned n = b[2 * i + 1] & 15u;
        v_st16(d + 2 * i, static_cast<uint16_t>(x >> n));
    }
}
inline void v_srah(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        int16_t x = static_cast<int16_t>(v_ld16(a + 2 * i));
        unsigned n = b[2 * i + 1] & 15u;
        v_st16(d + 2 * i, static_cast<uint16_t>(x >> n));
    }
}
inline void v_slw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        uint32_t x = v_ld32(a + 4 * i);
        unsigned n = b[4 * i + 3] & 31u;
        v_st32(d + 4 * i, x << n);
    }
}
inline void v_srw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        uint32_t x = v_ld32(a + 4 * i);
        unsigned n = b[4 * i + 3] & 31u;
        v_st32(d + 4 * i, x >> n);
    }
}
inline void v_sraw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        int32_t x = static_cast<int32_t>(v_ld32(a + 4 * i));
        unsigned n = b[4 * i + 3] & 31u;
        v_st32(d + 4 * i, static_cast<uint32_t>(x >> n));
    }
}

inline void v_sld(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    uint64_t hi = v_ld64(a), lo = v_ld64(a + 8);
    unsigned n = b[15] & 127u;
    uint64_t nhi, nlo;
    if (n >= 128) {
        nhi = nlo = 0;
    } else if (n >= 64) {
        nhi = lo << (n - 64);
        nlo = 0;
    } else {
        nhi = (hi << n) | (n ? (lo >> (64 - n)) : 0);
        nlo = lo << n;
    }
    v_st64(d, nhi);
    v_st64(d + 8, nlo);
}
inline void v_srd(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    uint64_t hi = v_ld64(a), lo = v_ld64(a + 8);
    unsigned n = b[15] & 127u;
    uint64_t nhi, nlo;
    if (n >= 128) {
        nhi = nlo = 0;
    } else if (n >= 64) {
        nhi = 0;
        nlo = hi >> (n - 64);
    } else {
        nhi = hi >> n;
        nlo = (lo >> n) | (n ? (hi << (64 - n)) : 0);
    }
    v_st64(d, nhi);
    v_st64(d + 8, nlo);
}

// Whole-register byte shift: vsl uses low 3 bits of the byte count, vsr uses 4 bits.
inline void v_sl(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    uint8_t out[16] = {};
    unsigned n = b[15] & 7u;
    for (int i = 0; i + static_cast<int>(n) < 16; i++) out[i] = a[i + n];
    std::memcpy(d, out, 16);
}
inline void v_sr(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    uint8_t out[16] = {};
    unsigned n = b[15] & 15u;
    for (int i = static_cast<int>(n); i < 16; i++) out[i] = a[i - n];
    std::memcpy(d, out, 16);
}

// ---- Pack / unpack ---------------------------------------------------------

inline void v_pkuhum(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        d[i] = a[2 * i + 1];
        d[8 + i] = b[2 * i + 1];
    }
}
inline void v_pkuwum(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        v_st16(d + 2 * i, v_ld16(a + 4 * i + 2));
        v_st16(d + 8 + 2 * i, v_ld16(b + 4 * i + 2));
    }
}
inline void v_pkshus(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        int16_t x = static_cast<int16_t>(v_ld16(a + 2 * i));
        int16_t y = static_cast<int16_t>(v_ld16(b + 2 * i));
        d[i] = static_cast<uint8_t>(x < 0 ? 0 : (x > 255 ? 255 : x));
        d[8 + i] = static_cast<uint8_t>(y < 0 ? 0 : (y > 255 ? 255 : y));
    }
}
inline void v_pkshss(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        int16_t x = static_cast<int16_t>(v_ld16(a + 2 * i));
        int16_t y = static_cast<int16_t>(v_ld16(b + 2 * i));
        d[i] = static_cast<uint8_t>(x < -128 ? -128 : (x > 127 ? 127 : x));
        d[8 + i] = static_cast<uint8_t>(y < -128 ? -128 : (y > 127 ? 127 : y));
    }
}
inline void v_upkhsb(uint8_t* d, const uint8_t* a) {
    for (int i = 0; i < 8; i++) {
        v_st16(d + 2 * i, static_cast<uint16_t>(static_cast<int16_t>(static_cast<int8_t>(a[i]))));
    }
}
inline void v_upklsb(uint8_t* d, const uint8_t* a) {
    for (int i = 0; i < 8; i++) {
        v_st16(d + 2 * i, static_cast<uint16_t>(static_cast<int16_t>(static_cast<int8_t>(a[8 + i]))));
    }
}
inline void v_upkhsh(uint8_t* d, const uint8_t* a) {
    for (int i = 0; i < 4; i++) {
        v_st32(d + 4 * i, static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>(v_ld16(a + 2 * i)))));
    }
}
inline void v_upklsh(uint8_t* d, const uint8_t* a) {
    for (int i = 0; i < 4; i++) {
        v_st32(d + 4 * i, static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>(v_ld16(a + 8 + 2 * i)))));
    }
}

// ---- Compare (element mask: all ones when true) ---------------------------

inline void v_cmpequb(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = a[i] == b[i] ? 0xFF : 0;
}
inline void v_cmpequh(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) v_st16(d + 2 * i, v_ld16(a + 2 * i) == v_ld16(b + 2 * i) ? 0xFFFF : 0);
}
inline void v_cmpequw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_st32(d + 4 * i, v_ld32(a + 4 * i) == v_ld32(b + 4 * i) ? 0xFFFFFFFFu : 0);
}
inline void v_cmpgtub(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) d[i] = a[i] > b[i] ? 0xFF : 0;
}
inline void v_cmpgtuh(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) v_st16(d + 2 * i, v_ld16(a + 2 * i) > v_ld16(b + 2 * i) ? 0xFFFF : 0);
}
inline void v_cmpgtuw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_st32(d + 4 * i, v_ld32(a + 4 * i) > v_ld32(b + 4 * i) ? 0xFFFFFFFFu : 0);
}
inline void v_cmpgtsw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        int32_t x = static_cast<int32_t>(v_ld32(a + 4 * i)), y = static_cast<int32_t>(v_ld32(b + 4 * i));
        v_st32(d + 4 * i, x > y ? 0xFFFFFFFFu : 0);
    }
}

// ---- Single precision floating point (4 lanes) ----------------------------

inline float v_f32(const uint8_t* p) {
    uint32_t u = v_ld32(p);
    float f;
    std::memcpy(&f, &u, 4);
    return f;
}
inline void v_stf32(uint8_t* p, float f) {
    uint32_t u;
    std::memcpy(&u, &f, 4);
    v_st32(p, u);
}

// vD = vA * vC + vB (VA-form; all operands are vector registers).
inline void v_maddfp(uint8_t* d, const uint8_t* a, const uint8_t* c, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_stf32(d + 4 * i, v_f32(a + 4 * i) * v_f32(c + 4 * i) + v_f32(b + 4 * i));
}
// vD = -(vA * vC - vB) = vB - vA * vC (VA-form).
inline void v_nmsubfp(uint8_t* d, const uint8_t* a, const uint8_t* c, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_stf32(d + 4 * i, v_f32(b + 4 * i) - v_f32(a + 4 * i) * v_f32(c + 4 * i));
}
inline void v_maxfp(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        float x = v_f32(a + 4 * i), y = v_f32(b + 4 * i);
        v_stf32(d + 4 * i, x > y ? x : y);
    }
}
inline void v_minfp(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        float x = v_f32(a + 4 * i), y = v_f32(b + 4 * i);
        v_stf32(d + 4 * i, x < y ? x : y);
    }
}
inline void v_cmpeqfp(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_st32(d + 4 * i, v_f32(a + 4 * i) == v_f32(b + 4 * i) ? 0xFFFFFFFFu : 0);
}
inline void v_cmpgefp(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_st32(d + 4 * i, v_f32(a + 4 * i) >= v_f32(b + 4 * i) ? 0xFFFFFFFFu : 0);
}
inline void v_cmpgtfp(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) v_st32(d + 4 * i, v_f32(a + 4 * i) > v_f32(b + 4 * i) ? 0xFFFFFFFFu : 0);
}
inline void v_refp(uint8_t* d, const uint8_t* a) {
    for (int i = 0; i < 4; i++) v_stf32(d + 4 * i, 1.0f / v_f32(a + 4 * i));
}
inline void v_rsqrtefp(uint8_t* d, const uint8_t* a) {
    for (int i = 0; i < 4; i++) v_stf32(d + 4 * i, 1.0f / std::sqrt(v_f32(a + 4 * i)));
}
// vcfsx / vcfux: integer lane -> float, scaled by 2^-uimm.
inline void v_cfsx(uint8_t* d, const uint8_t* a, int uimm) {
    const float scale = static_cast<float>(1.0 / static_cast<double>(1u << (uimm & 31)));
    for (int i = 0; i < 4; i++) v_stf32(d + 4 * i, static_cast<float>(static_cast<int32_t>(v_ld32(a + 4 * i))) * scale);
}
inline void v_cfux(uint8_t* d, const uint8_t* a, int uimm) {
    const float scale = static_cast<float>(1.0 / static_cast<double>(1u << (uimm & 31)));
    for (int i = 0; i < 4; i++) v_stf32(d + 4 * i, static_cast<float>(v_ld32(a + 4 * i)) * scale);
}
// vctsxs / vctuxs: float lane * 2^uimm -> saturated integer.
inline void v_ctsxs(uint8_t* d, const uint8_t* a, int uimm) {
    const double scale = static_cast<double>(1u << (uimm & 31));
    for (int i = 0; i < 4; i++) {
        double v = static_cast<double>(v_f32(a + 4 * i)) * scale;
        int32_t out;
        if (v != v) out = 0x7FFFFFFF;
        else if (v >= 2147483647.0) out = 0x7FFFFFFF;
        else if (v <= -2147483648.0) out = static_cast<int32_t>(0x80000000u);
        else out = static_cast<int32_t>(v);
        v_st32(d + 4 * i, static_cast<uint32_t>(out));
    }
}
inline void v_ctuxs(uint8_t* d, const uint8_t* a, int uimm) {
    const double scale = static_cast<double>(1u << (uimm & 31));
    for (int i = 0; i < 4; i++) {
        double v = static_cast<double>(v_f32(a + 4 * i)) * scale;
        uint32_t out;
        if (v != v || v <= 0.0) out = 0;
        else if (v >= 4294967295.0) out = 0xFFFFFFFFu;
        else out = static_cast<uint32_t>(v);
        v_st32(d + 4 * i, out);
    }
}
inline void v_pkuhus(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 8; i++) {
        uint16_t x = v_ld16(a + 2 * i), y = v_ld16(b + 2 * i);
        d[i] = static_cast<uint8_t>(x > 255 ? 255 : x);
        d[8 + i] = static_cast<uint8_t>(y > 255 ? 255 : y);
    }
}
inline void v_pkuwus(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        uint32_t x = v_ld32(a + 4 * i), y = v_ld32(b + 4 * i);
        v_st16(d + 2 * i, static_cast<uint16_t>(x > 65535 ? 65535 : x));
        v_st16(d + 8 + 2 * i, static_cast<uint16_t>(y > 65535 ? 65535 : y));
    }
}
inline void v_rlb(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 16; i++) {
        unsigned n = b[i] & 7u;
        d[i] = static_cast<uint8_t>(n ? ((a[i] << n) | (a[i] >> (8 - n))) : a[i]);
    }
}
inline void v_rlw(uint8_t* d, const uint8_t* a, const uint8_t* b) {
    for (int i = 0; i < 4; i++) {
        uint32_t x = v_ld32(a + 4 * i);
        unsigned n = b[4 * i + 3] & 31u;
        v_st32(d + 4 * i, n ? ((x << n) | (x >> (32 - n))) : x);
    }
}
// Multiply-high add with signed 16-bit saturation (mhadd = no round, mhradd = round).
inline void v_mhaddshs(uint8_t* d, const uint8_t* a, const uint8_t* b, const uint8_t* c, bool round) {
    for (int i = 0; i < 8; i++) {
        int64_t prod = static_cast<int64_t>(static_cast<int16_t>(v_ld16(a + 2 * i))) *
                       static_cast<int16_t>(v_ld16(b + 2 * i)) +
                       (static_cast<int64_t>(static_cast<int16_t>(v_ld16(c + 2 * i))) << 16) + (round ? 0x8000 : 0);
        int64_t r = prod >> 16;
        v_st16(d + 2 * i, static_cast<uint16_t>(static_cast<int16_t>(r < -32768 ? -32768 : (r > 32767 ? 32767 : r))));
    }
}
inline void v_mladduhm(uint8_t* d, const uint8_t* a, const uint8_t* b, const uint8_t* c) {
    for (int i = 0; i < 8; i++) {
        uint32_t r = static_cast<uint32_t>(v_ld16(a + 2 * i)) * v_ld16(b + 2 * i) + v_ld16(c + 2 * i);
        v_st16(d + 2 * i, static_cast<uint16_t>(r));
    }
}
inline void v_msumuhm(uint8_t* d, const uint8_t* a, const uint8_t* b, const uint8_t* c) {
    for (int i = 0; i < 4; i++) {
        uint32_t s = static_cast<uint32_t>(v_ld16(a + 4 * i)) * v_ld16(b + 4 * i) +
                     static_cast<uint32_t>(v_ld16(a + 4 * i + 2)) * v_ld16(b + 4 * i + 2) + v_ld32(c + 4 * i);
        v_st32(d + 4 * i, s);
    }
}
inline void v_msumshm(uint8_t* d, const uint8_t* a, const uint8_t* b, const uint8_t* c) {
    for (int i = 0; i < 4; i++) {
        int32_t s = static_cast<int32_t>(static_cast<int16_t>(v_ld16(a + 4 * i))) *
                        static_cast<int16_t>(v_ld16(b + 4 * i)) +
                    static_cast<int32_t>(static_cast<int16_t>(v_ld16(a + 4 * i + 2))) *
                        static_cast<int16_t>(v_ld16(b + 4 * i + 2)) +
                    static_cast<int32_t>(v_ld32(c + 4 * i));
        v_st32(d + 4 * i, static_cast<uint32_t>(s));
    }
}

}  // namespace port
