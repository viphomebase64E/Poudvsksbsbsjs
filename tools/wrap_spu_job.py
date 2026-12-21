#!/usr/bin/env python3
"""Wrap a raw SPURS job binary (SPU_DUMP_MISS output) as a minimal EM_SPU ELF.

SPURS job binaries are raw code+data blobs the title loads from its own data
files (runtime/spu/spu_workload.c, the SPU_DUMP_MISS block): unlike sys_spu_image
programs they are NOT embedded ELFs in the EBOOT, so tools/extract_spu_images.py
cannot find them and the runtime's dump is the only place the bytes exist.

jm2 loads the blob at LS 0 (PIC, "binary at LS 0" in runtime/spu/spurs_job.c)
and enters its CRT at LS 0, so this wrapper:

  * carries the blob verbatim as one executable PT_LOAD at LS 0,
  * sets e_entry = 0 (the job CRT),
  * leaves the blob bytes exactly as the title submits them.

The generated registration (tools/build_spu_workloads.py) keys the dispatch
registry by the TEXT-segment fingerprint as well as the whole-image one; the
text fingerprint of this wrapper equals fnv1a64 of the raw blob -- exactly the
fingerprint spu_workload_dispatch_job computes over the bytes the game hands
in -- so the job's dispatch HITs against the lifted CRT after a rebuild.

usage: wrap_spu_job.py <spujob_FP_SIZE.bin> <out.elf>
"""
import os
import struct
import sys


def main() -> int:
    if len(sys.argv) != 3:
        sys.exit("usage: wrap_spu_job.py <spujob_FP_SIZE.bin> <out.elf>")
    src, dst = sys.argv[1], sys.argv[2]
    blob = open(src, "rb").read()
    if not blob:
        sys.exit(f"{src}: empty blob")
    if len(blob) % 4:
        blob += b"\x00" * (4 - len(blob) % 4)  # exec segment filesz must be 4-aligned
    if len(blob) > 0x40000:
        sys.exit(f"{src}: {len(blob)} bytes exceeds SPU local store (256 KB)")

    ehsize, phes, phnum = 52, 32, 1
    phoff = ehsize
    off = phoff + phes * phnum  # 84: right after the program header table

    ident = b"\x7fELF" + bytes([1, 2, 1]) + b"\x00" * 9  # ELF32, MSB, version 1
    hdr = struct.pack(">16sHHIIIIIHHHHHH", ident,
                      2,      # e_type: ET_EXEC (validate_spu_elf accepts 2 or 3)
                      23,     # e_machine: EM_SPU
                      1,      # e_version
                      0,      # e_entry: LS 0 = the job CRT (spurs_job.c)
                      phoff, 0, 0,
                      ehsize, phes, phnum,
                      0, 0, 0)  # no section headers
    # PT_LOAD (1) R+X (5) at LS 0, file offset 84.
    phdr = struct.pack(">IIIIIIII", 1, off, 0, 0, len(blob), len(blob), 5, 4)

    with open(dst, "wb") as f:
        f.write(hdr + phdr + blob)
    print(f"[wrap_spu_job] {os.path.basename(src)}: {len(blob)} bytes -> {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
