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
