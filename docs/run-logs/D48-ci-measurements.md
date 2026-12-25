# D48/D49 — CI boot-gate measurements (2026-12-25)

All numbers below are copied from check-run **annotations** of the runs named in
the row (not from local reasoning). Gate = `>=10 [frametime] windows`, median and
last window both `>= 30 fps`, measured on the `PS3_NO_RASTER=1` boot of
`game-boot-guest.log` (600 s wall budget, `rc=124` = the budget expired, which is
normal).

| run | head | rap_hex passed to dispatch | Этап 1 | windows | last fps | log lines | edatrefused | stallflag | nullread | worst_wait | verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 51665257779 (shipped APK) | `728b04f` | `616AB14108FA50FC1523B8259F2D7F9E` | pass | 16 | 92.8 | 24 758 | **8** | 127 | 6 | 535 s | gate pass |
| 51801485065 | `e668ad4` (D48) | `616AB14108FA50FC1523B8259F2D7F9E` | **fail** — «МД5 (пароль лицензии) не совпадает… не та лицензия» | – | – | – | – | – | – | – | no build |
| 51802905864 | `e668ad4` (D48) | `D9CF42D8E7F824C4730304BA54F095DE` | pass | 3 | 10.2 | 26 571 | **0** | 135 | 16 | 575 s | gate fail |
| 51815181211 | `6af9582` (D48+D48d) | `D9CF42D8E7F824C4730304BA54F095DE` | pass | **118** | 5.3 | **266 388** | **0** | **38** | **0** | **90 s** | gate fail |

## What the numbers say

> **Correction (D51).** The `edatrefused` column above is *not* an EDAT count: the
> census field was `grep -c "REFUSED"`, which also matches the D41 line
> `[cellGcmSys] AddressToOffset REFUSED`. Measured with the fixed field
> (`grep -ciE "\[edat\].*(refus|wrong key|block hash)"`), run 51815181211 reports
> `edatrefused=0` and `refused_any=8` — so **no CI run in this table ever saw an EDAT
> refusal**, and the .rap conclusion below rests on the Этап 1 gate message and the
> `tools/rap2rifkey.py` derivation, not on this column. `tools/test_tools.py::
> test_boot_gate_bars_fatal_signatures_not_host_fps` pins the distinction.

1. **`rap_hex` must be the owner .rap, not the RIF key.**
   `python3 tools/rap2rifkey.py D9CF42D8E7F824C4730304BA54F095DE` →
   `616AB14108FA50FC1523B8259F2D7F9E`, and feeding the RIF key back gives
   `4F60513308373A76D883B9771B010DE6`. Run 51801485065 failed Этап 1 exactly on
   that mismatch (`pkg_analyzer.py:556-574`, rap-password gate, pinned by
   `test_md5_gate_uses_rap_password_semantics`). With the correct .rap the same
   PKG passes Этап 1 (this run refused it with `не та лицензия`).

2. **The D48 reservation path is inert on the headless runner**: both D48 runs
   report `ue3oom=0 memfail=0 reserv=0` and the largest allocation seen is
   `allocate(size=0x50000)` (320 KB). The game only asks for its 1280 MB
   `FMallocBinned` reservation on the device (last_run_err-10.txt:314-316 with
   last_run_out-10.txt:109), so CI cannot verify the crash fix — only the device
   log can.

3. **The headless fps figure is not a property of the port.** Same engine code,
   four runs: 1 / 2 / 3 / 16 / 118 windows and 5.3 … 92.8 fps. Deeper runs are
   *slower* per frame (118 windows, 266 k log lines, `stallflag` 127→38,
   `worst_wait` 535→90 s): the boot reaches real work and the 4-core software SPU
   path then dominates. A high no-raster fps in CI has historically coincided with
   a *shallower* boot (16 windows, 24 k lines, 8 EDAT refusals).

4. **The crash itself is not EDAT-related.** The device log of the delivered build
   contains one EDAT line only (`[D21] RIF key loaded …`) and zero
   `DRM availability check` / `decrypted … .EDAT.dec` lines, while the working
   60 fps build (last_run_err-7.txt:391-482) shows the full chain including
   `decrypted 417448 bytes`. So the 1280 MB request happens *before* the game ever
   opens an EDAT: it is UE3's own virtual-memory reservation, which is what D48
   answers. The correct .rap protects the next stage, after the reservation.
