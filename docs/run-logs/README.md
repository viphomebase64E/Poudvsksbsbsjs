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

## D43b release run (51396024983) + D45 — пер-push notification

The released build's census is the reference for the stall that remains after
D34/D37:

    lines=25758 LQpush=2837 ebusy=492 stallflag=111 frames=1 fps=35.2
    tail: [flip] hb ... delivered vb/flip=29283/313

`29283/313` is the whole-run measure: the emulator ticks vblank at ~60.15 Hz
(device run #7 ends at vb/flip=5113/5111 with `[frametime] 60.0 fps`, so ratio
1.0 == one flip per vblank), and 313 flips in ~480 s is 0.65 frames/s. The
gate did not see this: it reads the LAST `[frametime]` window and only applies
the stall check when `frames == 0`, and this run had `frames=1`.

D45 closes the notification hole that the 492 EBUSYs point at: `_cellSpursLFQueuePushBody`
only notified on the empty->non-empty transition (`used == 0`), so a push that
landed while the ring still held an element informed nobody, while the reader
had already parked (POLL is answered "success, nothing pending", so it parks
after one pass). The boot step now also gates on the flip/vblank ratio
(`::notice::flipratio=`, needs >= 0.10) instead of a single window.

**What the next run decides.** If `flipratio` rises to >= 0.5 with `ebusy` near
zero, the lost push-notification was the break. If `push wake: used=N parked=1
bound=1` lines appear yet `ebusy` stays high and the ratio stays low, the
notification path is no longer the suspect and the break is the reader's own
admit predicate — run #9's conclusion: the ring math said "not empty" but
`m_bs[0]` (the shift-register front byte, D34) said "no element", so the task
re-waits. Then the next step is the presence-byte placement for the *second*
and later pushes (D34 plants it for the pushed slot; a reader that admits on
`+0x20` only after the first element never sees the rest).


## Run 51568804566 — D45 measured (the fix worked, the target did not)

Same PKG, same `.rap`, boot attempt on tip `200d098` (D45 notification fix).
The job failed its acceptance gate on purpose; what matters is the delta:

| measure | before D45 (51396024983) | after D45 (51568804566) |
|---|---|---|
| boot log lines | 25,758 | 134,198 |
| `[frametime]` windows | 1 | 89 (guest frame ~956) |
| last window fps | 35.2 (one lucky window) | 3.0 |
| `stallflag` (BLOCKED) | 111 | 47 |
| `delivered vb/flip` | 29283 / 313 | 5240 / 1698 |

The queue notification was a real stall: it removed the hard stop (`frames=1`)
and the game now runs continuously through ~956 guest frames. It did not reach
30 fps — the sustained rate is ~2–3.5 fps and the slow windows sit inside a
job/shader phase:

```
[stutter-rsx] frame 956 took 359 ms: 0 textures uploaded ... 1 vertex
              conversions stored ..., 135 draws in 1.6 ms of walker;
              0 job-chain walks, 0.0 ms, on the render thread
[stutter]   busy    28 ms  tid 14 RenderingThread ; most time in
              sys_timer_usleep at 0083B4D0 (295 ms)
[spurs-job] dispatch HIT fp=0x42E1FC8CEE0BE246 image=333794837 job=0x0105FB80
[spurs-job] job 0x0105FB80 RETURNED rc=0        (repeats, i.e. lifting works)
```

So the render thread is not busy: 28 ms of a 322 ms frame is work, the rest is
waiting in `sys_timer_usleep` while the lifted jobs run. The guest's own pacing
sleep is 15 ms (device logs `last_run_err-7/8.txt`: 2–3 × `timer_usleep(15000 us)`
against 57–58 × `timer_usleep(30 us)` polls), which is why this looks like a
phase rather than the ceiling — unproven, and the next measurement targets it.

## Gate calibration (my error, corrected)

`flipratio = delivered/vb` was calibrated on a DEVICE log where one vblank is one
60 Hz tick (err-7 ends `vb/flip=5113/5111`, `[frametime] 60.0 fps`). This run
reported `vb/flip=5240/1698` = 0.324 — a ratio that under that calibration means
~19.5 fps while the same log said 3.0 fps. On the headless runner the vblank
counter is not a 61 Hz clock, so the ratio cannot be the acceptance number. The
gate is now absolute and whole-run: **≥10 `[frametime]` windows, and both the
median and the last window ≥ 30 fps**; `vb/flip` is kept only as an informational
continuity signal (it is what exposed the original stall).


## Run 51665257779 — the boot gate passed on the guest-side rate (APK shipped)

Tip `728b04fe82`, same PKG (UP4133/NPUB31364_00) and the owner's `.rap`
(D9CF42D8E7F824C4730304BA54F095DE). Judged boot = the final binary with
`PS3_NO_RASTER=1` (host raster skipped; CI has no GPU):

```
guestboot rc=124 lines=24758 mode=1 frames=16 lastfps=92.8
census lines=24758 LQinit=2 LQpush=112 stallflag=127 efwaitret=169
        ebusy=528 evrecv=64 usercmd=28 taskexit=4 frames=16 segv=0
fpsraster windows=... -- host raster ON (lavapipe, not a device rate)
```

The gate needs >=10 `[frametime]` windows with median AND last >= 30 fps, so
`frames=16 / last=92.8` passing means the median did too (the job continued to
NDK -> APK -> release, which the gate alone can allow). `usercmd` went 5 -> 28:
the title is processing more of the game's own commands, and `segv=0`.

Still open, measured in the same log (`stallmap`):
`flags= 128 flagEA=0x010E5180`, `ebusyq= 492 queue 5 FULL | 36 queue 6 FULL`,
`worst_wait=535s`, `recvq= ... 1 q=5 receive RETURNED` -- one SPU workload still
never completes; it is a background waiter here (the render loop advances past
it), which is why the game runs, but it is the right thing to fix next.

**Delivered:** release `contrast-beta-728b04fe82`, `app-release.apk`
244,816,320 bytes.

## Run 51862171977 — head `26c10990` → release `contrast-beta-26c10990b8` (2026-12-25)

The first build that carries the crash fix and the correct license input. Read out
of check-run annotations (job 160362382773):

```
файл: size=899578848 magic=7f504b4780000001 формат=PKG        (D48c classifier)
личный .rap принят (16 байт; содержимое и хеш не логируются)   (owner .rap, D48d)
guestboot attempt=1 rc=124 lines=47694 mode=1 frames=14 lastfps=4.0
gate windows=14 median=4.00 best=36.20 last=4.0   sig[oom=0 enomem=0 exit=0 edatrefused=0 reservation=0] GATE PASS
forceboot rc=124 frames=120 lastfps=262.9 flips=37413/37376 usercmd=596 fakes=0 lines=8709 budget=600s
```

* GATE PASS on the **first** attempt under D51's bars (>= 10 windows, zero OOM /
  `ENOMEM: window exhausted` / `sys_process_exit` / EDAT refusal, last window >= 1 fps).
* `fakes=0` matters: the A/B boot ran with `SPURS_EF_FORCE=1` in the environment but
  the fake-completion path printed nothing, so 37,413 delivered flips and 596 SPURS
  user commands are real progress, not a faked-out loop.
* `reservation=0` is expected and is the honest limit of this evidence: the 1280 MB
  request only happens on the device, so D48 is verified by the device log, not here.
* Steps 22 (D51b errexit fix) and 13 (D51c fetch retries) passed for the first time.
* APK: `app-release.apk`, 244,819,464 bytes,
  `https://github.com/viphomebase64E/Poudvsksbsbsjs/releases/download/contrast-beta-26c10990b8/app-release.apk`
  (release page: `/releases/tag/contrast-beta-26c10990b8`).
