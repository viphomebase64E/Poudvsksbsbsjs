# Run logs (device captures)

Raw device logs referenced by `DECISIONS.md` (D29–D32). `err-*` = stderr
(HLE/engine diagnostics), `out-*` = stdout.

| file | run / build | what it proves |
|---|---|---|
| `last_run_out-7.txt` / `last_run_err-7.txt` | run 49730138973 (D29 build `2cf41fa`) | The D29 off-by-4 in the orphan-recovery bookkeeping: the drain rewound to the same FEAD marker and re-decoded it ~5400 times with no progress (err-7 flood). Basis of the D30 fix. |
| `last_run_out-8.txt` / `last_run_err-8.txt` | run 49751515170 (D30 build `a028d67`) | The current frontier. Boot completes end-to-end; frame fence advances 1..8 at `0x20010FF0` (D30 fix works); EDAT caches read; 10 flips. The **last stdout line is the first `LFQueuePush q=0x403AED00 push 0->1`** (first shader-cache job) and the app was closed at that moment (~75 s). RenderingThread is parked in `cellSpursEventFlagWait(0x01053E80, 0x0001)` — the game's own "SPU work cycle completed" barrier — with bits=0x0000 because no job had been queued yet. Basis of the D32 fixes. |

Note: `SPURS taskset syscall` lines with `wobj@2FDC=0x403AED05` (masked to
`0x403AED00` = the LFQueue EA) are the SPU consumer's WAIT_SIGNAL parks.
`[spu_workload] sleeping Ns in WAIT_SIGNAL` + `[cellSpurs] EventFlagWait
BLOCKED` pairs are the two sides of the stall (SPU consumer + PPU producer).
After D32 those watchdogs never stop printing (every ~5–15 s).

## D33 addendum (re-analysis of run #8)

The single `LFQueuePush` at out-8:147 printed **no** `woke N parked consumer(s)`
line and no later `signal task` line, although the reader task was inside
`spu_taskset_wait_signal` at that moment (sleeping 1..16s, err-8:644-925,
parked with obj=0x403AED00). Whether the parked lookup returned 0 or the
capture (logcat) lost the line is undecidable from this log. D33 therefore
makes delivery unconditional: the push also sets the reader's guest signal bit
through a queue->reader binding recorded at attach/CreateTask time (see
DECISIONS.md D33).

## Run #9 (D33) + D34 decision

Run #9 delivered the D33 wake chain and proved it: `LFQueuePush q=0x403AED00
slot=0 push 0->1 pop=0 used=0` (out-tail:28) -> `empty->non-empty wake:
parked=0 bound=1` (err:636) -> the reader woke (num=3 POLL, num=2 re-park at
wobj=0x403AED05), and the D32 obj-latch fired a second signal (err:641). After
the second wake the task ran its loop again and went back to sleep forever --
**W0 (the pop index) never moved and the shader-cache flag was never set.** So
the break is not the wake: the reader wakes, checks its work predicate, sees
nothing, and re-waits.

Two code facts close the diagnosis (no hypothesis):

1. cellSpurs.c's own trace notes (QueuePushBody/LFQueue init comments): the
   +0x20..+0x2F 16-byte group is the consumer's shift register
   (`shlqbyi <group>,1` per dequeue at LS 0x12A0C) and its front byte is the
   pop-admit test (`m_bs[0] != 0`). D33's re-emission never planted a
   presence byte -- the ring math said "not empty" but the admit bit said
   "no work".
2. RPCS3 cellSync.cpp (CellSyncLFQueue): after a push the producer carries
   the notification through push2.pack (@+0x30) + the m_hs1[] event words
   (@+0x32..0x4F) and the task reads its received event bits at object+0x30.
   Those words were never written either.

D34 (FAILCLOSED7) writes both: the presence bytes (front + the element's ring
distance) and 16xu16 0x0001 event words at +0x30..+0x4F, all inside the
lock-line section, logged as `presence +%02X=1 front_before=%02X ev=0x0001
x16`. Run #10's log is decisive in either direction: `front_before` shows the
reader's own shift-register state on every push, and if the reader still does
not pop, the remaining suspect is narrowed to the reader's exact pop path
disassembly (LS 0x12914 region of image 418550864).
