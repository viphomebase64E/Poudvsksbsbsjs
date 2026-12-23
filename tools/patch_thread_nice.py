#!/usr/bin/env python3
"""Lower the guest thread priorities so the frame clock cannot be starved.

Why: the port's frame-clock thread (android/native/main.cpp: frame_clock) is
the guest's metronome -- the GCM FIFO drain inside it writes the RSX fence
labels the title blocks on every render pass.  Measured on CI, the same binary
alternates between a 62 Hz loop (game 35.5 fps) and a 9.3 Hz loop (game
4.1 fps) purely on how the scheduler shares the runner's cores among the
guest's ~15 poll threads.  Dropping every guest thread a step below the
runtime's own threads (the clock, the RSX, the audio mixer) makes the
metronome win those contention races without needing privileges.

The hook lives in include/ps3emu/thread_name.h: ps3_thread_name() is the one
call every guest thread entry makes (ppu_host_thread_proc, the SPU workers,
the fios threads name themselves through it), and its POSIX form is a no-op
with a free slot for this.

Idempotent: prints FIXED when already applied.  Pure text surgery, failclosed
-- if the expected upstream text is not found, the script exits nonzero so the
workflow step fails instead of silently shipping a runtime without the patch.

Usage: python3 tools/patch_thread_nice.py <runtime-sdk-root>
"""

from __future__ import annotations

import pathlib
import sys

TARGET = pathlib.Path("include/ps3emu/thread_name.h")

OLD_POSIX = """#else
static inline void ps3_thread_name(const char* fmt, ...) { (void)fmt; }
#endif
"""

NEW_POSIX = """#else
/* D42: named threads are the guest's own -- PPU threads, SPU workers, fios.
 * Drop them a step below the runtime's unnamed threads (the frame clock, the
 * RSX drain, the mixer): the clock's loop is the guest's metronome (its FIFO
 * drain writes the fence labels every render pass blocks on), and on a small
 * runner the guest's ~15 poll threads otherwise starve it -- measured 9.3 Hz
 * vs 62 Hz loop rate, 4.1 vs 35.5 fps, same binary.  setpriority needs no
 * privileges when the value is a NICE INCREASE.  gettid() is Linux; the
 * generic syscall is the one spelling that works before glibc exported it. */
#include <sys/resource.h>
#ifdef __linux__
#include <unistd.h>
#include <sys/syscall.h>
#define PS3_THREAD_TID_SELF() ((int)syscall(SYS_gettid))
#elif defined(__APPLE__)
#include <unistd.h>
#define PS3_THREAD_TID_SELF() ((int)getpid())
#else
#define PS3_THREAD_TID_SELF() 0
#endif
static inline void ps3_thread_name(const char* fmt, ...)
{
    (void)fmt;
    setpriority(PRIO_PROCESS, (id_t)PS3_THREAD_TID_SELF(), 10);
}
#endif
"""

OLD_WIN_DESC = """    if (!set_desc) return;
    char s[64];"""
NEW_WIN_DESC = """    /* D42: see the POSIX side -- the guest's threads yield CPU to the frame
     * clock (its FIFO drain paces every render pass). */
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
    if (!set_desc) return;
    char s[64];"""


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    root = pathlib.Path(sys.argv[1])
    path = root / TARGET
    if not path.exists():
        print(f"patch_thread_nice: FAIL: {path} does not exist")
        return 1
    text = path.read_text(encoding="utf-8")

    if "PS3_THREAD_TID_SELF" in text:
        print("patch_thread_nice: FIXED in text")
        return 0

    changes = 0
    if text.count(OLD_POSIX) == 1:
        text = text.replace(OLD_POSIX, NEW_POSIX, 1)
        changes += 1
    elif NEW_POSIX.splitlines()[2] not in text:
        print("patch_thread_nice: FAIL: POSIX ps3_thread_name stub not found verbatim")
        return 1

    if text.count(OLD_WIN_DESC) == 1:
        text = text.replace(OLD_WIN_DESC, NEW_WIN_DESC, 1)
        changes += 1

    if changes == 0:
        print("patch_thread_nice: FAIL: nothing matched -- upstream drifted")
        return 1

    path.write_text(text, encoding="utf-8")
    print(f"patch_thread_nice: applied ({changes} change(s)) -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
