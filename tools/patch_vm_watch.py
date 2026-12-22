#!/usr/bin/env python3
"""Patch ps3recomp-runtime's vm_commit_reserved POSIX stub (runtime/platform/vm_watch.c).

ROOT CAUSE (Contrast boot crash, gdb core backtrace):
    #0  __memcpy_evex_unaligned_erms
    #1  memcpy (__src=0x7f39d0000000, __len=48)
    #2  mfc_do_transfer_full (spu_dma.h:860)   <- memcpy(ls_ptr, ea_ptr, size)

mfc_ea_range_committed (spu_dma.h) demand-commits a DMA's first-touch 64K page
via vm_commit_reserved before the transfer.  On non-console POSIX that function
is the stub

    int vm_commit_reserved(void* p, uint64_t n) { (void)p; (void)n; return 1; }

("POSIX guest memory is mapped read-write up front; nothing to commit") -- it
reports success for EVERY page, so the committed-page bitmap is seeded for
pages that are still PROT_NONE/MEM_FREE, and the transfer memcpy's straight
into unmapped memory: a host SIGSEGV instead of a failed guest DMA.

The guest VM is NOT mapped up front on Linux: the win32_compat VirtualAlloc
shim reserves with PROT_NONE and only mprotects committed regions RW
(VirtualQuery reports those as MEM_RESERVE / MEM_COMMIT respectively), so a
garbage SPU DMA EA (e.g. Contrast's task with an unfilled argument block,
EA 0xFFFFFFE0 / 0) reaches the stub and lies.

This patch replaces the stub with the same semantics the Windows and
PS3RECOMP_HOST_CONSOLE implementations already implement: walk the range with
VirtualQuery, commit reserved pages with VirtualAlloc(MEM_COMMIT), and REFUSE
free / no-access pages so the caller (mfc_ea_range_committed) turns the DMA
into a skipped, logged failure -- "EA not committed -- bad/garbage DMA target"
-- exactly like the existing past-4GB rejection.  Legit first-touch DMAs keep
working (that is what the demand-commit path is for).

Usage:  python3 tools/patch_vm_watch.py <path-to-ps3recomp-runtime>
Idempotent; fails loudly if the expected source text is not found.
"""
import sys
from pathlib import Path

STUB = (
    "/* POSIX guest memory is mapped read-write up front; nothing to commit. */\n"
    "int vm_commit_reserved(void* p, uint64_t n) { (void)p; (void)n; return 1; }"
)

FIXED = """\
#include "win32_compat.h"   /* VirtualQuery/VirtualAlloc shims: win32_compat.c is
                            * linked on every POSIX host (see its header). */
/* POSIX guest memory is NOT wholly mapped up front here: the win32_compat
 * VirtualAlloc shim reserves with PROT_NONE and only mprotects committed
 * regions RW.  A DMA whose pages are still reserved/free used to fall through
 * the stub below, which reported success for every page -- the committed-page
 * bitmap in spu_dma.h then vouched for memory that faults, and the transfer
 * segfaulted the host (Contrast: memcpy(vm_base + garbage_ea) SIGSEGV in
 * mfc_do_transfer_full).  Implement the same walk the Windows and
 * PS3RECOMP_HOST_CONSOLE versions do: commit reserved pages, refuse free /
 * no-access ones so the caller skips the DMA as a failed guest transfer. */
int vm_commit_reserved(void* p, uint64_t n)
{
    uint8_t* a = (uint8_t*)p;
    uint8_t* const end = a + n;
    while (a < end) {
        MEMORY_BASIC_INFORMATION mi;
        if (!VirtualQuery(a, &mi, sizeof mi)) return 0;
        uint8_t* r_end = (uint8_t*)mi.BaseAddress + mi.RegionSize;
        if (r_end > end) r_end = end;
        if (mi.State == MEM_FREE) return 0;
        if (mi.State == MEM_RESERVE) {
            /* Only a reserved (PROT_NONE) page is committed -- and the guard
             * below must look at the NEW state, not the pre-commit snapshot,
             * or every reservation is refused after being committed. */
            if (!VirtualAlloc(a, (SIZE_T)(r_end - a), MEM_COMMIT, PAGE_READWRITE)) return 0;
        } else if (mi.Protect & (PAGE_NOACCESS | PAGE_GUARD)) {
            return 0;
        }
        a = r_end;
    }
    return 1;
}"""


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    root = Path(sys.argv[1])
    path = root / "runtime/platform/vm_watch.c"
    text = path.read_text(encoding="utf-8")
    if FIXED in text:
        print(f"[patch_vm_watch] already patched: {path}")
        return 0
    if text.count(STUB) != 1:
        print(f"[patch_vm_watch] FAIL: expected stub exactly once in {path}, "
              f"found {text.count(STUB)}")
        return 1
    path.write_text(text.replace(STUB, FIXED, 1), encoding="utf-8")
    print(f"[patch_vm_watch] patched vm_commit_reserved (POSIX) in {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
