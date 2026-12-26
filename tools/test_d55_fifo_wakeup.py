#!/usr/bin/env python3
"""D55: an orphaned flip marker must never be rewound to while untracked.

Run: /tmp/cv/bin/python tools/test_d55_fifo_wakeup.py

The black screen (docs/black-screen.md) is a livelock in cellGcmSys.c's
gcm_fea_orphan_check(). D40 gave every orphaned marker a budget of two rewinds,
tracked in three 32-entry tables -- but the slot-claim and the give-up marking
were reachable only for an offset ALREADY in `tri_off`. Once those 32 slots were
taken (which the boot does on its own, one marker per frame), a new offset found
no free slot, recorded nothing, and fell through to the rewind. So from the 33rd
marker on the budget did not exist and the walker rewound to one io forever: the
drain stopped, the ring filled, and the title never drew another frame.

The device log says exactly that:

    32 distinct io offsets accounted: 1C4 32C 4A4 ... 2D6C (step 0x168) --
      2 "rewinding the walker" + 1 "keeps being skipped" each   = 64 rewinds, 32 give-ups
    then io 00002ED4: 232 "rewinding the walker" lines, get frozen at 0x5DD8
    tail heartbeat:   get=00002ED4 put=00005F44 drained=40005DD8
    frames:           146 of 146 vk-stats lines read "0.0 draws"  -> black screen

This test replays the bookkeeping both ways over that real progression, and checks
the overlay's chain hashes.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

TABLE = 32                                       # dead[]/tri_off[] size, both versions
MARKERS = [0x1C4 + 0x168 * i for i in range(40)]  # the log's io progression


def simulate(rule: str, rounds: int = 20) -> dict:
    """One drain pass asks about every orphaned marker in io order, and the recovery
    returns after the FIRST offset it decides to rewind to -- so a pinned offset is
    asked again on the next pass. `seen` is s_fea_seen: the give-up path records the
    marker there (its flip was performed), which is what stops it being asked again.
    """
    dead = [0] * TABLE
    tri_off = [0] * TABLE
    tri_cnt = [0] * TABLE
    seen: set[int] = set()
    rewinds = giveups = untracked = 0
    for _ in range(rounds):
        for off in MARKERS:
            if off in seen:
                continue
            state, slot = 0, -1
            for k in range(TABLE):
                if dead[k] == off + 1:
                    state = 1
                    break
                if tri_off[k] == off + 1:
                    slot = k
                    break
            if state == 1:
                continue
            if slot >= 0:
                tri_cnt[slot] += 1
                if tri_cnt[slot] >= 2:
                    dead[slot] = off + 1          # abandoned for good
                    state = 2
            else:
                # the claim step: both versions look for an empty slot and register the
                # marker there, rewinding to it this pass (the budget starts at 1)
                for k in range(TABLE):
                    if tri_off[k] == 0:
                        tri_off[k] = off + 1
                        tri_cnt[k] = 1
                        slot = k
                        break
                if slot < 0 and rule == "new":
                    # D55: no slot left means no budget either -- settle it out of band.
                    state = 2
            if state == 2:
                giveups += 1
                seen.add(off)
                continue
            rewinds += 1
            if slot < 0:
                untracked += 1                    # the pin: asked again next pass
    return {"rewinds": rewinds, "giveups": giveups, "untracked": untracked}


def check_overlay() -> bool:
    import hle_overlays as H

    o = H.D55_FEA_FILE_OVERLAYS[0]
    assert o.path == "libs/video/cellGcmSys.c"
    prev = [x for x in H.FAILCLOSED12_FILE_OVERLAYS if x.path.endswith("cellGcmSys.c")][0]
    assert o.base_sha256 == prev.patched_sha256, "D55 must chain on FAILCLOSED12's output"
    assert o.compile is False, "cellGcmSys.c needs SDL2 headers; the Android build is its gate"
    joined = "\n".join(new for _, new in o.replacements)
    assert "if (slot < 0) state = 2;" in joined, "the D55 guard itself is missing"
    assert "last_run_err-11.txt" in joined, "the change lost its evidence reference"
    assert "#define FEA_SEEN_N 256" in joined, "the seen-ring was not widened"
    assert "s_fea_seen_i++ & (FEA_SEEN_N - 1)" in joined
    assert "s_fea_seen_i++ & 31" not in joined, "a 32-masked record site survived"
    src_txt = joined

    # the accounting block must still be the shape the simulation models
    assert "if (slot >= 0)" in src_txt or "if (slot < 0) {" in src_txt

    # and the whole chain must replay against the real sources when the tree is here
    src = ROOT / ".scratch/rt/libs/video/cellGcmSys.c"
    if not src.is_file():
        return False
    text = src.read_text()
    groups = ("RUNTIME_FILE_OVERLAYS", "HLE_RUNTIME_FILE_OVERLAYS", "FAILCLOSED_FILE_OVERLAYS",
              "FAILCLOSED2_FILE_OVERLAYS", "FAILCLOSED3_FILE_OVERLAYS", "FAILCLOSED4_FILE_OVERLAYS",
              "FAILCLOSED11_FILE_OVERLAYS", "FAILCLOSED12_FILE_OVERLAYS")
    for g in groups:
        for ov in getattr(H, g):
            if ov.path.endswith("cellGcmSys.c"):
                for old, new in ov.replacements:
                    assert text.count(old) == 1, (g, old[:50])
                    text = text.replace(old, new, 1)
                assert hashlib.sha256(text.encode()).hexdigest() == ov.patched_sha256, g
    for old, new in o.replacements:
        assert text.count(old) == 1, ("D55 anchor", old[:60])
        text = text.replace(old, new, 1)
    assert hashlib.sha256(text.encode()).hexdigest() == o.patched_sha256, "D55 replay mismatch"
    return True


def compile_check() -> bool | None:
    """Syntax-check the patched function with the host compiler.

    cellGcmSys.c cannot be compiled whole here (it includes SDL2), so the orphan
    checker is sliced out of the APPLIED tree and compiled against minimal stubs of
    the file-scope state it touches -- which is also what proves FEA_SEEN_N is defined
    before every use. The Android NDK build stays the real gate; this only stops a
    typo from burning a 40-minute build.
    """
    import shutil as _sh
    import subprocess

    gcc = _sh.which("cc") or _sh.which("gcc")
    applied = ROOT / ".scratch/d55chk/rt/libs/video/cellGcmSys.c"
    if gcc is None:
        return None
    if not applied.is_file():
        return None
    text = applied.read_text()
    i = text.index("static void gcm_fea_orphan_check(void)")
    j = text.index("{", i)
    depth = 0
    for k in range(j, len(text)):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                break
    else:
        raise AssertionError("unbalanced braces in gcm_fea_orphan_check")
    body = text[i:k + 1]
    assert "#define FEA_SEEN_N" in text[:i], "FEA_SEEN_N is defined after its first use"
    tmp = Path(__import__("tempfile").gettempdir())
    tu = tmp / "d55_fea_tu.c"
    tu.write_text(
        "#include <stdio.h>\n#include <string.h>\n"
        "typedef unsigned char u8; typedef unsigned int u32; typedef unsigned long long u64;\n"
        "#define VM_HLE_INJECT_BASE 0x90000000u\n"
        "#define GCM_CONTROL_GUEST_ADDR (VM_HLE_INJECT_BASE + 0x2000u)\n"
        "#define GCM_FLIP_MARKER 0x00000F00u\n"
        "#define CELL_GCM_FLIP_STATUS_DONE 0u\n"
        "#define CELL_GCM_FLIP_STATUS_WAITING 2u\n"
        "#define FLIP_LOCK() do {} while (0)\n#define FLIP_UNLOCK() do {} while (0)\n"
        "static u32 vm_read32(u32 a) { return a; }\n"
        "static void vm_write32(u32 a, u32 v) { (void)a; (void)v; }\n"
        "static u32 gcm_io2ea(u32 io) { return io; }\n"
        "static volatile u32 s_fifo_flips_queued = 0, s_fifo_flips_reached = 0;\n"
        "static volatile int s_flip_pending = 0, s_flip_direct_pending = 0, s_prepared_id = -1;\n"
        "static volatile u32 s_flip_request_count = 0, s_flip_req_seq = 0, s_flip_tick_seq = 0;\n"
        "static volatile u32 s_pos_flip_io = 0;\n"
        "static u32 s_flip_status = CELL_GCM_FLIP_STATUS_DONE, s_current_display_buffer_id = 0;\n"
        "static u32 s_fifo_getoff = 0;\n"
        "#define FEA_SEEN_N 256\nstatic u32 s_fea_seen[FEA_SEEN_N], s_fea_seen_i;\n\n"
        + body + "\n"
    )
    subprocess.run([gcc, "-std=gnu17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only", str(tu)],
                   check=True)
    return True


def main() -> int:
    old = simulate("old")
    new = simulate("new")
    print(f"pre-D55 rule : rewinds={old['rewinds']} giveups={old['giveups']} "
          f"untracked-rewinds={old['untracked']}")
    print(f"D55 rule     : rewinds={new['rewinds']} giveups={new['giveups']} "
          f"untracked-rewinds={new['untracked']}")

    # Pre-D55, exactly what last_run_err-11.txt recorded: the first 32 markers each get
    # their one rewind and their one give-up (64 rewind + 32 give-up lines in the log's
    # accounting), and from the 33rd on nothing is tracked -- io 0x2ED4 alone produced 232
    # "rewinding the walker" lines with get frozen at 0x5DD8.
    assert old["giveups"] == TABLE, old
    assert old["rewinds"] == TABLE + old["untracked"], old
    assert old["untracked"] == (len(MARKERS) - TABLE) * 20, old

    # Unbounded by construction: twice as many drain passes, twice the pinned rewinds --
    # which is why the log's 232 lines for io 0x2ED4 were simply "however long the run
    # lasted", and why the drain never recovered.
    more = simulate("old", rounds=40)
    assert more["untracked"] == 2 * old["untracked"], (old, more)
    fixed_more = simulate("new", rounds=40)
    assert fixed_more["untracked"] == 0, fixed_more
    assert fixed_more["rewinds"] == old["rewinds"] - old["untracked"], fixed_more

    # Post-D55 the budget cannot be exceeded and nothing rewinds unaccounted: the
    # overflow markers are flipped out of band on the pass that found them, the walker
    # advances past them, and the drain moves.
    assert new["untracked"] == 0, new
    assert new["rewinds"] == TABLE, new
    assert new["giveups"] == len(MARKERS), new
    print("PASS: pre-D55 rewinds the 33rd marker without end once the table fills; "
          "D55 settles it out of band and the drain keeps moving")

    replayed = check_overlay()
    print("overlay chain replayed against the fork sources" if replayed else
          "overlay hashes checked (fork sources not extracted: chain replay skipped)")
    compiled = compile_check()
    print("patched gcm_fea_orphan_check compiles clean (-Wall -Wextra -Werror)" if compiled
          else "compile check skipped (no cc or no applied tree here)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
