"""D52: does freeing guest memory actually return the pages to the operating system?

The behavioural test for the overlay in tools/hle_overlays.py (D52_MEMORY_FILE_OVERLAYS).
Run: /tmp/cv/bin/python tools/test_d52_free_returns_memory.py
Skips on Windows, where nothing is reaped (the overlay's _WIN32 branch is a no-op).
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
RT = ROOT / ".scratch/rt"

# Manufactured allocations only -- no title code, no game data. The guest addresses come from
# the allocator itself, so nothing here depends on a PKG or a license.
C_SOURCE = r"""
/* D52: freed guest memory must not stay resident in the process.
 *
 * A title that churns its arena parks whole ranges on sys_memory's free list. They were
 * already committed, and before D52 nothing ever gave them back, so RSS kept climbing
 * (docs/run-logs/last_run_err-11.txt: VmHWM 743 -> 1452 MB on a 3 GB device) until the
 * low-memory killer took the process -- the crash reported as "Проверка файлов", with no
 * OOM print and no teardown in the log.
 *
 * This test drives the real sys_memory.c: allocate, fault the pages in for real, free, and
 * measure RSS again. With the overlay the resident set drops by roughly what was freed;
 * with SYS_MEM_FREE_DONTNEED=0 (the behaviour before D52) it does not drop. The two runs
 * are what make the change attributable. */
#include "../runtime/syscalls/sys_memory.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

uint8_t* vm_base;
uint32_t ppu_vm_size;
uint32_t ppu_hle_inject_base = 0x20000000u;
static lv2_syscall_table table;
static unsigned checks;
#define CHECK(x) do { ++checks; if (!(x)) { fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x); return 1; } } while (0)
#define MB (1024u*1024u)
#define OUT 0x10000u

static long rss_mb(void) {
    FILE* f = fopen("/proc/self/statm", "r");
    if (!f) return -1;
    long total = 0, resident = 0;
    if (fscanf(f, "%ld %ld", &total, &resident) != 2) resident = -1;
    fclose(f);
    return resident < 0 ? -1 : (resident * sysconf(_SC_PAGESIZE)) >> 20;
}

static uint32_t alloc(uint32_t size) {
    ppu_context c = {0};
    c.gpr[3] = size; c.gpr[4] = 0x100; c.gpr[5] = OUT;
    if (sys_memory_allocate(&c) != CELL_OK) return 0;
    uint8_t* p = vm_base + OUT;
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

static int release(uint32_t addr) {
    ppu_context c = {0};
    c.gpr[3] = addr;
    return (int)sys_memory_free(&c);
}

int main(void) {
    CHECK(vm_init() == CELL_OK);
    sys_memory_init(&table);

    /* Fill the default pool: 150 MB of the ~213 MB a fresh pool carries (the rest stays
     * free so the allocator never has to reach the overflow window). */
    uint32_t a = alloc(60 * MB), b = alloc(60 * MB), c = alloc(30 * MB);
    CHECK(a && b && c);

    /* Fault the pages in for real: without this the range is reserved but never resident,
     * and there is nothing for the reaper to give back. */
    memset(vm_to_host(a), 0xAB, 60 * MB);
    memset(vm_to_host(b), 0xCD, 60 * MB);
    memset(vm_to_host(c), 0xEF, 30 * MB);
    long resident = rss_mb();
    CHECK(resident > 150);   /* below that, the container did not give us pages to reap */

    CHECK(release(a) == CELL_OK);
    CHECK(release(b) == CELL_OK);
    CHECK(release(c) == CELL_OK);
    long after = rss_mb();
    long drop = resident - after;
    fprintf(stderr, "[d52] rss %ld MB touched -> %ld MB after free (drop %ld MB, want > %d)\n",
            resident, after, drop, (int)(getenv("D52_WANT_DROP_MB") ? atoi(getenv("D52_WANT_DROP_MB")) : 100));
    CHECK(drop > 100);       /* 150 MB freed; a reaped process keeps well under half of it */

    /* The ranges are still on the free list, so a re-allocation reuses them and the pages
     * come back as zeroes. The reaper must not have broken reuse. */
    uint32_t d = alloc(60 * MB);
    CHECK(d);
    uint8_t* p = vm_to_host(d);
    int nonzero = 0;
    for (unsigned i = 0; i < 60 * MB; i += 4096) if (p[i]) { nonzero = 1; break; }
    CHECK(!nonzero);         /* a reused block is cleared, whether or not it was reaped */
    fprintf(stderr, "[d52] reuse after reap ok (0x%08X)\n", d);
    printf("ok %d checks\n", checks);
    return 0;
}
"""


def main() -> int:
    if os.name == "nt":
        print("SKIP: D52 reaps on POSIX only (the overlay's _WIN32 branch is a no-op)")
        return 0
    if not RT.exists():
        print(f"SKIP: fork sources not extracted at {RT}")
        return 0
    sys.path.insert(0, str(HERE))
    import hle_overlays as H

    # The fork's own layout is what sys_memory.c's relative includes need
    # (../../include/ps3emu/log_first.h), so the overlay is applied to the tree the
    # APK build patches anyway, and the pristine file is restored afterwards.
    target = RT / "runtime/syscalls/sys_memory.c"
    pristine = target.read_bytes()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="ps3recomp-d52-"))
    # in the fork's tests/ dir, the way its own sys_memory test sits
    import hashlib
    cf = RT / "tests/test_d52_free_returns_memory.c"
    cf.parent.mkdir(parents=True, exist_ok=True)
    cf.write_text(C_SOURCE)
    exe = tmp / "fixture"
    try:
        target.write_bytes(pristine)
        # D52 chains on D48, so the build's order is replayed: FAILCLOSED14 (the
        # reservation window) first, then D52. The guarded applier refuses to patch a
        # file that is not at the hash its overlay expects, which is the check itself.
        d48 = [o for o in H.FAILCLOSED14_FILE_OVERLAYS if o.path.endswith("sys_memory.c")]
        d52 = H.D52_MEMORY_FILE_OVERLAYS[0]
        h = hashlib.sha256(pristine).hexdigest()
        if h == d48[0].base_sha256:          # the pristine fork file: replay the build's order
            H._apply_file_overlays(RT, d48)  # one call per group, as the build does
        elif h != d48[0].patched_sha256:
            print(f"SKIP: sys_memory.c is at an unexpected revision {h[:12]} "
                  f"(want {d48[0].base_sha256[:12]} or {d48[0].patched_sha256[:12]})")
            return 0
        H._apply_file_overlays(RT, H.D52_MEMORY_FILE_OVERLAYS)
        subprocess.run([os.environ.get("CC", "cc"),
                        "-std=gnu17", "-O1", "-UNDEBUG",
                        str(cf), str(target), "-pthread", "-o", str(exe)],
                       check=True, timeout=180)

        # 1. With the reaper (shipped): RSS must come back down after a free.
        on = subprocess.run([str(exe)], capture_output=True, text=True, timeout=180,
                            env={**os.environ, "D52_WANT_DROP_MB": "100"})
        print((on.stdout + on.stderr).strip())
        if on.returncode:
            print("FAIL: the D52 overlay did not return freed guest memory to the OS")
            return 1

        # 2. A/B: with SYS_MEM_FREE_DONTNEED=0 (the behaviour before D52) the drop must NOT
        #    happen -- otherwise the test above measured something other than this change.
        off = subprocess.run([str(exe)], capture_output=True, text=True, timeout=180,
                             env={**os.environ, "SYS_MEM_FREE_DONTNEED": "0"})
        if off.returncode == 0:
            print("FAIL: RSS drops with SYS_MEM_FREE_DONTNEED=0 too -- the test measures nothing")
            return 1
        print("A/B ok: without the reaper the freed pages stay resident (the pre-D52 behaviour)")

        # 3. The overlay's hashes must match the file as committed.
        # The chain contract: D52's base is exactly what FAILCLOSED14 (D48) leaves behind,
        # and the tree this ran against is the pristine fork file D48 starts from.
        import hashlib
        d48 = [o for o in H.FAILCLOSED14_FILE_OVERLAYS if o.path.endswith("sys_memory.c")][0]
        d52 = H.D52_MEMORY_FILE_OVERLAYS[0]
        assert hashlib.sha256(pristine).hexdigest() == d48.base_sha256, (
            "the tree's sys_memory.c is not the pristine fork file D48 starts from")
        assert d52.base_sha256 == d48.patched_sha256, "D52 does not chain on D48's output"
        assert hashlib.sha256(target.read_bytes()).hexdigest() == d52.patched_sha256, \
            "D52 patched hash drifted from the file"
    finally:
        target.write_bytes(pristine)
        cf.unlink(missing_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
    print("PASS: freed guest memory returns to the OS, reuse still works, hashes match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
