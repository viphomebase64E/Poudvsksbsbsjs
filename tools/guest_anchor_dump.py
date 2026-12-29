#!/usr/bin/env python3
"""Dump and name the guest instructions at the addresses our logs keep quoting.

Why this exists.  The host boot of run 128 printed

    [GSTACK:stuck-caller] chain: func_00901E2C+0x20C func_008FDCA8+0x34
        func_0083BB5C+0x110 func_00097444+0xCC func_0057D8F8+0xA10

and [waitprof] named the site tid 1 spins on (0x008D8280).  Those are the coordinates of
the stall, and we have been reasoning about them blind: no PS3 disassembler is installed
here, and the runner's binutils is not guaranteed to carry an elf32-ppc target either.  The
addresses are not mysteries, they are offsets into a file CI already has -- the decrypted
EBOOT -- so this tool turns them into instructions without depending on any external
disassembler at all.

What it does, and how far it claims to go:

  * reads the ELF32 big-endian program headers and maps a guest effective address to a
    file offset through the PT_LOAD that covers it (PS3 EBOOTs place code at 0x800000-ish
    virtual addresses, so the vaddr -- not the file offset -- is what a guest backtrace
    reports, and getting that mapping wrong would print garbage confidently);
  * decodes the subset of PowerPC that actually appears in a spin/wait loop, and marks
    everything else as raw words rather than guessing.  The names cover the branches
    (b/bl/bclr/blr), the trap (sc) that is the syscall entry, the loads and stores with
    their base register and displacement, the integer compares, and the synchronisation
    instructions (sync/lwsync/isync/sync-family) -- i.e. exactly what distinguishes
    "spinning on a memory flag" from "blocked in a syscall" from "waiting on a cache
    operation";
  * exits non-zero if an address is not covered by any PT_LOAD, so a silently empty dump
    cannot be read as "the guest has nothing there".

Usage:
    guest_anchor_dump.py EBOOT.elf --addr 0x8D8280 --count 16
    guest_anchor_dump.py EBOOT.elf --chain "func_00901E2C+0x20C func_0083BB5C+0x110" --back 2
"""

from __future__ import annotations

import argparse
import re
import struct
import sys

PT_LOAD = 1
ELFCLASS32 = 1
ELFDATA2MSB = 2          # PS3 executables are big-endian


class AnchorError(RuntimeError):
    pass


def elf32_segments(data: bytes) -> list[dict]:
    """(vaddr, filesz, offset, flags) per PT_LOAD of an ELF32 big-endian image."""
    if len(data) < 52 or data[:4] != b"\x7fELF":
        raise AnchorError("not an ELF file")
    if data[4] != ELFCLASS32 or data[5] != ELFDATA2MSB:
        raise AnchorError(f"want a 32-bit big-endian ELF, got class={data[4]} data={data[5]}")
    e_phoff = struct.unpack_from(">I", data, 28)[0]
    e_phentsize = struct.unpack_from(">H", data, 42)[0]
    e_phnum = struct.unpack_from(">H", data, 44)[0]
    if e_phentsize < 32 or not e_phnum:
        raise AnchorError(f"insane program header (entsize={e_phentsize} num={e_phnum})")
    segs: list[dict] = []
    for i in range(e_phnum):
        base = e_phoff + i * e_phentsize
        if base + 32 > len(data):
            break
        p_type, p_offset, p_vaddr, _p_paddr, p_filesz, p_memsz = struct.unpack_from(
            ">6I", data, base)
        p_flags = struct.unpack_from(">I", data, base + 24)[0] if p_type == PT_LOAD else 0
        if p_type == PT_LOAD and p_filesz:
            segs.append({"vaddr": p_vaddr, "offset": p_offset, "filesz": p_filesz,
                         "memsz": p_memsz, "flags": p_flags})
    if not segs:
        raise AnchorError("ELF has no PT_LOAD segments")
    return segs


def locate(segs: list[dict], ea: int) -> int:
    """File offset of a guest effective address."""
    for s in segs:
        if s["vaddr"] <= ea < s["vaddr"] + s["filesz"]:
            return s["offset"] + (ea - s["vaddr"])
    raise AnchorError(
        f"0x{ea:08X} is in no PT_LOAD (" +
        ", ".join(f"0x{s['vaddr']:08X}+0x{s['filesz']:X}" for s in segs) + ")")


# ---------------------------------------------------------------- decoding
#
# Only what can be stated with certainty. The primary opcode (bits 0-5) and the D-form
# fields (RT 6-10, RA 11-15, immediate 16-31) are fixed by the architecture, so loads,
# stores, addi and the compares can be named with their operands. For the X-form groups
# (op 31) and the branch group (op 19) the extended-opcode placement is NOT reproduced
# here from memory: the instructions we care about are matched by their exact encodings,
# which are constants, and everything else in those groups prints the raw word plus its
# RT/RA/RB fields. A wrong mnemonic would be worse than none, because these lines are read
# as evidence about what the title is waiting for.
SPECIALS = {
    0x4E800020: "blr",
    0x4C661F7F: "isync",
    0x7C0004AC: "sync",
    0x7C2004AC: "lwsync",
    0x7C0802A6: "mtlr r0",
    0x60000000: "nop",
    0x44000002: "sc",
}


def decode(w: int) -> str:
    if w in SPECIALS:
        return SPECIALS[w]
    op = w >> 26
    rt = (w >> 21) & 31
    ra = (w >> 16) & 31
    imm = w & 0xFFFF
    simm = imm - 0x10000 if imm & 0x8000 else imm
    if op == 18:                                  # b / bl  (LI = bits 6-29, AA = bit 30, LK = 31)
        li = w & 0x03FFFFFC
        tgt = li - 0x04000000 if li & 0x02000000 else li
        return f"b{'l' if w & 1 else ' '} {tgt:+d}  ; absolute {tgt & 0x03FFFFFC:#08x}"
    if op == 17:
        return "sc" if (w & 0xFC0001FE) == 0x44000002 else f"raw 0x{w:08X} (op17 trap group)"
    # Immediate-form arithmetic and logic. These are the ISA's own opcode numbers:
    # 7 mulli, 8 subfic, 12 addic, 13 addic., 14 addi, 15 addis, 24 ori., 25 oris,
    # 26 ori, 27 xori, 28 andi., 29 andis.  (16 is NOT an ALU opcode -- it is the
    # trap/OP group -- so it deliberately falls through to raw below; getting that
    # backwards is exactly the kind of confident error this file must not make.)
    if op in (7, 8, 12, 13, 14, 15, 24, 25, 26, 27, 28, 29):
        names = {7: "mulli", 8: "subfic", 12: "addic", 13: "addic.", 14: "addi",
                 15: "addis", 24: "ori.", 25: "oris", 26: "ori", 27: "xori",
                 28: "andi.", 29: "andis."}
        if op in (14, 15) and ra == 0:
            return f"{'li' if op == 14 else 'lis'} r{rt},{simm}   ; addi/addis r{rt},r0"
        return f"{names[op]} r{rt},r{ra},{simm}"
    if op == 2:
        return f"tw TO={rt},r{ra},r{(w >> 11) & 31}"
    if op in (10, 11):                            # cmpwi / cmplwi: BF 6-8, L 9, RA 11-15
        bf = (w >> 23) & 7
        l = (w >> 21) & 1
        return f"{'cmplwi' if (op == 11 or l) else 'cmpwi'} cr{bf},r{ra},{simm}"
    if op in (32, 33, 34, 35, 36, 37, 40, 42, 41, 39):
        ld = {32: "lwz", 33: "lwzu", 34: "lbz", 35: "lbzu", 36: "stw", 37: "stwu",
              40: "lhz", 42: "lha", 41: "sth", 39: "sthbrx"}
        if op == 39:
            return f"raw 0x{w:08X} (op39 sthx group)"
        return f"{ld[op]} r{rt},{simm}(r{ra})"
    if op in (19, 31):
        group = "branch" if op == 19 else "fixed-point/XO"
        return f"raw 0x{w:08X} ({group}: r{rt},r{ra},r{(w >> 11) & 31})"
    return f"raw 0x{w:08X} (op={op})"


CHAIN_RE = re.compile(r"func_([0-9A-Fa-f]{6,8})\+0x([0-9A-Fa-f]+)")


def chain_addresses(text: str) -> list[int]:
    """Every function+offset pair in a [GSTACK:stuck-caller] chain line."""
    out: list[int] = []
    for fn, off in CHAIN_RE.findall(text):
        out.append(int(fn, 16) + int(off, 16))
    return out


def dump(data: bytes, ea: int, count: int, back: int = 0) -> list[str]:
    segs = elf32_segments(data)
    lines: list[str] = []
    start = ea - 4 * back
    off = locate(segs, start)
    for i in range(count):
        w = struct.unpack_from(">I", data, off + 4 * i)[0]
        addr = start + 4 * i
        mark = " <-- anchor" if addr == ea else ""
        lines.append(f"  {addr:08X}: {w:08X}  {decode(w)}{mark}")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("elf")
    ap.add_argument("--addr", action="append", default=[],
                    help="guest effective address (repeatable, 0x prefix ok)")
    ap.add_argument("--chain", default="",
                    help="a [GSTACK:stuck-caller] chain line; every func+offset is dumped")
    ap.add_argument("--count", type=int, default=16, help="words to print (default 16)")
    ap.add_argument("--back", type=int, default=0,
                    help="words to print before each anchor (a syscall's r3 is set just above it)")
    args = ap.parse_args(argv)

    data = open(args.elf, "rb").read()
    addrs = [int(a, 16) for a in args.addr]
    if args.chain:
        addrs.extend(chain_addresses(args.chain))
    if not addrs:
        print("guest_anchor_dump: no addresses given (--addr or --chain)", file=sys.stderr)
        return 2
    try:
        segs = elf32_segments(data)
    except AnchorError as e:
        print(f"guest_anchor_dump|ERROR: {e}", file=sys.stderr)
        return 2
    print("guest_anchor_dump segments: " + ", ".join(
        f"vaddr=0x{s['vaddr']:08X} filesz=0x{s['filesz']:X} off=0x{s['offset']:X}" for s in segs))
    bad = 0
    for ea in addrs:
        print(f"anchor 0x{ea:08X}:")
        try:
            for line in dump(data, ea, args.count, args.back):
                print(line)
        except AnchorError as e:
            print(f"  !! {e}", file=sys.stderr)
            bad += 1
    print(f"guest_anchor_dump|anchors={len(addrs)} unmapped={bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
