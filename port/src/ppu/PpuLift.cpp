#include "ppu/PpuLift.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <set>

#include "runtime/PpuState.h"

namespace port {
namespace {

inline uint32_t bits(uint32_t w, int pos, int len) {
    return (w >> (32 - pos - len)) & ((1u << len) - 1u);
}

inline int64_t sext(uint64_t v, int len) {
    uint64_t sign = 1ull << (len - 1);
    return static_cast<int64_t>((v ^ sign) - sign);
}

inline int64_t simm16(uint32_t w) {
    return sext(bits(w, 16, 16), 16);
}

std::string hex64(uint64_t v) {
    char b[32];
    std::snprintf(b, sizeof b, "0x%llX", static_cast<unsigned long long>(v));
    return b;
}

std::string u64s(uint64_t v) {
    return hex64(v) + "ull";
}

std::string g(int n) {
    return "s.gpr[" + std::to_string(n) + "]";
}

std::string fnName(uint64_t addr) {
    char b[32];
    std::snprintf(b, sizeof b, "f_%08llX", static_cast<unsigned long long>(addr & 0xFFFFFFFFull));
    return b;
}

std::string lbl(uint64_t addr) {
    char b[32];
    std::snprintf(b, sizeof b, "L_%08llX", static_cast<unsigned long long>(addr & 0xFFFFFFFFull));
    return b;
}

struct EmitCtx {
    uint64_t fnStart = 0;
    uint64_t fnEnd = 0;
    const std::set<uint64_t>* funcs = nullptr;
    const std::set<uint64_t>* switchTargets = nullptr;
};

// Embedded switch jump tables sit in the text segment right after the code that
// uses them. They are runs of small offsets (words whose top opcode bits are 0)
// followed by more code of the same function. Returns the end of the table at
// `a`, or 0 when `a` is not the start of such a table.
bool tableEntryWord(uint32_t x) {
    if ((x >> 26) == 0 && x < 0x100000u) return true;  // small positive offset
    const int32_t sv = static_cast<int32_t>(x);
    return sv < 0 && sv > -0x100000;                  // small negative offset
}

uint64_t embeddedTableEnd(const Ps3Elf& elf, uint64_t a, uint64_t end) {
    uint32_t w = 0;
    if (!elf.readWord(a, w) || !tableEntryWord(w)) return 0;
    uint64_t b = a;
    uint32_t count = 0;
    while (b + 4 <= end) {
        uint32_t x = 0;
        if (!elf.readWord(b, x) || !tableEntryWord(x)) break;
        b += 4;
        if (++count > 4096) return 0;
    }
    if (count == 0 || b + 4 > end) return 0;
    uint32_t next = 0;
    if (!elf.readWord(b, next) || (next >> 26) == 0) return 0;
    return b;
}

enum class TargetKind { Inside, Function, Unknown };

TargetKind classifyTarget(uint64_t t, const EmitCtx& c) {
    if (t >= c.fnStart && t < c.fnEnd && (t & 3) == 0) return TargetKind::Inside;
    if (c.funcs && c.funcs->count(t)) return TargetKind::Function;
    return TargetKind::Unknown;
}

// Emits one C++ statement for a PPU instruction. Returns false if unsupported.
bool emitInsn(uint64_t pc, uint32_t w, const EmitCtx& c, std::string& o) {
    const uint32_t op = w >> 26;
    const int rt = static_cast<int>(bits(w, 6, 5));
    const int ra = static_cast<int>(bits(w, 11, 5));
    const int rb = static_cast<int>(bits(w, 16, 5));
    const int rc = static_cast<int>(w & 1u);

    auto R = [](int n) { return g(n); };
    auto F = [](int n) { return "s.fpr[" + std::to_string(n) + "]"; };
    auto V = [](int n) { return "s.vr[" + std::to_string(n) + "]"; };
    auto rc0 = [&](int reg) { return rc ? (" ppu_cr0(s, " + R(reg) + ");") : std::string(); };
    auto eaD = [&](int rra, int64_t disp) {
        return std::string("(") + (rra ? R(rra) : std::string("(uint64_t)0")) + " + " +
               u64s(static_cast<uint64_t>(disp)) + ")";
    };
    auto eaX = [&](int rra, int rrb) {
        return std::string("(") + (rra ? R(rra) : std::string("(uint64_t)0")) + " + " + R(rrb) + ")";
    };
    // dest = rt field (rD), sources = ra, rb
    auto setD = [&](const std::string& expr) -> bool {
        o = R(rt) + " = " + expr + ";" + rc0(rt);
        return true;
    };
    // dest = ra field (rA), first source = rt field (rS), second = rb
    auto setA = [&](const std::string& expr) -> bool {
        o = R(ra) + " = " + expr + ";" + rc0(ra);
        return true;
    };
    auto emitDirect = [&](uint64_t target, bool lk) -> std::string {
        // A branch-and-link to the function's own entry is a recursive call,
        // not an intra-function jump: it must push a new stack frame.
        TargetKind k = (lk && target == c.fnStart) ? TargetKind::Function : classifyTarget(target, c);
        std::string lrSet = lk ? ("s.lr = " + u64s(pc + 4) + "; ") : "";
        std::string lrRestore = lk ? " s.lr = lr_saved;" : "";
        if (k == TargetKind::Inside) {
            if (lk) return "{" + lrSet + "goto " + lbl(target) + ";}";
            return "goto " + lbl(target) + ";";
        }
        if (k == TargetKind::Function) {
            if (lk) return "{" + lrSet + fnName(target) + "(s);" + lrRestore + "}";
            return "{" + fnName(target) + "(s); return;}";
        }
        if (lk) return "{" + lrSet + "s.dispatch(" + u64s(target) + ");" + lrRestore + "}";
        return "{s.dispatch(" + u64s(target) + "); return;}";
    };

    switch (op) {
        // ---- immediate arithmetic / logical ---------------------------------
        case 7:  // mulli
            o = R(rt) + " = " + R(ra) + " * " + u64s(static_cast<uint64_t>(simm16(w))) + ";";
            return true;
        case 8:  // subfic
            o = "{ __uint128_t r = (__uint128_t)(~" + R(ra) + ") + " +
                u64s(static_cast<uint64_t>(simm16(w))) + " + 1; " + R(rt) +
                " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }";
            return true;
        case 10:  // cmpli
        case 11: {  // cmpi
            int crf = static_cast<int>(bits(w, 6, 3));
            bool l = bits(w, 10, 1) != 0;
            std::string a, b;
            if (op == 11) {
                if (l) {
                    a = "(int64_t)" + R(ra);
                    b = "(int64_t)" + u64s(static_cast<uint64_t>(simm16(w)));
                } else {
                    a = "(int64_t)(int32_t)(uint32_t)" + R(ra);
                    b = "(int64_t)" + u64s(static_cast<uint64_t>(simm16(w)));
                }
            } else {
                if (l) {
                    a = R(ra);
                    b = u64s(static_cast<uint64_t>(bits(w, 16, 16)));
                } else {
                    a = "(uint64_t)(uint32_t)" + R(ra);
                    b = u64s(static_cast<uint64_t>(bits(w, 16, 16)));
                }
            }
            o = "ppu_set_cr_field(s, " + std::to_string(crf) + ", " + a + " < " + b + ", " + a + " > " + b +
                ", " + a + " == " + b + ");";
            return true;
        }
        case 12:  // addic
        case 13: {  // addic.
            o = "{ __uint128_t r = (__uint128_t)" + R(ra) + " + " +
                u64s(static_cast<uint64_t>(simm16(w))) + "; " + R(rt) +
                " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }";
            if (op == 13) o += " ppu_cr0(s, " + R(rt) + ");";
            return true;
        }
        case 14:  // addi
            o = R(rt) + " = " + (ra ? R(ra) : std::string("(uint64_t)0")) + " + " +
                u64s(static_cast<uint64_t>(simm16(w))) + ";";
            return true;
        case 15:  // addis
            o = R(rt) + " = " + (ra ? R(ra) : std::string("(uint64_t)0")) + " + " +
                u64s(static_cast<uint64_t>(simm16(w) * 65536LL)) + ";";
            return true;

        // ---- branches -------------------------------------------------------
        case 16: {  // bc
            int bo = static_cast<int>(bits(w, 6, 5));
            int bi = static_cast<int>(bits(w, 11, 5));
            int aa = static_cast<int>(bits(w, 30, 1));
            bool lk = (w & 1u) != 0;
            int64_t disp = sext(bits(w, 16, 14) << 2, 16);
            uint64_t target = aa ? static_cast<uint64_t>(disp) : pc + static_cast<uint64_t>(disp);
            std::string cond = "if (ppu_bc(s, " + std::to_string(bo) + ", " + std::to_string(bi) + ")) ";
            TargetKind k = (lk && target == c.fnStart) ? TargetKind::Function : classifyTarget(target, c);
            std::string lrSet = lk ? ("s.lr = " + u64s(pc + 4) + "; ") : "";
            std::string lrRestore = lk ? " s.lr = lr_saved;" : "";
            if (k == TargetKind::Inside) {
                o = cond + (lk ? ("{" + lrSet + "goto " + lbl(target) + ";}") : ("goto " + lbl(target) + ";"));
            } else if (k == TargetKind::Function) {
                if (lk) o = cond + "{" + lrSet + fnName(target) + "(s);" + lrRestore + "}";
                else o = cond + "{" + fnName(target) + "(s); return;}";
            } else {
                if (lk) o = cond + "{" + lrSet + "s.dispatch(" + u64s(target) + ");" + lrRestore + "}";
                else o = cond + "{s.dispatch(" + u64s(target) + "); return;}";
            }
            return true;
        }
        case 17:  // sc
            if (w == 0x44000002u) {
                o = "s.syscall(" + u64s(pc) + ");";
                return true;
            }
            return false;
        case 18: {  // b / bl
            int aa = static_cast<int>(bits(w, 30, 1));
            bool lk = (w & 1u) != 0;
            int64_t disp = sext(bits(w, 6, 24) << 2, 26);
            uint64_t target = aa ? static_cast<uint64_t>(disp) : pc + static_cast<uint64_t>(disp);
            o = emitDirect(target, lk);
            return true;
        }
        case 19: {  // XL-form: bclr/bcctr, CR logical, mcrf, isync
            uint32_t xo = bits(w, 21, 10);
            int bo = static_cast<int>(bits(w, 6, 5));
            int bi = static_cast<int>(bits(w, 11, 5));
            bool lk = (w & 1u) != 0;
            if (xo == 16 || xo == 528) {  // bclr / bcctr
                bool viaLr = xo == 16;
                if (viaLr && !lk && bo == 20 && bi == 0) {
                    o = "s.lr = lr_saved; return;";
                    return true;
                }
                std::string cond = "if (ppu_bc(s, " + std::to_string(bo) + ", " + std::to_string(bi) + ")) { ";
                if (viaLr) {
                    if (!lk) {
                        o = cond + "s.lr = lr_saved; return; }";
                    } else {
                        o = cond + "uint64_t t = s.lr; s.lr = " + u64s(pc + 4) +
                            "; s.dispatch(t); s.lr = lr_saved; }";
                    }
                } else {
                    if (!lk) {
                        if (c.switchTargets != nullptr && !c.switchTargets->empty()) {
                            o = cond + "uint64_t t = s.ctr; switch (t) {";
                            for (uint64_t v : *c.switchTargets) {
                                o += " case " + u64s(v) + ": goto " + lbl(v) + ";";
                            }
                            o += " default: s.dispatch(t); return; } }";
                        } else {
                            o = cond + "s.dispatch(s.ctr); return; }";
                        }
                    } else {
                        o = cond + "s.lr = " + u64s(pc + 4) + "; s.dispatch(s.ctr); s.lr = lr_saved; }";
                    }
                }
                return true;
            }
            if (xo == 0) {  // mcrf crfD, crfS
                int crfD = static_cast<int>(bits(w, 6, 3));
                int crfS = static_cast<int>(bits(w, 11, 3));
                o = "ppu_set_cr_field_raw(s, " + std::to_string(crfD) + ", ppu_cr_field(s, " +
                    std::to_string(crfS) + "));";
                return true;
            }
            if (xo == 150) {  // isync
                o = "(void)0;";
                return true;
            }
            // CR logical: BT, BA, BB
            const char* expr = nullptr;
            switch (xo) {
                case 33: expr = "!(%s || %s)"; break;      // crnor
                case 129: expr = "(%s && !%s)"; break;     // crandc
                case 193: expr = "(%s != %s)"; break;      // crxor
                case 225: expr = "!(%s && %s)"; break;     // crnand
                case 257: expr = "(%s && %s)"; break;      // crand
                case 289: expr = "(%s == %s)"; break;      // creqv
                case 417: expr = "(%s || !%s)"; break;     // crorc
                case 449: expr = "(%s || %s)"; break;      // cror
                default: return false;
            }
            int bt = static_cast<int>(bits(w, 6, 5));
            int ba = static_cast<int>(bits(w, 11, 5));
            int bb = static_cast<int>(bits(w, 16, 5));
            char buf[160];
            std::snprintf(buf, sizeof buf, expr,
                          ("ppu_cr_bit(s, " + std::to_string(ba) + ")").c_str(),
                          ("ppu_cr_bit(s, " + std::to_string(bb) + ")").c_str());
            o = "ppu_set_cr_bit(s, " + std::to_string(bt) + ", " + std::string(buf) + ");";
            return true;
        }

        // ---- 32-bit rotate --------------------------------------------------
        case 20: {  // rlwimi
            int rs = static_cast<int>(bits(w, 6, 5));
            int raD = static_cast<int>(bits(w, 11, 5));
            o = R(raD) + " = ppu_rlwimi(" + R(raD) + ", " + R(rs) + ", " + std::to_string(bits(w, 16, 5)) +
                ", " + std::to_string(bits(w, 21, 5)) + ", " + std::to_string(bits(w, 26, 5)) + ");" + rc0(raD);
            return true;
        }
        case 21: {  // rlwinm
            int rs = static_cast<int>(bits(w, 6, 5));
            int raD = static_cast<int>(bits(w, 11, 5));
            o = R(raD) + " = ppu_rlwinm(" + R(rs) + ", " + std::to_string(bits(w, 16, 5)) +
                ", " + std::to_string(bits(w, 21, 5)) + ", " + std::to_string(bits(w, 26, 5)) + ");" + rc0(raD);
            return true;
        }
        case 23: {  // rlwnm
            int rs = static_cast<int>(bits(w, 6, 5));
            int raD = static_cast<int>(bits(w, 11, 5));
            o = R(raD) + " = ppu_rlwnm(" + R(rs) + ", " + R(rb) + ", " + std::to_string(bits(w, 21, 5)) +
                ", " + std::to_string(bits(w, 26, 5)) + ");" + rc0(raD);
            return true;
        }
        case 24:  // ori
        case 25:  // oris
        case 26:  // xori
        case 27:  // xoris
        case 28:  // andi.
        case 29: {  // andis.
            int rs = static_cast<int>(bits(w, 6, 5));
            int raD = static_cast<int>(bits(w, 11, 5));
            uint32_t imm = bits(w, 16, 16);
            uint64_t v = (op == 25 || op == 27 || op == 29) ? (static_cast<uint64_t>(imm) << 16)
                                                             : static_cast<uint64_t>(imm);
            switch (op) {
                case 24: case 25: o = R(raD) + " = " + R(rs) + " | " + u64s(v) + ";"; break;
                case 26: case 27: o = R(raD) + " = " + R(rs) + " ^ " + u64s(v) + ";"; break;
                default:
                    o = R(raD) + " = " + R(rs) + " & " + u64s(v) + "; ppu_cr0(s, " + R(raD) + ");";
                    break;
            }
            return true;
        }
        case 30: {  // MD-form: rldicl / rldicr / rldic / rldimi
            int rs = static_cast<int>(bits(w, 6, 5));
            int raD = static_cast<int>(bits(w, 11, 5));
            int sh = (static_cast<int>(bits(w, 30, 1)) << 5) | static_cast<int>(bits(w, 16, 5));
            int m = (static_cast<int>(bits(w, 26, 1)) << 5) | static_cast<int>(bits(w, 21, 5));
            int xo3 = static_cast<int>(bits(w, 27, 3));
            switch (xo3) {
                case 0:
                    o = R(raD) + " = ppu_rldicl(" + R(rs) + ", " + std::to_string(sh) + ", " +
                        std::to_string(m) + ");";
                    break;
                case 1:
                    o = R(raD) + " = ppu_rldicr(" + R(rs) + ", " + std::to_string(sh) + ", " +
                        std::to_string(m) + ");";
                    break;
                case 2:
                    o = R(raD) + " = ppu_rldic(" + R(rs) + ", " + std::to_string(sh) + ", " +
                        std::to_string(m) + ");";
                    break;
                case 3:
                    o = R(raD) + " = ppu_rldimi(" + R(raD) + ", " + R(rs) + ", " + std::to_string(sh) +
                        ", " + std::to_string(m) + ");";
                    break;
                default: {
                    // rldcl / rldcr: XO bits 27..30 = 8 / 9, MB/ME in bits 21..25.
                    int xo4 = static_cast<int>(bits(w, 27, 4));
                    int mb = static_cast<int>(bits(w, 21, 5));
                    if (xo4 == 8) {
                        o = R(raD) + " = ppu_rldcl(" + R(rs) + ", " + R(rb) + ", " + std::to_string(mb) + ");";
                        break;
                    }
                    if (xo4 == 9) {
                        o = R(raD) + " = ppu_rldcr(" + R(rs) + ", " + R(rb) + ", " + std::to_string(mb) + ");";
                        break;
                    }
                    return false;
                }
            }
            o += rc0(raD);
            return true;
        }

        // ---- primary 31 (X / XO / XS / XFX forms) ---------------------------
        case 31: {
            const uint32_t xo10 = bits(w, 21, 10);
            // sradi: XS-form, XO(9)=413 in bits 21..29, sh MSB in bit 30.
            if ((xo10 >> 1) == 413u) {
                int sh = static_cast<int>((xo10 & 1u) << 5) | static_cast<int>(bits(w, 16, 5));
                o = R(ra) + " = ppu_sradi(s, " + R(rt) + ", " + std::to_string(sh) + ");" + rc0(ra);
                return true;
            }
            auto isXo = [&](int base) {
                return xo10 == static_cast<uint32_t>(base) || xo10 == static_cast<uint32_t>(base | 512);
            };
            auto ca = "(ppu_get_ca(s) ? 1ull : 0ull)";

            // Compare
            if (xo10 == 0 || xo10 == 32) {
                int crf = static_cast<int>(bits(w, 6, 3));
                bool l = bits(w, 10, 1) != 0;
                std::string a, b;
                if (xo10 == 0) {
                    if (l) {
                        a = "(int64_t)" + R(ra);
                        b = "(int64_t)" + R(rb);
                    } else {
                        a = "(int64_t)(int32_t)(uint32_t)" + R(ra);
                        b = "(int64_t)(int32_t)(uint32_t)" + R(rb);
                    }
                } else {
                    if (l) {
                        a = R(ra);
                        b = R(rb);
                    } else {
                        a = "(uint64_t)(uint32_t)" + R(ra);
                        b = "(uint64_t)(uint32_t)" + R(rb);
                    }
                }
                o = "ppu_set_cr_field(s, " + std::to_string(crf) + ", " + a + " < " + b + ", " + a + " > " +
                    b + ", " + a + " == " + b + ");";
                return true;
            }

            // Arithmetic (dest = rt field)
            if (isXo(266)) return setD(R(ra) + " + " + R(rb));
            if (isXo(40)) return setD(R(rb) + " - " + R(ra));
            if (isXo(104)) return setD("(uint64_t)0 - " + R(ra));
            if (isXo(235)) return setD("(uint64_t)(int64_t)(int32_t)((uint32_t)" + R(ra) + " * (uint32_t)" + R(rb) + ")");
            if (isXo(233)) return setD(R(ra) + " * " + R(rb));
            if (isXo(75)) return setD("(uint64_t)(int64_t)(int32_t)(((int64_t)(int32_t)(uint32_t)" + R(ra) +
                                       " * (int64_t)(int32_t)(uint32_t)" + R(rb) + ") >> 32)");
            if (isXo(11)) return setD("((uint64_t)(uint32_t)" + R(ra) + " * (uint64_t)(uint32_t)" + R(rb) + ") >> 32");
            if (isXo(73)) return setD("(uint64_t)(((__int128)(int64_t)" + R(ra) + " * (__int128)(int64_t)" + R(rb) + ") >> 64)");
            if (isXo(9)) return setD("(uint64_t)(((unsigned __int128)" + R(ra) + " * " + R(rb) + ") >> 64)");
            if (isXo(491)) return setD("ppu_divw(" + R(ra) + ", " + R(rb) + ")");
            if (isXo(459)) return setD("ppu_divwu(" + R(ra) + ", " + R(rb) + ")");
            if (isXo(489)) return setD("ppu_divd(" + R(ra) + ", " + R(rb) + ")");
            if (isXo(457)) return setD("ppu_divdu(" + R(ra) + ", " + R(rb) + ")");
            if (isXo(10)) {
                o = "{ __uint128_t r = (__uint128_t)" + R(ra) + " + " + R(rb) + "; " + R(rt) +
                    " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }" + rc0(rt);
                return true;
            }
            if (isXo(138)) {
                o = "{ __uint128_t r = (__uint128_t)" + R(ra) + " + " + R(rb) + " + " + ca + "; " + R(rt) +
                    " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }" + rc0(rt);
                return true;
            }
            if (isXo(202)) {
                o = "{ __uint128_t r = (__uint128_t)" + R(ra) + " + " + ca + "; " + R(rt) +
                    " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }" + rc0(rt);
                return true;
            }
            if (isXo(234)) {
                o = "{ __uint128_t r = (__uint128_t)" + R(ra) + " + " + ca + " + (uint64_t)-1; " + R(rt) +
                    " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }" + rc0(rt);
                return true;
            }
            if (isXo(8)) {
                o = "{ __uint128_t r = (__uint128_t)(~" + R(ra) + ") + " + R(rb) + " + 1; " + R(rt) +
                    " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }" + rc0(rt);
                return true;
            }
            if (isXo(136)) {
                o = "{ __uint128_t r = (__uint128_t)(~" + R(ra) + ") + " + R(rb) + " + " + ca + "; " + R(rt) +
                    " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }" + rc0(rt);
                return true;
            }
            if (isXo(200)) {
                o = "{ __uint128_t r = (__uint128_t)(~" + R(ra) + ") + " + ca + "; " + R(rt) +
                    " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }" + rc0(rt);
                return true;
            }
            if (isXo(232)) {
                o = "{ __uint128_t r = (__uint128_t)(~" + R(ra) + ") + " + ca + " + (uint64_t)-1; " + R(rt) +
                    " = (uint64_t)r; ppu_set_ca(s, (uint64_t)(r >> 64) != 0); }" + rc0(rt);
                return true;
            }

            // Logical, shift, extend and SPR moves (dest = ra field for rA forms)
            {
                switch (xo10) {
                    case 28: return setA(R(rt) + " & " + R(rb));              // and
                    case 60: return setA(R(rt) + " & ~" + R(rb));             // andc
                    case 124: return setA("~(" + R(rt) + " | " + R(rb) + ")");  // nor
                    case 284: return setA("~(" + R(rt) + " ^ " + R(rb) + ")");  // eqv
                    case 316: return setA(R(rt) + " ^ " + R(rb));             // xor
                    case 412: return setA(R(rt) + " | ~" + R(rb));            // orc
                    case 444: return setA(R(rt) + " | " + R(rb));             // or
                    case 476: return setA("~(" + R(rt) + " & " + R(rb) + ")");  // nand
                    case 24: return setA("ppu_slw(" + R(rt) + ", " + R(rb) + ")");
                    case 536: return setA("ppu_srw(" + R(rt) + ", " + R(rb) + ")");
                    case 27: return setA("ppu_sld(" + R(rt) + ", " + R(rb) + ")");
                    case 539: return setA("ppu_srd(" + R(rt) + ", " + R(rb) + ")");
                    case 792: return setA("ppu_sraw(s, " + R(rt) + ", " + R(rb) + ")");
                    case 794: return setA("ppu_srad(s, " + R(rt) + ", " + R(rb) + ")");
                    case 824: return setA("ppu_srawi(s, " + R(rt) + ", " + std::to_string(bits(w, 16, 5)) + ")");
                    case 26: return setA("ppu_cntlzw(" + R(rt) + ")");
                    case 58: return setA("ppu_cntlzd(" + R(rt) + ")");
                    case 954: return setA("(uint64_t)(int64_t)(int8_t)(uint8_t)" + R(rt));   // extsb
                    case 922: return setA("(uint64_t)(int64_t)(int16_t)(uint16_t)" + R(rt)); // extsh
                    case 986: return setA("(uint64_t)(int64_t)(int32_t)(uint32_t)" + R(rt)); // extsw
                    case 339: {  // mfspr
                        int spr = static_cast<int>(bits(w, 11, 5)) | (static_cast<int>(bits(w, 16, 5)) << 5);
                        if (spr == 8) { o = R(rt) + " = s.lr;"; return true; }
                        if (spr == 9) { o = R(rt) + " = s.ctr;"; return true; }
                        if (spr == 1) { o = R(rt) + " = s.xer;"; return true; }
                        return false;
                    }
                    case 467: {  // mtspr
                        int spr = static_cast<int>(bits(w, 11, 5)) | (static_cast<int>(bits(w, 16, 5)) << 5);
                        if (spr == 8) { o = "s.lr = " + R(rt) + ";"; return true; }
                        if (spr == 9) { o = "s.ctr = " + R(rt) + ";"; return true; }
                        if (spr == 1) { o = "s.xer = " + R(rt) + ";"; return true; }
                        return false;
                    }
                    case 19:  // mfcr
                        o = R(rt) + " = s.cr & 0xFFFFFFFFull;";
                        return true;
                    case 144: {  // mtcrf
                        uint32_t crm = bits(w, 12, 8);
                        o.clear();
                        for (int i = 0; i < 8; i++) {
                            if (crm & (0x80u >> i)) {
                                o += "ppu_set_cr_field_raw(s, " + std::to_string(i) + ", (int)((" + R(rt) +
                                     " >> " + std::to_string(28 - 4 * i) + ") & 0xFull)); ";
                            }
                        }
                        if (o.empty()) o = "(void)0;";
                        return true;
                    }
                    case 598:  // sync / lwsync
                    case 854:  // eieio
                        o = "(void)0;";
                        return true;
                    default:
                        break;
                }
            }

            // Loads and stores (X-form)
            auto ldX = [&](int rrt, int rra, int rrb, const char* memfn, const char* cvt, bool update) -> bool {
                o = "{ uint64_t ea = " + eaX(rra, rrb) + "; " + R(rrt) + " = " + cvt + "s.mem->" + memfn +
                    "(ea);" + (update ? (" " + R(rra) + " = ea;") : std::string()) + " }";
                return true;
            };
            auto stX = [&](int rrt, int rra, int rrb, const char* memfn, const char* argCast, bool update) -> bool {
                o = "{ uint64_t ea = " + eaX(rra, rrb) + "; s.mem->" + memfn + "(ea, " + argCast + R(rrt) +
                    ");" + (update ? (" " + R(rra) + " = ea;") : std::string()) + " }";
                return true;
            };
            // AltiVec / VMX loads, stores and permute-control generators (op 31).
            switch (xo10) {
                case 103:  // lvx
                case 359:  // lvxl
                    o = "{ uint64_t ea = (" + eaX(ra, rb) + ") & ~15ull; s.mem->rvec(ea, " + V(rt) + "); }";
                    return true;
                case 231:  // stvx
                case 487:  // stvxl
                    o = "{ uint64_t ea = (" + eaX(ra, rb) + ") & ~15ull; s.mem->wvec(ea, " + V(rt) + "); }";
                    return true;
                case 6:  // lvsl
                    o = "{ uint64_t sh = (" + eaX(ra, rb) + ") & 15ull; for (int i = 0; i < 16; i++) " + V(rt) +
                        "[i] = (uint8_t)(i + sh); }";
                    return true;
                case 38:  // lvsr
                    o = "{ uint64_t sh = (" + eaX(ra, rb) + ") & 15ull; for (int i = 0; i < 16; i++) " + V(rt) +
                        "[i] = (uint8_t)((i + 32 - sh) & 0x1F); }";
                    return true;
                // Cell unaligned vector loads/stores (lvlx/lvrx/stvlx/stvrx).
                case 519:  // lvlx vD, rA, rB: 16 bytes from the unaligned EA
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; s.mem->rvec(ea, " + V(rt) + "); }";
                    return true;
                case 551: {  // lvrx vD, rA, rB: zero EA&15 bytes, then 16-n bytes from EA
                    const std::string v = V(rt);
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; unsigned n = (unsigned)(ea & 15ull); for (unsigned i = 0; i < 16; i++) " + v +
                        "[i] = i < n ? 0 : s.mem->r8(ea + (i - n)); }";
                    return true;
                }
                case 647:  // stvlx vS, rA, rB: store 16 bytes at the unaligned EA
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; s.mem->wvec(ea, " + V(rt) + "); }";
                    return true;
                case 679: {  // stvrx vS, rA, rB: store vS[n..16) at EA, n = EA&15
                    const std::string v = V(rt);
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; unsigned n = (unsigned)(ea & 15ull); for (unsigned i = 0; i < 16 - n; i++) s.mem->w8(ea + i, " + v +
                        "[n + i]); }";
                    return true;
                }
                case 199: {  // stvewx: store word element selected by EA low bits
                    const std::string v = V(rt);
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; s.mem->w32(ea & ~3ull, v_ld32(" + v + " + 4 * ((ea >> 2) & 3))); }";
                    return true;
                }
                case 278:  // dcbt: data cache prefetch hint
                    o = "(void)0;";
                    return true;
                case 371:  // mftb (TBR; decoding ignores the TBR field)
                    o = R(rt) + " = ppu_mftb(s);";
                    return true;
                case 983:  // stfiwx: store low 32 bits of frS
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; s.mem->w32(ea, (uint32_t)ppu_fpr_to_bits(" + F(rt) + ")); }";
                    return true;
                case 207: {  // isel rT, rA, rB, BC
                    int bc = static_cast<int>(bits(w, 21, 5));
                    o = R(rt) + " = ppu_cr_bit(s, " + std::to_string(bc) + ") ? " + R(ra) + " : " + R(rb) + ";";
                    return true;
                }
                // FPU X-form loads and stores.
                case 535:  // lfsx
                case 567:  // lfsux
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; " + F(rt) + " = ppu_f32_from_bits(s.mem->r32(ea));" +
                        (xo10 == 567 ? (" " + R(ra) + " = ea;") : std::string()) + " }";
                    return true;
                case 599:  // lfdx
                case 631:  // lfdux
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; " + F(rt) + " = ppu_fpr_from_bits(s.mem->r64(ea));" +
                        (xo10 == 631 ? (" " + R(ra) + " = ea;") : std::string()) + " }";
                    return true;
                case 663:  // stfsx
                case 695:  // stfsux
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; s.mem->w32(ea, ppu_f32_to_bits(" + F(rt) + "));" +
                        (xo10 == 695 ? (" " + R(ra) + " = ea;") : std::string()) + " }";
                    return true;
                case 727:  // stfdx
                case 759:  // stfdux
                    o = "{ uint64_t ea = " + eaX(ra, rb) + "; s.mem->w64(ea, ppu_fpr_to_bits(" + F(rt) + "));" +
                        (xo10 == 759 ? (" " + R(ra) + " = ea;") : std::string()) + " }";
                    return true;
                default:
                    break;
            }
            if (xo10 == 20) {  // lwarx (single-thread runtime: reservation is advisory)
                o = "{ uint64_t ea = " + eaX(ra, rb) + "; " + R(rt) + " = s.mem->r32(ea); s.reserveAddr = ea; s.reserveValid = true; }";
                return true;
            }
            if (xo10 == 150 && rc) {  // stwcx.
                o = "{ uint64_t ea = " + eaX(ra, rb) + "; bool ok = s.reserveValid && s.reserveAddr == ea; if (ok) s.mem->w32(ea, (uint32_t)" +
                    R(rt) + "); s.reserveValid = false; ppu_set_cr_field(s, 0, false, false, ok); }";
                return true;
            }
            switch (xo10) {
                case 23: return ldX(rt, ra, rb, "r32", "", false);
                case 55: return ldX(rt, ra, rb, "r32", "", true);
                case 87: return ldX(rt, ra, rb, "r8", "", false);
                case 119: return ldX(rt, ra, rb, "r8", "", true);
                case 279: return ldX(rt, ra, rb, "r16", "", false);
                case 311: return ldX(rt, ra, rb, "r16", "", true);
                case 343: return ldX(rt, ra, rb, "r16", "(uint64_t)(int64_t)(int16_t)", false);
                case 375: return ldX(rt, ra, rb, "r16", "(uint64_t)(int64_t)(int16_t)", true);
                case 341: return ldX(rt, ra, rb, "r32", "(uint64_t)(int64_t)(int32_t)", false);
                case 373: return ldX(rt, ra, rb, "r32", "(uint64_t)(int64_t)(int32_t)", true);
                case 21: return ldX(rt, ra, rb, "r64", "", false);
                case 53: return ldX(rt, ra, rb, "r64", "", true);
                case 151: return stX(rt, ra, rb, "w32", "(uint32_t)", false);
                case 183: return stX(rt, ra, rb, "w32", "(uint32_t)", true);
                case 215: return stX(rt, ra, rb, "w8", "(uint8_t)", false);
                case 247: return stX(rt, ra, rb, "w8", "(uint8_t)", true);
                case 407: return stX(rt, ra, rb, "w16", "(uint16_t)", false);
                case 439: return stX(rt, ra, rb, "w16", "(uint16_t)", true);
                case 149: return stX(rt, ra, rb, "w64", "", false);
                case 181: return stX(rt, ra, rb, "w64", "", true);
                case 534:  // lwbrx
                    o = R(rt) + " = ppu_bswap32(s.mem->r32(" + eaX(ra, rb) + "));";
                    return true;
                case 790:  // lhbrx
                    o = R(rt) + " = ppu_bswap16(s.mem->r16(" + eaX(ra, rb) + "));";
                    return true;
                case 532:  // ldbrx
                    o = R(rt) + " = ppu_bswap64(s.mem->r64(" + eaX(ra, rb) + "));";
                    return true;
                case 662:  // stwbrx
                    o = "s.mem->w32(" + eaX(ra, rb) + ", (uint32_t)ppu_bswap32(" + R(rt) + "));";
                    return true;
                case 918:  // sthbrx
                    o = "s.mem->w16(" + eaX(ra, rb) + ", (uint16_t)ppu_bswap16(" + R(rt) + "));";
                    return true;
                case 660:  // stdbrx
                    o = "s.mem->w64(" + eaX(ra, rb) + ", ppu_bswap64(" + R(rt) + "));";
                    return true;
                default:
                    return false;
            }
        }

        // ---- D-form loads and stores ---------------------------------------
        case 32: case 33: case 34: case 35: case 40: case 41: case 42: case 43: {
            const char* memfn = "r32";
            const char* cvt = "";
            bool update = false;
            switch (op) {
                case 32: memfn = "r32"; break;
                case 33: memfn = "r32"; update = true; break;
                case 34: memfn = "r8"; break;
                case 35: memfn = "r8"; update = true; break;
                case 40: memfn = "r16"; break;
                case 41: memfn = "r16"; update = true; break;
                case 42: memfn = "r16"; cvt = "(uint64_t)(int64_t)(int16_t)"; break;
                case 43: memfn = "r16"; cvt = "(uint64_t)(int64_t)(int16_t)"; update = true; break;
                default: break;
            }
            o = "{ uint64_t ea = " + eaD(ra, simm16(w)) + "; " + R(rt) + " = " + cvt + "s.mem->" + memfn +
                "(ea);" + (update ? (" " + R(ra) + " = ea;") : std::string()) + " }";
            return true;
        }
        case 36: case 37: case 38: case 39: case 44: case 45: {
            const char* memfn = "w32";
            const char* argCast = "(uint32_t)";
            bool update = false;
            switch (op) {
                case 36: break;
                case 37: update = true; break;
                case 38: memfn = "w8"; argCast = "(uint8_t)"; break;
                case 39: memfn = "w8"; argCast = "(uint8_t)"; update = true; break;
                case 44: memfn = "w16"; argCast = "(uint16_t)"; break;
                case 45: memfn = "w16"; argCast = "(uint16_t)"; update = true; break;
                default: break;
            }
            o = "{ uint64_t ea = " + eaD(ra, simm16(w)) + "; s.mem->" + memfn + "(ea, " + argCast + R(rt) +
                ");" + (update ? (" " + R(ra) + " = ea;") : std::string()) + " }";
            return true;
        }

        // ---- DS-form 64-bit loads and stores ---------------------------------
        case 58: case 62: {
            int xo2 = static_cast<int>(bits(w, 30, 2));
            int64_t disp = sext(bits(w, 16, 14), 14) * 4;
            std::string ea = eaD(ra, disp);
            if (op == 58 && xo2 == 0) {
                o = "{ uint64_t ea = " + ea + "; " + R(rt) + " = s.mem->r64(ea); }";
                return true;
            }
            if (op == 58 && xo2 == 1) {
                o = "{ uint64_t ea = " + ea + "; " + R(rt) + " = s.mem->r64(ea); " + R(ra) + " = ea; }";
                return true;
            }
            if (op == 58 && xo2 == 2) {
                o = "{ uint64_t ea = " + ea + "; " + R(rt) + " = (uint64_t)(int64_t)(int32_t)s.mem->r32(ea); }";
                return true;
            }
            if (op == 62 && xo2 == 0) {
                o = "{ uint64_t ea = " + ea + "; s.mem->w64(ea, " + R(rt) + "); }";
                return true;
            }
            if (op == 62 && xo2 == 1) {
                o = "{ uint64_t ea = " + ea + "; s.mem->w64(ea, " + R(rt) + "); " + R(ra) + " = ea; }";
                return true;
            }
            return false;
        }

        // ---- FPU loads and stores (D-form) -----------------------------------
        case 48: case 49: case 50: case 51: case 52: case 53: case 54: case 55: {
            const bool update = (op == 49 || op == 51 || op == 53 || op == 55);
            const bool store = (op >= 52);
            const bool single = (op == 48 || op == 49 || op == 52 || op == 53);
            const std::string ea = "{ uint64_t ea = " + eaD(ra, simm16(w)) + "; ";
            const std::string upd = update ? (" " + R(ra) + " = ea;") : std::string();
            if (!store && single) {
                o = ea + F(rt) + " = ppu_f32_from_bits(s.mem->r32(ea));" + upd + " }";
            } else if (!store) {
                o = ea + F(rt) + " = ppu_fpr_from_bits(s.mem->r64(ea));" + upd + " }";
            } else if (single) {
                o = ea + "s.mem->w32(ea, ppu_f32_to_bits(" + F(rt) + "));" + upd + " }";
            } else {
                o = ea + "s.mem->w64(ea, ppu_fpr_to_bits(" + F(rt) + "));" + upd + " }";
            }
            return true;
        }

        // ---- FPU arithmetic, compare and moves (op 59 / 63) -----------------
        case 59:
        case 63: {
            const bool single = op == 59;
            const uint32_t xo10 = bits(w, 21, 10);
            const int xo5 = static_cast<int>(bits(w, 26, 5));
            const int frt = rt, fra = ra, frb = rb;
            const int frc = static_cast<int>(bits(w, 21, 5));
            // CR1 (FPSCR summary) is set to "no exception" on Rc=1.
            const std::string rc1 = rc ? " ppu_set_cr_field_raw(s, 1, 0);" : std::string();
            auto conv = [&](const std::string& expr) {
                return single ? ("ppu_f32(" + expr + ")") : ("(" + expr + ")");
            };
            switch (xo5) {
                case 18:  // fdiv / fdivs
                    o = F(frt) + " = " + conv(F(fra) + " / " + F(frb)) + ";" + rc1;
                    return true;
                case 20:  // fsub / fsubs
                    o = F(frt) + " = " + conv(F(fra) + " - " + F(frb)) + ";" + rc1;
                    return true;
                case 21:  // fadd / fadds
                    o = F(frt) + " = " + conv(F(fra) + " + " + F(frb)) + ";" + rc1;
                    return true;
                case 22:  // fsqrt / fsqrts (frD = sqrt(frB))
                    o = F(frt) + " = " + conv("std::sqrt(" + F(frb) + ")") + ";" + rc1;
                    return true;
                case 23:  // fsel (double only)
                    if (single) return false;
                    o = F(frt) + " = (" + F(fra) + " >= 0.0) ? " + F(frc) + " : " + F(frb) + ";" + rc1;
                    return true;
                case 24:  // fre / fres (approximation; exact reciprocal is a superset)
                    o = F(frt) + " = " + conv("1.0 / " + F(frb)) + ";" + rc1;
                    return true;
                case 25:  // fmul / fmuls (frD = frA * frC)
                    o = F(frt) + " = " + conv(F(fra) + " * " + F(frc)) + ";" + rc1;
                    return true;
                case 26:  // frsqrte / frsqrtes
                    o = F(frt) + " = " + conv("1.0 / std::sqrt(" + F(frb) + ")") + ";" + rc1;
                    return true;
                case 28:  // fmsub / fmsubs (frA * frC - frB)
                    o = F(frt) + " = " + conv(F(fra) + " * " + F(frc) + " - " + F(frb)) + ";" + rc1;
                    return true;
                case 29:  // fmadd / fmadds (frA * frC + frB)
                    o = F(frt) + " = " + conv(F(fra) + " * " + F(frc) + " + " + F(frb)) + ";" + rc1;
                    return true;
                case 30:  // fnmsub / fnmsubs
                    o = F(frt) + " = " + conv("-(" + F(fra) + " * " + F(frc) + " - " + F(frb) + ")") + ";" + rc1;
                    return true;
                case 31:  // fnmadd / fnmadds
                    o = F(frt) + " = " + conv("-(" + F(fra) + " * " + F(frc) + " + " + F(frb) + ")") + ";" + rc1;
                    return true;
                default:
                    break;
            }
            if (single) return false;
            switch (xo10) {
                case 0:   // fcmpu
                case 32: {  // fcmpo
                    const int crf = static_cast<int>(bits(w, 6, 3));
                    o = "ppu_fpu_compare(s, " + std::to_string(crf) + ", " + F(fra) + ", " + F(frb) + ");";
                    return true;
                }
                case 8:  // fcpsgn frD = copysign(frB, frA)
                    o = F(frt) + " = ppu_fpr_from_bits((ppu_fpr_to_bits(" + F(frb) + ") & 0x7FFFFFFFFFFFFFFFull) | (ppu_fpr_to_bits(" +
                        F(fra) + ") & 0x8000000000000000ull));" + rc1;
                    return true;
                case 12:  // frsp
                    o = F(frt) + " = ppu_f32(" + F(frb) + ");" + rc1;
                    return true;
                case 14:  // fctiw (round toward nearest)
                    o = F(frt) + " = ppu_fpr_from_bits(ppu_fctiw_round(" + F(frb) + "));" + rc1;
                    return true;
                case 15:  // fctiwz (truncate)
                    o = F(frt) + " = ppu_fpr_from_bits(ppu_fctiw(" + F(frb) + "));" + rc1;
                    return true;
                case 38:  // mtfsb1 (FPSCR modeling not implemented)
                case 70:  // mtfsb0
                case 134: // mtfsfi
                case 711: // mtfsf
                    o = "(void)0;";
                    return true;
                case 40:  // fneg
                    o = F(frt) + " = -" + F(frb) + ";" + rc1;
                    return true;
                case 64: {  // mcrfs crfD, crfS
                    const int crfD = static_cast<int>(bits(w, 6, 3));
                    o = "ppu_set_cr_field_raw(s, " + std::to_string(crfD) + ", 0);";
                    return true;
                }
                case 72:  // fmr
                    o = F(frt) + " = " + F(frb) + ";" + rc1;
                    return true;
                case 136:  // fnabs
                    o = F(frt) + " = -std::fabs(" + F(frb) + ");" + rc1;
                    return true;
                case 264:  // fabs
                    o = F(frt) + " = std::fabs(" + F(frb) + ");" + rc1;
                    return true;
                case 583:  // mffs
                    o = F(frt) + " = ppu_fpr_from_bits((uint64_t)s.fpscr);" + rc1;
                    return true;
                case 814:  // fctid
                    o = F(frt) + " = ppu_fpr_from_bits(ppu_fctid_round(" + F(frb) + "));" + rc1;
                    return true;
                case 815:  // fctidz
                    o = F(frt) + " = ppu_fpr_from_bits(ppu_fctid(" + F(frb) + "));" + rc1;
                    return true;
                case 846:  // fcfid (signed 64-bit integer in frB -> double)
                    o = F(frt) + " = (double)(int64_t)ppu_fpr_to_bits(" + F(frb) + ");" + rc1;
                    return true;
                default:
                    return false;
            }
        }

        // ---- AltiVec / VMX vector instructions (op 4) -----------------------
        case 4: {
            const int vd = rt, va = ra, vb = rb;
            const int vc = static_cast<int>(bits(w, 21, 5));
            const uint32_t xo11 = bits(w, 21, 11);
            const uint32_t xo6 = xo11 & 0x3Fu;
            auto v3 = [&](const char* fn) -> bool {
                o = std::string(fn) + "(" + V(vd) + ", " + V(va) + ", " + V(vb) + ");";
                return true;
            };
            auto v3c = [&](const char* fn) -> bool {
                o = std::string(fn) + "(" + V(vd) + ", " + V(va) + ", " + V(vb) + ", " + V(vc) + ");";
                return true;
            };
            // VA-form: XO in bits 26..31, four vector operands (vD, vA, vB, vC).
            if (xo6 == 42) return v3c("v_sel");
            if (xo6 == 43) return v3c("v_perm");
            if (xo6 == 44) {
                o = "v_sldoi(" + V(vd) + ", " + V(va) + ", " + V(vb) + ", " + std::to_string(vc & 15) + ");";
                return true;
            }
            if (xo6 == 46) {  // vmaddfp: vD = vA * vC + vB
                o = "v_maddfp(" + V(vd) + ", " + V(va) + ", " + V(vc) + ", " + V(vb) + ");";
                return true;
            }
            if (xo6 == 47) {  // vnmsubfp: vD = vB - vA * vC
                o = "v_nmsubfp(" + V(vd) + ", " + V(va) + ", " + V(vc) + ", " + V(vb) + ");";
                return true;
            }
            if (xo6 == 32 || xo6 == 33) {  // vmhaddshs (32) / vmhraddshs (33, rounded)
                o = std::string("v_mhaddshs(") + V(vd) + ", " + V(va) + ", " + V(vb) + ", " + V(vc) + ", " +
                    (xo6 == 33 ? "true" : "false") + ");";
                return true;
            }
            if (xo6 == 34) {  // vmladduhm: vD = vA * vB + vC (halfwords, modulo)
                o = "v_mladduhm(" + V(vd) + ", " + V(va) + ", " + V(vb) + ", " + V(vc) + ");";
                return true;
            }
            if (xo6 == 38) {  // vmsumuhm
                o = "v_msumuhm(" + V(vd) + ", " + V(va) + ", " + V(vb) + ", " + V(vc) + ");";
                return true;
            }
            if (xo6 == 40) {  // vmsumshm
                o = "v_msumshm(" + V(vd) + ", " + V(va) + ", " + V(vb) + ", " + V(vc) + ");";
                return true;
            }
            // Unary splat-immediate and permute-control-free forms.
            if (xo11 == 780 || xo11 == 844 || xo11 == 908) {  // vspltisb/h/w: vD = sext5(vB)
                const int imm = static_cast<int>(sext(bits(w, 11, 5), 5));
                if (xo11 == 780) o = "v_spltisb(" + V(vd) + ", " + std::to_string(imm) + ");";
                else if (xo11 == 844) o = "v_spltish(" + V(vd) + ", " + std::to_string(imm) + ");";
                else o = "v_spltisw(" + V(vd) + ", " + std::to_string(imm) + ");";
                return true;
            }
            switch (xo11) {
                // splat from element index (UIM in bits 16..20)
                case 524: o = "v_spltb(" + V(vd) + ", " + V(vb) + ", " + std::to_string(bits(w, 11, 5)) + ");"; return true;
                case 588: o = "v_splth(" + V(vd) + ", " + V(vb) + ", " + std::to_string(bits(w, 11, 5)) + ");"; return true;
                case 652: o = "v_spltw(" + V(vd) + ", " + V(vb) + ", " + std::to_string(bits(w, 11, 5)) + ");"; return true;
                // unary unpack
                case 526: o = "v_upkhsb(" + V(vd) + ", " + V(vb) + ");"; return true;
                case 590: o = "v_upkhsh(" + V(vd) + ", " + V(vb) + ");"; return true;
                case 654: o = "v_upklsb(" + V(vd) + ", " + V(vb) + ");"; return true;
                case 718: o = "v_upklsh(" + V(vd) + ", " + V(vb) + ");"; return true;
                // logical
                case 1028: return v3("v_and");
                case 1092: return v3("v_andc");
                case 1156: return v3("v_or");
                case 1220: return v3("v_xor");
                case 1284: return v3("v_nor");
                // add / sub
                case 0: return v3("v_addubm");
                case 64: return v3("v_adduhm");
                case 128: return v3("v_adduwm");
                case 192: return v3("v_addudm");
                case 1024: return v3("v_sububm");
                case 1088: return v3("v_subuhm");
                case 1152: return v3("v_subuwm");
                case 1216: return v3("v_subudm");
                // min / max
                case 2: return v3("v_maxub");
                case 514: return v3("v_minub");
                case 66: return v3("v_maxuh");
                case 578: return v3("v_minuh");
                case 130: return v3("v_maxuw");
                case 642: return v3("v_minuw");
                case 386: return v3("v_maxsw");
                case 1034: return v3("v_maxfp");
                case 1098: return v3("v_minfp");
                case 266: o = "v_refp(" + V(vd) + ", " + V(vb) + ");"; return true;
                case 330: o = "v_rsqrtefp(" + V(vd) + ", " + V(vb) + ");"; return true;
                case 778: o = "v_cfux(" + V(vd) + ", " + V(vb) + ", " + std::to_string(rb) + ");"; return true;
                case 842: o = "v_cfsx(" + V(vd) + ", " + V(vb) + ", " + std::to_string(rb) + ");"; return true;
                case 906: o = "v_ctuxs(" + V(vd) + ", " + V(vb) + ", " + std::to_string(rb) + ");"; return true;
                case 970: o = "v_ctsxs(" + V(vd) + ", " + V(vb) + ", " + std::to_string(rb) + ");"; return true;
                case 142: return v3("v_pkuhus");
                case 206: return v3("v_pkuwus");
                case 4: return v3("v_rlb");
                case 132: return v3("v_rlw");
                // merge
                case 12: return v3("v_mrghb");
                case 268: return v3("v_mrglb");
                case 76: return v3("v_mrghh");
                case 332: return v3("v_mrglh");
                case 140: return v3("v_mrghw");
                case 396: return v3("v_mrglw");
                // shifts
                case 260: return v3("v_slb");
                case 516: return v3("v_srb");
                case 772: return v3("v_srab");
                case 324: return v3("v_slh");
                case 580: return v3("v_srh");
                case 836: return v3("v_srah");
                case 388: return v3("v_slw");
                case 644: return v3("v_srw");
                case 900: return v3("v_sraw");
                case 1476: return v3("v_sld");
                case 1732: return v3("v_srd");
                case 452: return v3("v_sl");
                case 708: return v3("v_sr");
                // pack
                case 14: return v3("v_pkuhum");
                case 78: return v3("v_pkuwum");
                case 270: return v3("v_pkshus");
                case 398: return v3("v_pkshss");
                // floating point
                case 10: {  // vaddfp
                    o = "{ for (int i = 0; i < 4; i++) v_stf32(" + V(vd) + " + 4 * i, v_f32(" + V(va) + " + 4 * i) + v_f32(" +
                        V(vb) + " + 4 * i)); }";
                    return true;
                }
                case 74: {  // vsubfp
                    o = "{ for (int i = 0; i < 4; i++) v_stf32(" + V(vd) + " + 4 * i, v_f32(" + V(va) + " + 4 * i) - v_f32(" +
                        V(vb) + " + 4 * i)); }";
                    return true;
                }
                default:
                    break;
            }
            // Vector compare (Rc bit 31 = xo11 bit 10 = 1024).
            const uint32_t base = xo11 & ~1024u;
            const char* cmp = nullptr;
            switch (base) {
                case 6: cmp = "v_cmpequb"; break;
                case 70: cmp = "v_cmpequh"; break;
                case 134: cmp = "v_cmpequw"; break;
                case 518: cmp = "v_cmpgtub"; break;
                case 582: cmp = "v_cmpgtuh"; break;
                case 646: cmp = "v_cmpgtuw"; break;
                case 902: cmp = "v_cmpgtsw"; break;
                case 198: cmp = "v_cmpeqfp"; break;
                case 454: cmp = "v_cmpgefp"; break;
                case 710: cmp = "v_cmpgtfp"; break;
                default: return false;
            }
            o = std::string(cmp) + "(" + V(vd) + ", " + V(va) + ", " + V(vb) + ");";
            if (xo11 & 1024u) {
                o = "{ " + o + " bool all = true; for (int i = 0; i < 16; i++) all = all && (" + V(vd) +
                    "[i] != 0); ppu_set_cr_field(s, 6, all, false, false); }";
            }
            return true;
        }

        default:
            return false;
    }
}

uint64_t functionEnd(const Ps3Elf& elf, const std::vector<uint32_t>& funcs, size_t i) {
    uint64_t start = funcs[i];
    uint64_t segEnd = elf.execEnd(start);
    if (i + 1 < funcs.size()) {
        uint64_t next = funcs[i + 1];
        if (next > start && next <= segEnd) return next;
    }
    return segEnd;
}

// Function body end: the next function start (or segment end), cut at the
// first illegal word (primary opcode 0: zero padding, string data, tables).
// Without this cut, the last discovered function runs through .rodata.
uint64_t bodyEnd(const Ps3Elf& elf, const std::vector<uint32_t>& funcs, size_t i) {
    uint64_t end = functionEnd(elf, funcs, i);
    for (uint64_t a = funcs[i]; a + 4 <= end; a += 4) {
        uint32_t w = 0;
        if (!elf.readWord(a, w)) return a;
        if ((w >> 26) == 0) {
            uint64_t te = embeddedTableEnd(elf, a, end);
            if (te != 0) { a = te - 4; continue; }  // skip embedded jump table
            return a;
        }
    }
    return end;
}

}  // namespace

std::string insnFamily(uint32_t raw) {
    const uint32_t op = raw >> 26;
    char b[48];
    if (op == 31 || op == 19 || op == 59 || op == 63) {
        std::snprintf(b, sizeof b, "op%02u_xo%03u", op, (raw >> 1) & 0x3FFu);
    } else if (op == 30) {
        std::snprintf(b, sizeof b, "op30_xo%u", (raw >> 1) & 0xFu);
    } else if (op == 4) {
        std::snprintf(b, sizeof b, "op04_xo%u", raw & 0x7FFu);
    } else {
        std::snprintf(b, sizeof b, "op%02u", op);
    }
    return b;
}

bool insnSupported(uint32_t raw) {
    static const std::set<uint64_t> kNone;
    EmitCtx ctx;
    ctx.fnStart = 0;
    ctx.fnEnd = ~0ull;
    ctx.funcs = &kNone;
    std::string tmp;
    return emitInsn(0, raw, ctx, tmp);
}

std::vector<uint32_t> discoverFunctions(const Ps3Elf& elf, std::vector<std::string>& notes) {
    std::set<uint32_t> found;
    if (elf.entryCode != 0 && elf.isExec(elf.entryCode, 4)) {
        found.insert(static_cast<uint32_t>(elf.entryCode));
    }
    for (const ElfSymbol& s : elf.symbols) {
        if (!s.defined() || s.type() != 2 /* STT_FUNC */) continue;
        if (elf.isExec(s.value, 4)) {
            found.insert(static_cast<uint32_t>(s.value));
        }
    }
    // Direct branch-and-link targets inside executable segments.
    for (const ElfSegment& seg : elf.segments) {
        if (!seg.isExec()) continue;
        for (uint64_t a = seg.vaddr; a + 4 <= seg.vaddr + seg.filesz; a += 4) {
            uint32_t w = 0;
            if (!elf.readWord(a, w)) break;
            if ((w >> 26) == 18 && (w & 1u) != 0 && ((w >> 1) & 1u) == 0) {
                int64_t disp = sext(bits(w, 6, 24) << 2, 26);
                uint64_t target = a + static_cast<uint64_t>(disp);
                if (elf.isExec(target, 4)) found.insert(static_cast<uint32_t>(target));
            }
        }
    }
    // Tail-called functions: an unconditional `b target` whose target starts
    // with a standard function prologue (stdu/stwu/mflr) is a separate function
    // that no bl or descriptor refers to.
    {
        int added = 0;
        for (const ElfSegment& seg : elf.segments) {
            if (!seg.isExec()) continue;
            for (uint64_t a = seg.vaddr; a + 4 <= seg.vaddr + seg.filesz; a += 4) {
                uint32_t w = 0;
                if (!elf.readWord(a, w)) break;
                if ((w >> 26) != 18 || (w & 1u) != 0 || ((w >> 1) & 1u) != 0) continue;
                int64_t disp = sext(bits(w, 6, 24) << 2, 26);
                uint64_t target = a + static_cast<uint64_t>(disp);
                if (!elf.isExec(target, 4) || found.count(static_cast<uint32_t>(target))) continue;
                uint32_t tw = 0;
                if (!elf.readWord(target, tw)) continue;
                const uint32_t top = tw >> 26;
                if (top == 62 || top == 37 || tw == 0x7C0802A6u) {
                    if (found.insert(static_cast<uint32_t>(target)).second) added++;
                }
            }
        }
        notes.push_back("tail-call prologue starts: " + std::to_string(added) + " functions added");
    }
    // ELFv1 function descriptors in .opd: { code address, TOC, environment }.
    if (const ElfSection* opd = elf.section(".opd")) {
        int added = 0;
        for (uint64_t off = 0; off + 24 <= opd->size; off += 24) {
            uint64_t code = 0;
            if (!elf.readBytes(opd->addr + off, &code, 8)) continue;
            // readBytes returns big-endian file bytes; decode as big-endian u64.
            uint64_t v = 0;
            for (int i = 0; i < 8; i++) v = (v << 8) | (reinterpret_cast<const uint8_t*>(&code)[i]);
            if (elf.isExec(v, 4)) {
                if (found.insert(static_cast<uint32_t>(v)).second) added++;
            }
        }
        notes.push_back(".opd descriptors: " + std::to_string(added) + " function starts added");
    }
    // Local ELFv1 function descriptors {u32 code, u32 TOC} in data segments.
    // Indirect calls load the code and TOC words from these pairs, so the code
    // address may never be the target of a direct bl. The TOC word must match
    // the entry TOC (or point into a non-executable segment) to reject data.
    {
        int added = 0;
        for (const ElfSegment& seg : elf.segments) {
            if (!seg.isLoad() || seg.filesz < 8) continue;
            std::vector<uint8_t> buf(static_cast<size_t>(seg.filesz));
            if (!elf.readBytes(seg.vaddr, buf.data(), buf.size())) continue;
            auto wordAt = [&](uint64_t off) {
                return (static_cast<uint32_t>(buf[off]) << 24) | (static_cast<uint32_t>(buf[off + 1]) << 16) |
                       (static_cast<uint32_t>(buf[off + 2]) << 8) | buf[off + 3];
            };
            for (uint64_t off = 0; off + 8 <= seg.filesz; off += 4) {
                const uint32_t code = wordAt(off);
                if (code == 0 || (code & 3u) != 0 || !elf.isExec(code, 4)) continue;
                const uint32_t tocv = wordAt(off + 4);
                bool tocOk = false;
                if (elf.toc != 0 && tocv == static_cast<uint32_t>(elf.toc)) tocOk = true;
                if (!seg.isExec()) {
                    for (const ElfSegment& ts : elf.segments) {
                        if (!ts.isLoad() || ts.isExec() || tocv == 0) continue;
                        if (tocv >= ts.vaddr && tocv < ts.vaddr + ts.filesz) tocOk = true;
                    }
                }
                if (!tocOk) continue;
                if (found.insert(code).second) added++;
            }
        }
        notes.push_back("local function descriptors: " + std::to_string(added) + " function starts added");
    }
    // Thunks: functions that start with argument setup and then an unconditional
    // `b target` (tail branch). Their target is a real function start that no
    // descriptor or bl refers to. Scan the first few instructions of every known
    // function, repeating until no new starts appear.
    {
        for (int iter = 0; iter < 4; iter++) {
            const std::vector<uint32_t> snapshot(found.begin(), found.end());
            const size_t before = found.size();
            for (uint32_t st : snapshot) {
                for (int k = 0; k < 8; k++) {
                    const uint64_t a = static_cast<uint64_t>(st) + static_cast<uint64_t>(k) * 4;
                    uint32_t w = 0;
                    if (!elf.isExec(a, 4) || !elf.readWord(a, w)) break;
                    const uint32_t op = w >> 26;
                    if (op == 16) break;  // bc ends the straight-line block
                    if (op == 18) {
                        const bool aa = ((w >> 1) & 1u) != 0;
                        const bool lk = (w & 1u) != 0;
                        if (!lk) {
                            int64_t disp = sext(bits(w, 6, 24) << 2, 26);
                            uint64_t target = aa ? static_cast<uint64_t>(disp) : a + static_cast<uint64_t>(disp);
                            if ((target & 3u) == 0 && elf.isExec(target, 4)) {
                                found.insert(static_cast<uint32_t>(target));
                            }
                        }
                        break;
                    }
                }
            }
            if (found.size() == before) break;
        }
    }
    // Function pointers stored in non-executable PT_LOAD segments (.data/.rodata).
    int ptrCandidates = 0, ptrAdded = 0;
    for (const ElfSegment& seg : elf.segments) {
        if (!seg.isLoad() || seg.isExec() || seg.filesz == 0) continue;
        std::vector<uint8_t> buf(static_cast<size_t>(seg.filesz));
        if (!elf.readBytes(seg.vaddr, buf.data(), buf.size())) continue;
        for (uint64_t off = 0; off + 4 <= seg.filesz; off += 4) {
            uint32_t v = (static_cast<uint32_t>(buf[off]) << 24) | (static_cast<uint32_t>(buf[off + 1]) << 16) |
                         (static_cast<uint32_t>(buf[off + 2]) << 8) | buf[off + 3];
            if (v == 0 || (v & 3u) != 0 || !elf.isExec(v, 4)) continue;
            ptrCandidates++;
            // Reject values that point into the middle of a known function.
            auto next = found.upper_bound(v);
            if (next != found.begin()) {
                auto prev = std::prev(next);
                if (*prev == v) continue;
                // Ranges between known functions are trustworthy; the last function's
                // range runs to the segment end and may still contain undiscovered code.
                if (next != found.end() && v < *next) continue;
            }
            if (found.insert(v).second) ptrAdded++;
        }
    }
    notes.push_back("data function pointers: " + std::to_string(ptrCandidates) + " candidates, " +
                    std::to_string(ptrAdded) + " function starts added");
    // Drop bogus starts whose first word is not a PPU instruction (primary
    // opcode 0 = data, jump tables and padding that TOC pointers point at).
    for (auto it = found.begin(); it != found.end();) {
        uint32_t w = 0;
        if (!elf.readWord(*it, w) || (w >> 26) == 0) it = found.erase(it);
        else ++it;
    }
    // Cross-function tail branches: a branch without link from one function
    // into code outside its own range (for example shared register-setup
    // stubs without a prologue). Add those targets as function starts so the
    // lifted code can call them instead of dispatching an unregistered address.
    {
        int added = 0;
        for (int iter = 0; iter < 4; iter++) {
            const std::vector<uint32_t> snap(found.begin(), found.end());
            const size_t before = found.size();
            for (size_t i = 0; i < snap.size(); i++) {
                const uint64_t st = snap[i];
                uint64_t end = (i + 1 < snap.size()) ? snap[i + 1] : elf.execEnd(st);
                if (end <= st) continue;
                for (uint64_t a = st; a + 4 <= end; a += 4) {
                    uint32_t w = 0;
                    if (!elf.readWord(a, w)) break;
                    if ((w >> 26) == 0) {
                        uint64_t te = embeddedTableEnd(elf, a, end);
                        if (te != 0) { a = te - 4; continue; }
                        break;
                    }
                    const uint32_t op = w >> 26;
                    if ((w & 1u) != 0 || ((w >> 1) & 1u) != 0) continue;
                    uint64_t target = 0;
                    if (op == 18) {
                        int64_t disp = sext(bits(w, 6, 24) << 2, 26);
                        target = a + static_cast<uint64_t>(disp);
                    } else if (op == 16) {
                        int64_t disp = sext(bits(w, 16, 14) << 2, 16);
                        target = a + static_cast<uint64_t>(disp);
                    } else {
                        continue;
                    }
                    if (target < 0x10000 || !elf.isExec(target, 4)) continue;
                    if (target >= st && target < end) continue;  // local label
                    if (found.count(static_cast<uint32_t>(target))) continue;
                    uint32_t tw = 0;
                    if (!elf.readWord(target, tw) || (tw >> 26) == 0) continue;
                    if (found.insert(static_cast<uint32_t>(target)).second) added++;
                    if (found.size() > before + 2000) break;
                }
            }
            if (found.size() == before) break;
        }
        notes.push_back("tail-branch entry starts: " + std::to_string(added) + " functions added");
    }
    std::vector<uint32_t> out(found.begin(), found.end());
    return out;
}

LiftStats analyzeFunctions(const Ps3Elf& elf, const std::vector<uint32_t>& funcs) {
    LiftStats st;
    std::set<uint64_t> fset(funcs.begin(), funcs.end());
    for (size_t i = 0; i < funcs.size(); i++) {
        uint64_t end = bodyEnd(elf, funcs, i);
        if (end <= funcs[i]) continue;  // data, not code
        FunctionStats fs;
        fs.start = funcs[i];
        EmitCtx ctx;
        ctx.fnStart = funcs[i];
        ctx.fnEnd = end;
        ctx.funcs = &fset;
        std::string tmp;
        for (uint64_t a = funcs[i]; a + 4 <= end; a += 4) {
            uint32_t w = 0;
            if (!elf.readWord(a, w)) break;
            if ((w >> 26) == 0) {
                uint64_t te = embeddedTableEnd(elf, a, end);
                if (te != 0) { a = te - 4; continue; }
            }
            fs.total++;
            if (emitInsn(a, w, ctx, tmp)) {
                fs.supported++;
            } else {
                fs.unsupported++;
                std::string fam = insnFamily(w);
                st.families[fam]++;
                if (st.samples.size() < 24) st.samples.push_back({a, w, fam});
            }
        }
        st.total += fs.total;
        st.supported += fs.supported;
        st.unsupported += fs.unsupported;
        st.perFunction.push_back(fs);
    }
    return st;
}

bool liftModule(const Ps3Elf& elf, const std::vector<uint32_t>& funcs,
                const std::vector<std::pair<uint32_t, std::string>>& nids,
                std::string& outCpp, std::string& outPartsH,
                std::vector<std::pair<std::string, std::string>>& outParts,
                std::string& outH, std::string& err) {
    if (funcs.empty()) {
        err = "no functions discovered (no entry point, symbols or bl targets in executable segments)";
        return false;
    }
    std::set<uint64_t> fset(funcs.begin(), funcs.end());
    std::map<uint64_t, uint64_t> nextStart;
    for (size_t i = 0; i + 1 < funcs.size(); i++) nextStart[funcs[i]] = funcs[i + 1];
    outParts.clear();

    outH = "#pragma once\n"
           "#include <cstdint>\n"
           "namespace port { class Runtime; }\n"
           "namespace port_lifted {\n"
           "extern const uint64_t kEntry;\n"
           "void registerFunctions(port::Runtime& rt);\n"
           "}  // namespace port_lifted\n";

    // Shared declarations for all lifted functions (used by every part file).
    outPartsH = "// Generated by ps3port lift. Do not edit.\n"
                "#pragma once\n"
                "namespace port { struct PpuState; }\n"
                "namespace port_lifted {\n";
    for (size_t i = 0; i < funcs.size(); i++) {
        if (bodyEnd(elf, funcs, i) <= funcs[i]) continue;
        outPartsH += "void " + fnName(funcs[i]) + "(port::PpuState& s);\n";
    }
    outPartsH += "}  // namespace port_lifted\n";

    outCpp = "// Generated by ps3port lift. Do not edit.\n"
             "#include \"lifted.h\"\n"
             "#include \"lifted_parts.h\"\n"
             "#include \"runtime/Runtime.h\"\n"
             "namespace port_lifted {\n"
             "using namespace port;\n";

    // Keep each part file near 4 MiB so the whole module compiles in parallel TUs.
    const size_t kPartLimit = 4u * 1024u * 1024u;
    std::string part;
    auto flushPart = [&]() {
        if (!part.empty()) {
            outParts.push_back({"lifted_p" + std::to_string(outParts.size()) + ".cpp", std::move(part)});
            part.clear();
        }
        part = "// Generated by ps3port lift. Do not edit.\n"
               "#include \"lifted_parts.h\"\n"
               "#include \"runtime/Runtime.h\"\n"
               "namespace port_lifted {\n"
               "using namespace port;\n";
    };
    flushPart();

    for (size_t i = 0; i < funcs.size(); i++) {
        uint32_t start = funcs[i];
        uint64_t end = bodyEnd(elf, funcs, i);
        if (end <= start) continue;
        EmitCtx ctx;
        ctx.fnStart = start;
        ctx.fnEnd = end;
        ctx.funcs = &fset;

        part += "void " + fnName(start) + "(PpuState& s) {\n";
        part += "    uint64_t lr_saved = s.lr; (void)lr_saved;\n";
        // Labels are emitted only for direct branch targets and switch-case
        // targets inside this function.
        std::set<uint64_t> labelsNeeded;
        std::set<uint64_t> switchTargets;
        for (uint64_t a = start; a + 4 <= end; a += 4) {
            uint32_t w = 0;
            if (!elf.readWord(a, w)) break;
            uint32_t op = w >> 26;
            if (op == 0) {
                uint64_t te = embeddedTableEnd(elf, a, end);
                if (te != 0) {
                    for (uint64_t p = a; p + 4 <= te; p += 4) {
                        uint32_t v = 0;
                        if (!elf.readWord(p, v)) break;
                        uint64_t target = (a + static_cast<uint64_t>(static_cast<int64_t>(static_cast<int32_t>(v)))) & 0xFFFFFFFFull;
                        if (target > start && target < end && (target & 3) == 0) {
                            switchTargets.insert(target);
                            labelsNeeded.insert(target);
                        }
                    }
                    a = te - 4;
                    continue;
                }
            }
            uint64_t target = 0;
            bool isBranch = false;
            if (op == 18) {  // b / bl
                int64_t disp = sext(bits(w, 6, 24) << 2, 26);
                target = bits(w, 30, 1) ? static_cast<uint64_t>(disp) : a + static_cast<uint64_t>(disp);
                isBranch = true;
            } else if (op == 16) {  // bc
                int64_t disp = sext(bits(w, 16, 14) << 2, 16);
                target = bits(w, 30, 1) ? static_cast<uint64_t>(disp) : a + static_cast<uint64_t>(disp);
                isBranch = true;
            }
            if (isBranch && classifyTarget(target, ctx) == TargetKind::Inside) {
                labelsNeeded.insert(target);
            }
        }
        ctx.switchTargets = &switchTargets;
        for (uint64_t a = start; a + 4 <= end; a += 4) {
            uint32_t w = 0;
            if (!elf.readWord(a, w)) break;
            if ((w >> 26) == 0) {
                uint64_t te = embeddedTableEnd(elf, a, end);
                if (te != 0) { a = te - 4; continue; }
            }
            if (labelsNeeded.count(a)) part += lbl(a) + ":;\n";
            std::string stmt;
            if (emitInsn(a, w, ctx, stmt)) {
                part += "    " + stmt + "\n";
            } else {
                part += "    s.unsupported(" + u64s(a) + ", 0x" + hex64(w).substr(2) + "u, \"" +
                        insnFamily(w) + "\");\n";
            }
        }
        auto nxt = nextStart.find(start);
        if (nxt != nextStart.end() && end == nxt->second && fset.count(nxt->second)) {
            part += "    {s.lr = lr_saved; " + fnName(nxt->second) + "(s); return;}\n";
        }
        part += "}\n\n";
        if (part.size() >= kPartLimit) {
            part += "}  // namespace port_lifted\n";
            flushPart();
        }
    }
    if (!part.empty()) {
        part += "}  // namespace port_lifted\n";
        outParts.push_back({"lifted_p" + std::to_string(outParts.size()) + ".cpp", std::move(part)});
        part.clear();
    }

    outCpp += "void registerFunctions(Runtime& rt) {\n";
    for (const auto& nid : nids) {
        outCpp += "    rt.hle().registerNid(" + u64s(nid.first) + ", \"" + nid.second +
                  "\", Hle::handlerByName(\"" + nid.second + "\"));\n";
    }
    for (size_t i = 0; i < funcs.size(); i++) {
        if (bodyEnd(elf, funcs, i) <= funcs[i]) continue;  // data, not code
        outCpp += "    rt.registerFunction(" + u64s(funcs[i]) + ", &" + fnName(funcs[i]) + ");\n";
    }
    outCpp += "}\n";
    outCpp += "const uint64_t kEntry = " + u64s(elf.entryCode) + ";\n";
    outCpp += "}  // namespace port_lifted\n";
    return true;
}

}  // namespace port
