#!/usr/bin/env python3
"""Generates a synthetic PS3 PPU ELF64 (big-endian, PowerPC64) for host tests.

This is NOT game code. It is a small hand-assembled program used to test
ps3port (ELF analysis, PPC64 lifting, runtime execution, HLE, RSX) without any
game file.

Variants:
  normal        all instructions are supported by the lifter
  unsupported   one unsupported instruction (lswi) in `mix`, used to test traps
"""
import argparse
import struct

MASK64 = (1 << 64) - 1
IDENT = b"\x7fELF" + bytes([2, 2, 1, 0]) + b"\x00" * 8  # ELF64, big-endian, PPC64


def xform(xo, rt=0, ra=0, rb=0, rc=0):
    return (31 << 26) | (rt << 21) | (ra << 16) | (rb << 11) | (xo << 1) | rc


def dform(op, rt, ra, imm):
    return (op << 26) | (rt << 21) | (ra << 16) | (imm & 0xFFFF)


def md_form(xo3, ra, rs, sh, m):
    # Validated against Capstone: md_sh = bit30<<5 | bits16-20, md_mb = bit26<<5 | bits21-25.
    w = (30 << 26) | (rs << 21) | (ra << 16)
    w |= ((sh & 31) << 11) | ((sh >> 5) << 1)
    w |= ((m & 31) << 6) | (((m >> 5) & 1) << 5)
    return w | (xo3 << 2)


def addi(rt, ra, imm):
    return dform(14, rt, ra, imm)


def addis(rt, ra, imm):
    return dform(15, rt, ra, imm)


def mulli(rt, ra, imm):
    return dform(7, rt, ra, imm)


def ori(ra, rs, ui):
    return dform(24, rs, ra, ui)


def stw(rs, ra, d):
    return dform(36, rs, ra, d)


def stb(rs, ra, d):
    return dform(38, rs, ra, d)


def lbz(rt, ra, d):
    return dform(34, rt, ra, d)


def lwz(rt, ra, d):
    return dform(32, rt, ra, d)


def lfs(frt, ra, d):
    return dform(48, frt, ra, d)


def stfs(frs, ra, d):
    return dform(52, frs, ra, d)


def lfd(frt, ra, d):
    return dform(50, frt, ra, d)


def stfd(frs, ra, d):
    return dform(54, frs, ra, d)


def or_(ra, rs, rb):
    return xform(444, rt=rs, ra=ra, rb=rb)


def add(rt, ra, rb):
    return xform(266, rt=rt, ra=ra, rb=rb)


def subf(rt, ra, rb):
    return xform(40, rt=rt, ra=ra, rb=rb)


def extsb(ra, rs):
    return xform(954, rt=rs, ra=ra)


def slw(ra, rs, rb):
    return xform(24, rt=rs, ra=ra, rb=rb)


def srawi(ra, rs, sh):
    return xform(824, rt=rs, ra=ra, rb=sh)


def addze(rt, ra):
    return xform(202, rt=rt, ra=ra, rb=0)


def rlwinm(ra, rs, sh, mb, me):
    return (21 << 26) | (rs << 21) | (ra << 16) | (sh << 11) | (mb << 6) | (me << 1)


def rldicr(ra, rs, sh, me):
    return md_form(1, ra, rs, sh, me)


def rldicl(ra, rs, sh, mb):
    return md_form(0, ra, rs, sh, mb)


def sradi(ra, rs, sh):
    return (31 << 26) | (rs << 21) | (ra << 16) | ((sh & 31) << 11) | (413 << 1) | ((sh >> 5) << 1)


def cmpw(ra, rb, crf=0):
    return (31 << 26) | (crf << 23) | (ra << 16) | (rb << 11) | (0 << 1)


def mtspr(spr, rs):
    return (31 << 26) | (rs << 21) | ((spr & 31) << 16) | ((spr >> 5) << 11) | (467 << 1)


def mfspr(rt, spr):
    return (31 << 26) | (rt << 21) | ((spr & 31) << 16) | ((spr >> 5) << 11) | (339 << 1)


def mtcrf(crm, rs):
    return (31 << 26) | (rs << 21) | (crm << 12) | (144 << 1)


def mfcr(rt):
    return (31 << 26) | (rt << 21) | (19 << 1)


def mcrf(crfD, crfS):
    return (19 << 26) | (crfD << 23) | (crfS << 18)


def crxor(bt, ba, bb):
    return (19 << 26) | (bt << 21) | (ba << 16) | (bb << 11) | (193 << 1)


def bclr(bo, bi, lk=0):
    return (19 << 26) | (bo << 21) | (bi << 16) | (16 << 1) | lk


def bcctr(bo, bi, lk=0):
    return (19 << 26) | (bo << 21) | (bi << 16) | (528 << 1) | lk


def sc():
    return 0x44000002


def ld(rt, ra, d):
    return (58 << 26) | (rt << 21) | (ra << 16) | (d & 0xFFFC)


def std(rs, ra, d):
    return (62 << 26) | (rs << 21) | (ra << 16) | (d & 0xFFFC)


# ---- FPU (single: op 59, double: op 63) -----------------------------------


def fadd(frd, fra, frb):
    return (63 << 26) | (frd << 21) | (fra << 16) | (frb << 11) | (21 << 1)


def fsub(frd, fra, frb):
    return (63 << 26) | (frd << 21) | (fra << 16) | (frb << 11) | (20 << 1)


def fmul(frd, fra, frc):
    # fmul frD, frA, frC: frC is in bits 21..25 (MSB order)
    return (63 << 26) | (frd << 21) | (fra << 16) | (frc << 6) | (25 << 1)


def fmadd(frd, fra, frc, frb):
    # fmadd frD, frA, frC, frB
    return (63 << 26) | (frd << 21) | (fra << 16) | (frb << 11) | (frc << 6) | (29 << 1)


def fctiwz(frd, frb):
    return (63 << 26) | (frd << 21) | (frb << 11) | (15 << 1)


def fcmpu(crf, fra, frb):
    return (63 << 26) | ((crf & 7) << 23) | (fra << 16) | (frb << 11) | (0 << 1)


# ---- AltiVec / VMX (op 4, op 31) ------------------------------------------


def vxform(vd, va, vb, xo):
    return (4 << 26) | (vd << 21) | (va << 16) | (vb << 11) | xo


def lvx(vd, ra, rb):
    return xform(103, rt=vd, ra=ra, rb=rb)


def stvx(vs, ra, rb):
    return xform(231, rt=vs, ra=ra, rb=rb)


def vaddubm(vd, va, vb):
    return vxform(vd, va, vb, 0)


def vxor(vd, va, vb):
    return vxform(vd, va, vb, 1220)


def vspltisb(vd, imm):
    # SIMM is in bits 11..15 (MSB order)
    return (4 << 26) | (vd << 21) | ((imm & 31) << 16) | 780


def vperm(vd, va, vb, vc):
    return (4 << 26) | (vd << 21) | (va << 16) | (vb << 11) | (vc << 6) | 43


# ---- Atomic / unsupported -------------------------------------------------


def lwarx(rt, ra, rb):
    return xform(20, rt=rt, ra=ra, rb=rb)


def stwcx_(rs, ra, rb):
    return xform(150, rt=rs, ra=ra, rb=rb, rc=1)


def lswi(rt, ra, nb):
    return xform(597, rt=rt, ra=ra, rb=nb)


def rotl64(v, n):
    n &= 63
    return ((v << n) | (v >> (64 - n))) & MASK64 if n else v & MASK64


def mask64(mb, me):
    m = 0
    if mb <= me:
        for i in range(mb, me + 1):
            m |= 1 << (63 - i)
    else:
        for i in range(mb, 64):
            m |= 1 << (63 - i)
        for i in range(0, me + 1):
            m |= 1 << (63 - i)
    return m


def mix_ref(x):
    """Reference semantics of the fixture's mix(): sldi, rldicl, subf."""
    r3 = (x << 2) & MASK64
    r5 = rotl64(r3, 4) & mask64(28, 63)
    return (r3 - r5) & MASK64


class Asm:
    def __init__(self, base):
        self.base = base
        self.items = []
        self.labels = {}

    def label(self, name):
        self.labels[name] = len(self.items)

    def emit(self, word):
        self.items.append(("w", word))

    def emit_all(self, words):
        for w in words:
            self.emit(w)

    def b(self, target, lk=0):
        self.items.append(("b", target, {"lk": lk}))

    def bc(self, bo, bi, target):
        self.items.append(("bc", target, {"bo": bo, "bi": bi}))

    def link(self):
        words = []
        for i, it in enumerate(self.items):
            if it[0] == "w":
                words.append(it[1] & 0xFFFFFFFF)
                continue
            kind, target, kw = it
            disp = self.base + 4 * self.labels[target] - (self.base + 4 * i)
            if kind == "b":
                assert -0x2000000 <= disp < 0x2000000, f"b out of range: {target} {disp}"
                words.append(((18 << 26) | (disp & 0x03FFFFFC) | kw["lk"]) & 0xFFFFFFFF)
            elif kind == "bc":
                assert -0x8000 <= disp < 0x8000, f"bc out of range: {target} {disp}"
                words.append(((16 << 26) | (kw["bo"] << 21) | (kw["bi"] << 16) | (disp & 0xFFFC)) & 0xFFFFFFFF)
            else:
                raise ValueError(kind)
        return words


TEXT_BASE = 0x10000
DATA_BASE = 0x20000
DATA_SIZE = 0x100

# Data layout (offsets from DATA_BASE)
D_SUM = 0x00
D_DBL = 0x08
D_BYTE = 0x10
D_EXTSB = 0x18
D_MULLI = 0x20
D_MIX = 0x28
D_1_5 = 0x30
D_2_25 = 0x38
D_FMUL = 0x40
D_FMADD = 0x48
D_FCTIWZ = 0x50
D_STFS = 0x58
D_VADD = 0x60
D_VXOR = 0x70
D_VECA = 0x80
D_VECB = 0x90
D_PTRFN = 0xA0
D_PTRRES = 0xA8
D_PADDATA = 0xB0
D_ATOMIC = 0xC8
D_MFCR = 0xD0
D_PADRET = 0xD8
D_FPUCR = 0xE0

NID_GCM_INIT = 0x70000001
NID_GCM_CLEAR_COLOR = 0x70000002
NID_GCM_CLEAR_SURFACE = 0x70000003
NID_GCM_FLIP = 0x70000004
NID_PAD_INIT = 0x70000099   # mapped through tests/nids.txt (data-driven NID table)
NID_PAD_GETDATA = 0x70000007

CLEAR_COLOR = 0x11223344


def load_u32(rt, value):
    """addis + ori: loads a 32-bit constant."""
    return [addis(rt, 0, (value >> 16) & 0xFFFF), ori(rt, rt, value & 0xFFFF)]


def scalar_tests(a):
    a.label("_start")
    a.emit(addi(3, 0, 10))            # r3 = 10
    a.b("sum_to", lk=1)               # r3 = 55
    a.emit(addis(4, 0, 2))            # r4 = 0x20000 (data base)
    a.emit(stw(3, 4, D_SUM))          # [0x20000] = 55
    a.emit(addis(8, 0, 1))            # r8 = 0x10000
    a.emit(ori(8, 8, 0x01B8))         # r8 = 0x101B4 (double_it)
    a.emit(mtspr(9, 8))               # ctr = r8 (mtctr)
    a.emit(addi(3, 0, 5))             # r3 = 5
    a.emit(bcctr(20, 0, lk=1))        # bctrl: r3 = double_it(5) = 10
    a.emit(add(6, 3, 3))              # r6 = 20
    a.emit(stw(6, 4, D_DBL))          # [0x20008] = 20
    a.emit(addi(6, 0, 0x90))
    a.emit(stb(6, 4, D_BYTE))         # byte [0x20010] = 0x90
    a.emit(lbz(7, 4, D_BYTE))         # r7 = 0x90
    a.emit(extsb(7, 7))               # r7 = -112
    a.emit(std(7, 4, D_EXTSB))        # [0x20018] = -112
    a.b("sum_to", lk=1)               # r3 = sum_to(10) = 55
    a.emit(mulli(5, 3, 3))            # r5 = 165
    a.emit(stw(5, 4, D_MULLI))        # [0x20020] = 165
    a.emit(addi(3, 0, 165))
    a.b("mix", lk=1)                  # r3 = mix(165)
    a.emit(std(3, 4, D_MIX))          # [0x20028] = mix(165)


def fpu_tests(a):
    a.emit(lfd(1, 4, D_1_5))          # f1 = 1.5
    a.emit(lfd(2, 4, D_2_25))         # f2 = 2.25
    a.emit(fmul(3, 1, 2))             # f3 = 3.375
    a.emit(stfd(3, 4, D_FMUL))
    a.emit(fmadd(4, 1, 2, 1))         # f4 = 1.5 * 2.25 + 1.5 = 4.875
    a.emit(stfd(4, 4, D_FMADD))
    a.emit(fadd(5, 1, 2))             # f5 = 3.75
    a.emit(fctiwz(6, 5))              # f6 = int32(3.75) = 3
    a.emit(stfd(6, 4, D_FCTIWZ))
    a.emit(stfs(1, 4, D_STFS))        # single 1.5 = 0x3FC00000
    a.emit(fsub(7, 2, 1))             # f7 = 0.75
    a.emit(fcmpu(1, 1, 2))            # cr1: 1.5 < 2.25 -> LT
    a.emit(mfcr(8))
    a.emit(rlwinm(9, 8, 5, 31, 31))   # CR1[LT] (CR bit 3) -> bit 0
    a.emit(stw(9, 4, D_FPUCR))


def vmx_tests(a):
    a.emit(addi(9, 4, D_VECA))
    a.emit(addi(10, 4, D_VECB))
    a.emit(lvx(1, 0, 9))              # v1 = bytes 00..0F
    a.emit(lvx(2, 0, 10))             # v2 = bytes 10..1F
    a.emit(vaddubm(3, 1, 2))
    a.emit(addi(11, 4, D_VADD))
    a.emit(stvx(3, 0, 11))
    a.emit(vspltisb(4, 3))
    a.emit(vxor(5, 1, 4))
    a.emit(addi(11, 4, D_VXOR))
    a.emit(stvx(5, 0, 11))


def atomic_tests(a):
    a.emit(addi(11, 4, D_ATOMIC))
    a.emit(lwarx(7, 0, 11))
    a.emit(addi(7, 7, 0x38))
    a.emit(stwcx_(7, 0, 11))
    a.emit(mfcr(8))
    a.emit(rlwinm(9, 8, 3, 31, 31))   # CR0[EQ] (CR bit 2) -> bit 0
    a.emit(stw(9, 4, D_MFCR))


def pointer_dispatch_test(a):
    a.emit(addi(9, 4, D_PTRFN))
    a.emit(lwz(8, 9, 0))              # r8 = function pointer from .data
    a.emit(mtspr(9, 8))               # ctr = r8
    a.emit(addi(3, 0, 5))
    a.emit(bcctr(20, 0, lk=1))        # bctrl: r3 = ptr_fn(5) = 12
    a.emit(stw(3, 4, D_PTRRES))


def hle_rsx_tests(a):
    # cellGcmInit(bodySize=0x100000, cmdSize=0x10000, io=0x21000)
    a.emit(addis(3, 0, 0x10))
    a.emit(addis(5, 0, 2))
    a.emit(ori(5, 5, 0x1000))
    a.emit_all(load_u32(11, NID_GCM_INIT))
    a.emit(sc())
    a.emit(addis(4, 0, 2))            # restore r4 = data base
    # cellGcmSetClearColor(ctxt=0, 0x11223344)
    a.emit(addi(3, 0, 0))
    a.emit_all(load_u32(4, CLEAR_COLOR))
    a.emit_all(load_u32(11, NID_GCM_CLEAR_COLOR))
    a.emit(sc())
    # cellGcmSetClearSurface(ctxt=0, 1)
    a.emit(addi(3, 0, 0))
    a.emit(addi(4, 0, 1))
    a.emit_all(load_u32(11, NID_GCM_CLEAR_SURFACE))
    a.emit(sc())
    # cellGcmSetFlip(ctxt=0, id=0)
    a.emit(addi(3, 0, 0))
    a.emit(addi(4, 0, 0))
    a.emit_all(load_u32(11, NID_GCM_FLIP))
    a.emit(sc())
    a.emit(addis(4, 0, 2))            # restore r4 = data base
    # cellPadInit(1)
    a.emit(addi(3, 0, 1))
    a.emit_all(load_u32(11, NID_PAD_INIT))
    a.emit(sc())
    # cellPadGetData(0, &padData)
    a.emit(addi(3, 0, 0))
    a.emit(addi(6, 4, D_PADDATA))
    a.emit(or_(4, 6, 6))
    a.emit_all(load_u32(11, NID_PAD_GETDATA))
    a.emit(sc())
    a.emit(addis(4, 0, 2))            # restore r4 = data base
    a.emit(stw(3, 4, D_PADRET))


def build_program(variant):
    a = Asm(TEXT_BASE)
    scalar_tests(a)
    fpu_tests(a)
    vmx_tests(a)
    atomic_tests(a)
    pointer_dispatch_test(a)
    hle_rsx_tests(a)
    a.emit(addi(11, 0, 0x101))        # syscall halt
    a.emit(addi(3, 0, 0))             # exit code 0
    a.emit(sc())
    a.b("_start")                     # never reached; keeps the tail non-empty

    # ---- sum_to(r3 = n) -> r3 = 1 + 2 + ... + n ----------------------------
    a.label("sum_to")
    a.emit(addi(5, 0, 0))             # sum = 0
    a.emit(addi(6, 0, 1))             # i = 1
    a.label("loop")
    a.emit(cmpw(6, 3))                # cr0 = compare(r6, r3)
    a.bc(12, 1, "done")               # bgt (CR0[GT] = bit 1)
    a.emit(add(5, 5, 6))              # sum += i
    a.emit(addi(6, 6, 1))             # i += 1
    a.b("loop")
    a.label("done")
    a.emit(or_(3, 5, 5))              # r3 = sum
    a.emit(bclr(20, 0))               # blr

    # ---- double_it(r3 = x) -> r3 = 2x -------------------------------------
    a.label("double_it")
    a.emit(add(3, 3, 3))
    a.emit(bclr(20, 0))

    # ---- mix(r3 = x) -> r3 = (x << 2) - ((x << 2) rotl 4, bits 28..63) -----
    a.label("mix")
    if variant == "unsupported":
        a.emit(lswi(3, 4, 8))         # intentionally unsupported in the lifter
    else:
        a.emit(rldicr(3, 3, 2, 61))   # sldi r3, r3, 2
    a.emit(rldicl(5, 3, 4, 28))       # r5 = rotl64(r3, 4) & mask(28..63)
    a.emit(subf(3, 5, 3))             # r3 = r3 - r5
    a.emit(bclr(20, 0))

    # ---- ptr_fn(r3 = x) -> r3 = x + 7; reached only through a data pointer -
    a.label("ptr_fn")
    a.emit(addi(3, 3, 7))
    a.emit(bclr(20, 0))

    words = a.link()
    assert 4 * a.labels["sum_to"] == 0x194, f"layout changed: sum_to at {hex(4 * a.labels['sum_to'])}"
    assert 4 * a.labels["double_it"] == 0x1B8, f"layout changed: double_it at {hex(4 * a.labels['double_it'])}"
    ptr_fn_addr = TEXT_BASE + 4 * a.labels["ptr_fn"]
    return words, a.labels, ptr_fn_addr


def build_elf(words, symbols, data_init):
    text = b"".join(struct.pack(">I", w) for w in words)
    data_size = DATA_SIZE

    strtab = bytearray(b"\x00")
    symtab = bytearray(struct.pack(">IBBHQQ", 0, 0, 0, 0, 0, 0))
    for name, value, size in symbols:
        off = len(strtab)
        strtab += name.encode() + b"\x00"
        symtab += struct.pack(">IBBHQQ", off, (1 << 4) | 2, 0, 1, value, size)  # GLOBAL FUNC in .text

    shstr = bytearray(b"\x00")

    def add_name(n):
        o = len(shstr)
        shstr.extend(n.encode() + b"\x00")
        return o

    n_text = add_name(".text")
    n_data = add_name(".data")
    n_sym = add_name(".symtab")
    n_str = add_name(".strtab")
    n_shstr = add_name(".shstrtab")

    buf = bytearray(b"\x00" * 0x1000)
    text_off = len(buf)
    buf += text
    while len(buf) % 0x1000:
        buf.append(0)
    data_off = len(buf)
    data = bytearray(b"\x00" * data_size)
    for off, blob in data_init:
        data[off:off + len(blob)] = blob
    buf += data
    while len(buf) % 8:
        buf.append(0)
    str_off = len(buf)
    buf += strtab
    while len(buf) % 8:
        buf.append(0)
    sym_off = len(buf)
    buf += symtab
    while len(buf) % 8:
        buf.append(0)
    shstr_off = len(buf)
    buf += shstr
    while len(buf) % 8:
        buf.append(0)
    shoff = len(buf)

    sections = [
        (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        (n_text, 1, 0x6, TEXT_BASE, text_off, len(text), 0, 0, 4, 0),
        (n_data, 1, 0x3, DATA_BASE, data_off, data_size, 0, 0, 16, 0),
        (n_sym, 2, 0, 0, sym_off, len(symtab), 4, 1, 8, 24),
        (n_str, 3, 0, 0, str_off, len(strtab), 0, 0, 1, 0),
        (n_shstr, 3, 0, 0, shstr_off, len(shstr), 0, 0, 1, 0),
    ]
    for s in sections:
        buf += struct.pack(">IIQQQQIIQQ", *s)

    phoff = 64
    ehdr = struct.pack(">16sHHIQQQIHHHHHH", IDENT, 2, 21, 1, TEXT_BASE, phoff, shoff, 0, 64, 56, 2, 64,
                       len(sections), 5)
    ph1 = struct.pack(">IIQQQQQQ", 1, 5, text_off, TEXT_BASE, TEXT_BASE, len(text), len(text), 0x1000)
    ph2 = struct.pack(">IIQQQQQQ", 1, 6, data_off, DATA_BASE, DATA_BASE, data_size, data_size, 0x1000)
    head = ehdr + ph1 + ph2
    buf[0:len(head)] = head
    return bytes(buf)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output")
    ap.add_argument("--variant", choices=["normal", "unsupported"], default="normal")
    args = ap.parse_args()

    words, labels, ptr_fn_addr = build_program(args.variant)
    symbols = [
        ("_start", TEXT_BASE + 4 * labels["_start"], 0),
        ("sum_to", TEXT_BASE + 4 * labels["sum_to"], 0),
        ("double_it", TEXT_BASE + 4 * labels["double_it"], 0),
        ("mix", TEXT_BASE + 4 * labels["mix"], 0),
    ]
    data_init = [
        (D_1_5, struct.pack(">d", 1.5)),
        (D_2_25, struct.pack(">d", 2.25)),
        (D_VECA, bytes(range(0, 16))),
        (D_VECB, bytes(range(16, 32))),
        (D_PTRFN, struct.pack(">I", ptr_fn_addr)),
    ]
    with open(args.output, "wb") as f:
        f.write(build_elf(words, symbols, data_init))

    mix_val = mix_ref(165)
    print(f"fixture: {args.output} variant={args.variant} text_words={len(words)} mix(165)=0x{mix_val:016X} "
          f"ptr_fn=0x{ptr_fn_addr:08X}")
    print("expect: 0x20040=0x%016X 0x20048=0x%016X 0x20050=0x%016X 0x20058=0x%016X" %
          (struct.unpack(">Q", struct.pack(">d", 3.375))[0],
           struct.unpack(">Q", struct.pack(">d", 4.875))[0],
           3,
           struct.unpack(">Q", b"\x3F\xC0\x00\x00\x00\x00\x00\x00")[0]))


if __name__ == "__main__":
    main()
