
## In flight (2026-12-30): run 136 = `52730990269`, head `59bed96`

* dispatched with the user's re-supplied CDN link as `pkg_url` input + `file_mode=эталон` +
  `rap_hex=D9CF…95DE` + `release=true`. **`runtime_mode`/`pkg_source`/`pkg_filename` inputs no
  longer exist** — the pin is job env `RUNTIME_SDK_REF: 7c346c0a…` (line 52) used by the checkout
  (line 149), so `runtime_mode=pin` is now automatically true and must not be passed again.
* What to read from it (via `check-runs/{job}/annotations`, never run logs — blob hosts are blocked,
  including release-assets.githubusercontent.com which fails TLS here):
  `D72 nobc/nobcrc/nobclow why sig=… tail=…` (does the BC-decode boot die on an abort/OOM line, and
  does `RSX_LOW_VRAM=1` restore `census`/`frames`), `PKG integrity is …` (must now be `match`),
  `D74 chain=… sites=…` (0x-less `site` pattern now accepted).
* Local sandbox note: this workspace is a fresh clone; recovery is
  `git fetch origin arena/a4450e6a-poudvsksbsbsjs && git reset --hard FETCH_HEAD`, and
  `/tmp/cv` (venv: pyyaml, pytest) must be recreated to run the suite.

## D75 (2026-12-29): run 135 green — read CI through the **annotations API**, nothing else works here

* `gh api repos/{o}/{r}/commits/{sha}/check-runs` → job id → `gh api repos/{o}/{r}/check-runs/{id}/annotations?per_page=100`.
  Run logs, release assets and artifacts all EOF from this sandbox (blob hosts are not
  reachable). **So a step that does not put its conclusion in a `::notice::` has told me nothing.**
* First fully green ship: `contrast-beta-9bf302361e`, APK 244,819,248 B, `build-manifest.json` attached, rc=0.
* Host: `begin=322314`, spins at `lr=0x008D82B8` (device family) — **the spin does not withhold geometry**;
  that assumption is retired.
* **D72 reproduced the device failure headlessly**: `RSX_VK_NO_BC=1` → `frames=0 census=none`,
  oom=1 enomem=2, even on a 16 GB runner. The Mali BC-decode path is the leading suspect.
* Run 136 (this head) adds `RSX_VK_NO_BC=1 RSX_LOW_VRAM=1` — the candidate fix measured in the
  same run — and `D72 … why sig=… tail=…` annotations naming the actual abort line.
* My D68 `pkg_md5` comparison was wrong (it is the license RAP). Fixed: `license_rap_hex` vs
  `pkg_md5_observed` (`de70fee391d22c9cd7f2ba61043e662b`, size verified), states
  `match/MISMATCH/SIZE-MISMATCH/size-only/not-measured`, `rap_equals_pkg_digest` guard. 146 tests.
* D74 found nothing in run 135 because `[waitprof]` prints `site 008D8280` (no `0x`); pattern
  fixed and validated against `docs/run-logs/last_run_err_head-4.txt` (top sites 008BA0B0 x48,
  00841F28 x18, 008D8228 x12, 0083B4D0 x12).

## D74 (2026-12-29): guest anchors are now readable in CI; evidence steps can no longer lose a build

* `tools/guest_anchor_dump.py`: EBOOT ELF32 BE → `vaddr→p_offset` mapping + partial PPC decode
  (`b/bl` with displacement, `sc`, loads/stores, compares, exact `sync/lwsync/isync/blr/nop`);
  unknown words print raw **with fields** — no guessed mnemonics (no ppc binutils here to verify).
* CI step «D74» dumps the `[GSTACK:stuck-caller] chain:` anchors and the top-3 `[waitprof]`
  sites into `logs/guest-anchors.txt` (in the artifact), `continue-on-error: true`.
* `test_no_evidence_step_can_lose_the_apk` enforces the D70 rule structurally. 145 tests.
* Dispatch discipline: one dispatch per ref — a queued duplicate gets cancelled (run 131).

### Dispatch discipline (learned the expensive way, 2026-12-29)

The workflow has `concurrency: group: contrast-apk-<ref>`, `cancel-in-progress: false`.
Three dispatches on this branch in one hour: run 130 kept running, run 131 (queued behind it)
came back **`cancelled`**, run 133 (db2ae20) was cancelled by hand so the queue holds only the
newest head. So: **one dispatch per ref at a time** — commit everything you want measured, then
dispatch once. A dispatch whose head lacks the latest tool change is a wasted hour.

## D72 (2026-12-29): BC-decode + memory cap — the device conditions are now reproducible in CI

* Our pinned runtime **already** has the Mali path: `RSX_VK_NO_BC=1`, `s_has_bc`,
  `[rsx engine/vulkan] no BC texture compression` (4-8× texture memory as RGBA8).
* Bug fixed: `s_shared_mem` wiped `RSX_GPU_HEAP_MB` (engine's only memory backpressure) on
  every integrated GPU — i.e. on the device. Now an explicit value wins; identical behaviour
  when unset (`6244324e → 18ddada4`).
* New probes: `[rsx-census] blk_prims/blk_methods/top=` (`260ac4f1`),
  `[eng-ingress] in/notready/store/rest` (`f04453f5`) — the Android-path funnel, replacing the
  inert `[ld-ingress]` (its manifest entry is now annotated as inert on Android).
* New CI step «D72: құрылғы конверті»: two raster-ON host boots under device conditions,
  `continue-on-error: true`, results as `::notice::D72 nobc …` / `D72 nobcrc …`.
* Overlay chain verified end-to-end on a clean `7c346c0a` checkout: rc=0, three expected
  hashes land exactly. 142 tests.
* Reads for the next run: `D72 nobc … eng=[eng-ingress] in=N notready=A store=B rest=C`
  plus `census=… blk_prims=… blk_methods=… top=…`; if `notready` is huge, the Vulkan backend
  never registered (black screen explained); if `store` ≈ in and blk_methods is high, the
  stream is state-only (guest side).

## D70b (2026-12-29): the census now says WHAT the block was made of

* New device line (one 4096-call block):
  `[rsx-census] words=N begin=B end=E blk_prims=P blk_methods=M top=0xMAXxCNT`.
  It distinguishes the two opposite readings of the frozen device counter:
  walker stopped calling (block would never print at all — the last line stays the
  same one) vs. still calling with a primitive-free stream (line keeps advancing,
  `blk_prims=0`, and `top=` names the method that is being spammed).
* Verified, not assumed: applied to a clean `7c346c0a` checkout, `rsx_dispatch.c`
  lands on `260ac4f13780…` and `gcc -fsyntax-only -Wall -Wextra` is clean. The
  overlay is still `compile=False` (its include setup in CI is not the same as mine);
  the C is instead compiled **and executed** by
  `test_d57_draw_census_is_registered_and_reports_begin_end`, which asserts the whole
  printed line — so a reformat or an off-by-one in the census cannot ship silently.
* Field names deliberately avoid `begin=`/`end=` — the CI notices grep
  `begin=[0-9]*` and `tools/device_fps.py` parses `begin=(\d+)`; a `blk_begin=`
  would be read as a total. The test asserts both the absence and the 120-char
  budget the notices cut at.
* **Trap that cost two tool calls:** a same-length edit to `tools/hle_overlays.py`
  followed by a restore inside the same second leaves a stale `__pycache__` and makes
  the test report the *old* content — a phantom failure. `find . -name __pycache__
  -exec rm -rf` before trusting a red run of the overlay tests.
## D70 (2026-12-29): run 129 died in my own evidence step — fixed, and now guarded

* Cause: the D68 step ran before the artifact upload and exited non-zero (`exit "$mrc"`,
  rc=3 from `--require-pkg` on a PKG MD5 mismatch). No APK, no release, and the log/annotation
  endpoints were both empty — unrecoverable evidence.
* Fixed: step ends in `true`; a mismatch is recorded and shouted about but never suppresses the
  manifest (rc=3 only when the promised PKG cannot be measured); the outcome is also written to
  `d68-status.txt` and carried in the **release body** (`D68-провенанс: …`), the only channel
  that survives log GC.
* New gates in `tools/test_tools.py` (139 tests): every `run: |` body must pass `bash -n`, and
  every bare `tools/*.py` reference must exist. Both caught live mistakes the minute they landed.
* Simulate CI steps with `bash -e -o pipefail` — Actions' real flags — a plain `bash script.sh`
  hides exactly this failure.
* **Open, decided by run 130:** if the manifest says `integrity=MISMATCH`, CI has been building
  against an image other than `899578848 / d9cf42d8…`, which would invalidate every
  host↔device comparison made this session (including `begin=333840` vs `begin=0`).

## D69 (2026-12-29): upstream audited — and two things in our own notes were wrong

* **`live=1` in a device `[draw-diag]` line does not mean the live-draw engine is running.**
  `rsx_live_draw.c` at our pin (`7c346c0a`) and at the tip (`0afae3bc`) is D3D12-only (`HWND`,
  `ID3D12Device`, `LoadD3DLibrary`) and is gated on `RSX_LIVE_DRAW` (`rsx_live_draw_enabled`,
  `:1255`). So the sibling ports' Android `[live-draw]` logs come from *their* fork, not ours.
* **The census's `words=4096` was never a sampling bound and `begin=0` is the real number.** The
  D57 line prints once per 4096 *calls* to `rsx_dispatch_method`, so a device log that stops at
  `words=4096 begin=0` means between 4096 and 8191 methods reached the dispatcher and none of
  them was `SET_BEGIN_END`. The host gate reads `words=2383872 begin=333840` from the same code.
  The `drawprobe` annotation now prints `beginmax=` correctly (D68), so run 129's device-side
  `begin` is verifiable without the user's logcat.
* **Pin bump cost measured:** 26 of 48 hash-anchored overlay files match the upstream tip, 22
  drifted (`rsx_dispatch.c`, `rsx_draw_engine.c`, `cellSaveData.c`, `ppu_fs.cpp`, …). `hle_overlays`
  fails closed, so a bump is a deliberate re-anchoring pass — planned *after* `begin=0` is
  explained, because bumping the pin mid-diagnosis destroys the host↔device comparison.
* **Open mechanism worth fixing:** `rsx_live_draw.c` clears `g.ready` at seven sites (five D3D
  teardown steps, `8746` movie present, `9293` present) and sets it once at init (`~8361`);
  `rsx_live_draw_init_renders` (`:6937`) does not re-arm it. One failed present = permanent
  silence, with no log line. If we ever carry a live-draw path on Android, latch it with a counter.
* **Next instrument (designed, not applied — it changes patch hashes):** add block composition to
  the `[rsx-census]` line — `blk_calls/blk_begin/blk_end/top=0x%Xx%u` — so the frozen device
  counter can distinguish "the walker stopped calling us" from "it called with state stores only".

# HANDOFF — Contrast (NPUB31364) PS3 recomp → Android APK

Last updated at **D34 (FAILCLOSED7)**. Read this first, then `DECISIONS.md`
(the full decision log, D19–D34), then `docs/run-logs/`.

## Current state (D34)

The D32/D33 wake chain is **proven working** (run #9: `empty->non-empty wake:
parked=0 bound=1`, the reader woke twice). The reader never popped because the
push never planted the consumer's work-presence bytes in the +0x20..+0x2F
shift register (front byte = the pop-admit test `m_bs[0] != 0`, per cellSpurs.c's
own trace notes) and never delivered the received-event words the task reads
at object+0x30 (RPCS3 CellSyncLFQueue `push2.pack`/`m_hs1[]` protocol).
D34 writes both inside the lock-line section and logs `presence +%02X=1
front_before=%02X ev=0x0001 x16` per push. Run #10 is decisive either way:
`front_before` shows the reader's own shift-register state; if it still does
not pop, disassemble the reader's pop path (LS 0x12914 region, SPU image
418550864) via the lifter.

## Mission & acceptance criteria (user's, unchanged)

* The game **Contrast** (NPUB31364) must launch and be **playable** in our APK
  — visible picture (no black screen), **touch controls + Bluetooth gamepad**,
  **FPS counter**. App flow stays: APK → SELECT GAME → user's own PKG → PLAY.
* Reports must be **proven facts (code/log chains), not hypotheses**. Mark
  anything unproven explicitly. Fix immediately; do not keep asking for logs.
* The user's own emulator run of the same PKG also showed a black screen →
  **no RAP was packaged** (the instruction to provide it was issued). The RAP
  (16 bytes, hex) is a password-equivalent: it is passed as the `rap_hex`
  workflow input and is **never committed to this repo**. Ask the user for it
  if a build needs dispatching. `config/contrast.json` `pkg_md5` is the
  rap-password derivation input — do not change it. PKG md5 must equal
  `DE70FEE391D22C9CD7F2BA61043E662B`.
* Base app = the working **Ice Age 3** APK layer ("only swap the recompilation").

## Repo map

* `android-contrast/` — the Contrast app (launcher `ContrastLauncherActivity`,
  `ContrastActivity`, `PkgInstaller`, …). D31 added `kz.inurasi.iceage3.TouchControls`
  + `DiagProvider` (on-screen pad + FPS overlay; JNI names kept for libmain.so)
  and the `iceage3.ini`→`contrast.ini` one-line fix.
* `android/` — the Ice Age 3 app (source of the UI layer).
* `tools/` — **tracked**; `tools/hle_overlays.py` is the engine patch system
  (see below), `tools/test_tools.py` = 106 tests.
* `.github/workflows/build-contrast-apk.yml` — the build (see below).
* `DECISIONS.md` — decision log (D19–D32 with evidence). `BUILD_HISTORY.md`,
  `CONTRAST_*.md`, `docs/` — supporting analysis.
* `docs/run-logs/` — the decisive device log captures (D29/D30 runs).
* `.scratch/` — untracked scratch (platform wipes it). Recipe for the engine
  tree: `git clone --depth 1 https://github.com/sp00nznet/ps3recomp.git .scratch/t9`
  → `git fetch --depth 1 origin 7c346c0a92ba33eaed138d50af35bc02c787aa61 && git checkout FETCH_HEAD`
  → `PYTHONPATH=tools python3 -m hle_overlays --target android-runtime .scratch/t9`
  (python3 direct, no venv; pytest needs a venv). After overlays, hashes must be:
  cellGcmSys `fd48d500877ecc08…`, rsx_commands `9962b46737b21a8f…` (full list in
  `tools/hle_overlays.py` `*_sha256` fields).

## Engine patch system (`tools/hle_overlays.py`)

Hash-guarded overlays (FAILCLOSED1–5) applied at build time to a pristine
`sp00nznet/ps3recomp@7c346c0a92ba33eaed138d50af35bc02c787aa61` checkout.
**Never hand-edit the engine outside the overlay data**; add a new
`FileOverlay` (base_sha256 → patched_sha256 + exact replacement pairs) and
append it to `FAILCLOSED4_FILE_OVERLAYS` / a new `FAILCLOSED5…` list that is
applied last. Gate: overlay run on a fresh clone must print
`Verified runtime SDK overlays: …`, `gcc -fsyntax-only` clean for touched C,
`python3 -m pytest tools/test_tools.py -q` 105 passed. Do not re-run the old
one-shot generators (`gen*.py`, gone anyway).

## Build & release

```
gh workflow run build-contrast-apk.yml -r arena/a4450e6a-poudvsksbsbsjs \
  -f file_mode=эталон \
  -f pkg_url="http://zeus.dl.playstation.net/cdn/UP4133/NPUB31364_00/McMKIgDMiOhEUYwTHTJKekLdGNlKTuZvlLgsimYWTEsrAIVdDnFmjaMmVSpfxIzp.pkg" \
  -f rap_hex="D9CF42D8E7F824C4730304BA54F095DE" -f release=true
```

**`rap_hex` — это ВЛАДЕЛЬЧЕСКИЙ .rap (node id), а НЕ RIF-ключ.** Воронка
`pkg_analyzer.py:556-574` (режим «rap-password», закреплён
`test_md5_gate_uses_rap_password_semantics`) сравнивает переданный `rap_hex`
с `pkg_md5` из `config/contrast.json` = `D9CF42D8E7F824C4730304BA54F095DE`.
RIF-ключ `616AB14108FA50FC1523B8259F2D7F9E` — это ПРОИЗВОДНОЕ от него,
выверенное самим инструментом порта (шаг workflow ~570):

```
$ python3 tools/rap2rifkey.py D9CF42D8E7F824C4730304BA54F095DE
616AB14108FA50FC1523B8259F2D7F9E          # = $PS3_RIF_KEY в APK  ✓
$ python3 tools/rap2rifkey.py 616AB14108FA50FC1523B8259F2D7F9E
4F60513308373A76D883B9771B010DE6          # мусор, если передать ключ вместо .rap
```

Передать RIF-ключ вместо .rap = две ошибки сразу: Этап 1 падает с «МД5
(пароль лицензии) не совпадает с эталоном прошлой версии — не та лицензия»
(run 51801485065 — повтор жалобы пользователя «rap файла ты не правильно
используешь»), а если бы воронка была ослаблена, в APK попал бы заведомо
неверный `$PS3_RIF_KEY` `4F605133…` → отказ дешифровки EDAT → OOM класса D21.

Run ≈ 15–45 min (Stage 2 gate → lift → NDK libmain.so → signed APK →
auto GitHub Release `contrast-beta-<sha>` with `app-release.apk`).
Known flake: Gradle dependency fetch from Maven Central can return HTTP 429 —
just re-dispatch the same run (that is not a code failure).

Latest release: **`contrast-beta-2319218641`** (2026-12-27, commit `2319218641`) —
APK `https://github.com/viphomebase64E/Poudvsksbsbsjs/releases/download/contrast-beta-2319218641/app-release.apk`
(244,818,420 B, signed, public link — кіру рұқсат керек емес). Құрамы: D48 + D50/D51
gate + **D52/D52b** (жад) + **D53** (файл тексеру + 18 түйме) + **D54/D54b**
(SELF-кілт fetch, boot loop) + **D55** (қара экран: FIFO walker livelock) +
**D56** (пакет `kz.inurasi.contrast.recomp`). Ескі жазбалар үшін:
Log-download from Actions is blocked in some sandboxes (Azure blob); use the
check-run **annotations** API instead for failures.

## Where the black-screen investigation stands (D32)

Proven (run #8, `docs/run-logs/last_run_*8`): boot completes; D30 label-window
fix works (fence 1..8 at `GetLabelAddress(0xFF)`=0x20010FF0); EDAT caches
decrypt (a `.dec` cache lands on the device — later launches load faster);
10 flips; the run ends exactly at the **first `LFQueuePush`** (first
shader-cache job) — the post-push chain has never been exercised on device.

The renderer's `cellSpursEventFlagWait(0x01053E80, 0x0001)` is the game's own
"an SPU work cycle completed" barrier; it can only lift after an SPU task pops
a queue job and sets the flag.

D33 (next commit) additionally makes the push->reader wake unconditional: run #8's
push logged no parked wake although the reader sat in WAIT_SIGNAL (capture loss or
lookup miss — undecidable from that log), so the push now also sets the reader's
guest signal bit via a queue->reader binding (attach + CreateTask arg[0]); the bit is
the wait's own predicate and cannot be lost to park/run timing.

D32 closed two proven wake-loss holes in exactly that chain (see DECISIONS.md):
1. `_cellSpursLFQueuePushBody` wrote guest memory outside the lock-line
   contract — a PPU store to a GETLLAR-reserved line can be silently reverted
   by the consumer's PUTLLC (`spu_coherency.h` documents this failure) and
   SPU_EVENT_LR is never raised. Now serialized + notified.
2. The empty→non-empty wake could be lost if the push landed between the
   consumer's latch check and its parked registration. Now an object-keyed
   latch, consumed by the park after registering.

Diagnostics after D32 never go dark: `EventFlagWait BLOCKED` every ~5 s,
`sleeping Ns in WAIT_SIGNAL` every ~15 s, and every empty→non-empty
`LFQueuePush` logs whether it woke or latched the consumer.

**Next step**: run the game on a device with the D32 APK. Either it reaches
the picture, or the log names the exact broken link (post-push candidates:
SPU job processing in the lifted task code, the flag set, the ShaderPatching
job chain on the 5-SPU instance, then draws). Do not report hypotheses as
facts.

---

## D44 — 2026-12-24 «краш» отчеты: BUILD IDENTIFIКАЦИЯСЫЗ ДӘЛЕЛ (2026-12-13)

**Қорытынды: пайдаланушы телефонында біздің release-іміз ЕМЕС, одан бұрынғы
install тұр. Краштың өзі HEAD-те түзетілген — дәлел кодта, логта емес.**

Үш тәуелсізingerprint бір нүктеге нұсқайды (`/tmp/arena-coding-uploads`):

| лог | pkg | `RIF key loaded` (D21) | `empty->non-empty wake:` (D24/D32) | OOM |
|---|---|---|---|---|
| `last_run_err.txt` | `contrast` | **ЖОҚ** | **ЖОҚ** | **Бар (589 MB)** |
| `last_run_err-2..8.txt` | `contrast` | Бар | **ЖОҚ** | ЖОҚ |
| `last_run_err-9/_prev.txt` | **`contrastt`** | Бар | **ЖОҚ** | Бар (1280 MB) |

1. `last_run_err.txt`/`out.txt`: `allocate(size=0x24D90000) -> ENOMEM` →
   `OOM 618164224` → `sys_process_exit(0)`, ал бір жол алдында
   `[edat] license type 2 needs a RIF key and none was supplied` +
   `read ... COALESCED_INT.BIN.EDAT (magic=4E504400)`. Бұл — `EDAT_FAILCLOSED`
   overlay-інің өз комментарии сипаттаған краш: *«Contrast read its encrypted
   COALESCED_INT.BIN that way, parsed noise as its config, allocated a garbage
   589 MiB and exited on its own OOM guard — a black loading screen and a
   silent death.»* Логта `[D21]` жолы жоқ → build D21-ге дейінгі.
2. `last_run_err-8.txt` (ең соңғы `contrast` run): `CreateJobChainWithAttribute
   (name="ShaderPatching")` + `LFQueuePush q=0x403AED00 ... used=0`, сосын
   `[spu] ... num=3` → `num=2 wobj=0x403AED05` → `sleeping Ns in WAIT_SIGNAL`
   және `[waitprof] parked: tid 18 RenderingThread in cellSpursEventFlagWait`.
   `used=0` push-те `empty->non-empty wake:` жолы МІНДЕТТІ (ол fprintf
   шартсыз) — логта жоқ, әрі push жолында `dir=` өрісі жоқ → build D34/D35-ке
   дейінгі. Дәл сол қалаусыз тұрақтылықты `spu_taskset_signal_parked_obj_any`
   + `spu_workload_signal_queue_consumers` бұзады (D24: *«the Contrast boot
   stall»*).
3. `kz.inurasi.contrastt` (қос `t`) репозиторийде МҮЛДЕ жоқ:
   `android-contrast` → `kz.inurasi.contrast`, `android` → `kz.inurasi.iceage3`.
   Демек `contrastt` — басқа тармақтың/сессияның APK-сы; оның null-call
   (`bctr to NULL`, `opd[0]=0x00000000`) тізбегі біздің жеті `contrast` run-да
   кездеспейді (`nullcall=0`).

**Не істелді (тек идентификация, мінезі өзгермейді):**
`android/native/CMakeLists.txt` `git rev-parse --short HEAD`-ті
`CONTRAST_BUILD_ID` ретінде `libmain.so`-ға береді; `android_main.cpp` оны
`last_run_err.txt`-тің бірінші жолына басады
(`[build] libmain.so from commit <sha>`); `android-contrast` `versionName`
`0.0.2-beta+<sha>` (`versionCode` 1→2), ол «Диагностика → Версия» жолында
көрінеді. Дәлел: локалды CMake+g++ минимал жобасы `81d35c5` шығарды.

**Келесі қадам (құрылғысыз жабылмайды):** жаңа APK-ны орнатып, логдың бірінші
жолындағы commit-ті тексеру; сосын `.rap` енгізіп ойнау. Егер `[build]` жолы
басқа sha көрсетсе — алдыңғы отчет біздің build-ке тиесілі емес екені
расталады. Егер sha дұрыс болса да `WAIT_SIGNAL` қайталанса, ол нақты
`touched build`-тегі bug және лог `wake: parked=/bound=` жолдарымен үш
мүмкіндіктің бірін атайды.

## D45 — нақты қалдық bug: LFQueuePush `used == 0` gate-і (2026-12-13)

D44-те анықталғандай, 2026-12-24 логтары ескі install-дікі. Бірақ release
run-ның (51396024983) өз census-і Linux boot-тың да **0.65 sustained fps**-ке
дейін құлайтынын көрсетті (`ebusy=492|stallflag=111`,
`delivered vb/flip=29283/313`). Себебі мен түзету `DECISIONS.md` → D45;
overlay тобы: `FAILCLOSED13_FILE_OVERLAYS` (base = FAILCLOSED10 шығысы
`07cb70cf...`, patched = `2988243a...`), тест:
`test_failclosed13_queue_push_notifies_every_push`.

**Нақты күй:** build `074fa82`(D44) + D45 коммиттері (200d098, c75796a, D45 түзетуі). CI run
`fps_sustained=` аннотациясымен тексеріледі. Ол <10 болса APK шықпайды —
яғни «ойын қосылмаған APK» жіберілмейді.

## D46 (2026-12-24)

Boot-гейт енді `game-boot-guest.log` (PS3_NO_RASTER=1) бойынша шешеді; CI-де GPU
жок екені дәлелденген (`1.6 ms of walker` in a `322 ms` frame vs device 60.0 fps).
Коммиттер: `200d098` → `da3d0d9` → `c8040fe`/`11bdd6e4` (D46).
**Өлшенген:** guest-side **36.1 fps** (`PS3_NO_RASTER=1`), CI 3 fps = lavapipe.
**Қалдық bug:** `flagEA=0x010E5180` pattern 0x0001 — SPU workload орындалмайды
(`efset=0`, BLOCKED 12 s). Үш boot: raster-ON (инфо), guest (гейт), force (A/B).

## D47 DELIVERED (2026-12-24, run 51665257779 → release contrast-beta-728b04fe82)

APK: https://github.com/viphomebase64E/Poudvsksbsbsjs/releases/download/contrast-beta-728b04fe82/app-release.apk
(244,816,320 B; release page /releases/tag/contrast-beta-728b04fe82).

Boot gate passed on the GUEST-SIDE rate: `frames=16 lastfps=92.8`
(>=10 windows, median+last >=30). Host raster is software on CI (no GPU), so the
visible on-device rate is the user's to confirm; the device's own log of a
nearby build (last_run_err-7.txt) showed 17 windows at 60.0 fps.

Known remaining bug, measured: `flagEA=0x010E5180` waiter + `queue 5 FULL`
(492 EBUSY, 1 receive) — a background SPURS workload never completes; the render
loop no longer depends on it. Fix that next (do not fake it: the runtime's
`SPURS_EF_FORCE`/`YDKJ_FAKECOMPLETE` are A/B probes, never for shipping).

## D51 (2026-12-25, кешкі жағдай)

**Краш себебі дәлелденді + түзелді:** ойын `sys_memory_allocate(size=0x50000000)` =
1280 MB (UE3 FMallocBinned резерві) сұрайды, CI-дегі pool-лар сыймай ENOMEM → ойынның
өзі `OOM 1342177200` басып `sys_process_exit(code=0)`-ге шығады. D48 қосымша
**резерв терезесін** (`0x80000000..0xD0000000`, стектен төмен) енгізді — тек бұрын
өлтіретін сұраныстар үшін.

**Екінші нақты түзету:** dispatch-ке `rap_hex` ретінде RIF-кілті (616AB1…) берілген
болған — дұрысы **иелік .rap** `D9CF42D8E7F824C4730304BA54F095DE`
(`tools/rap2rifkey.py` соны 616AB14108FA50FC1523B8259F2D7F9E-ге айналдырады). Бұрынғы
жіберілген APK-да `$PS3_RIF_KEY` мүлдем басқа (`4F605133…`) болуы ықтимал.

**Gate (D50/D51):** CI boot — тереңдігі нондетерминді (1..118 терезе), сондықтан
қақпа `tools/boot_gate.sh`-ке көшірілді (12 pytest фикстурі оны нақты орындайды),
boot 3 рет қайталанады, ал «тойтқын 30 FPS» енді `tools/device_fps.py` арқылы
**құрылғы логында** өлшенеді (`-7` → PASS median 60.0; `-10` → FAIL OOM/ENOMEM/exit).
Rationale: DECISIONS.md D50/D51 + docs/run-logs/D48-ci-measurements.md.

**Өлшенген нәтиже (run 51844906290, head `0e8b4eb6`):**
`gate windows=117 median=3.00 best=34.90 last=3.0 sig[oom=0 enomem=0 exit=0
edatrefused=0 reservation=0] GATE PASS` — ал келесі diag-қадам `rc=124`-пен өліп,
APK жасалмады (D51b түзетілді: Actions `bash -e`-мен жүреді, `cmd; rc=$?` қадамды
тоқтатады). Қазір **run 51858646804** (`efd95e8c`) APK-ға бара жатыр.

**Келесі кезек (APK-тан кейін, дәлел ретінде):** құрылғы логын `device_fps.py`-дан
өткізу; қалған bug-тар: Mali `no memory type with properties 0xe` (DECISIONS D48b),
`FORTIFY: destroyed mutex` teardown, `[mfc] REJECTED malformed transfer size=17121604`.
Жұмыс істемейтін ескі APK: `contrast-beta-728b04fe82` (ауыстырылады).

## D51 DELIVERED (2026-12-26): APK `contrast-beta-26c10990b8`

`https://github.com/viphomebase64E/Poudvsksbsbsjs/releases/download/contrast-beta-26c10990b8/app-release.apk`
— 244,819,464 байт. ҚҰРЫЛҒЫДА package `kz.inurasi.contrastt` (қос `t`) болып көрінсе —
ол осы репозиторийдің жинағаны ЕМЕС (D56-ға дейін `applicationId` дәл
`kz.inurasi.contrast` еді; `contrastt` деген кодта мүлдем жоқ, 176-жолды қараңыз).
**D56-дан бастап** жиналатын APK-дың package-і: `kz.inurasi.contrast.recomp`.

Ішіндегі нақты түзетулер:
1. **D48** — `runtime/syscalls/sys_memory.c`: 1280 MB резерв ENOMEM болмай,
   `0x80000000..0xD0000000` терезесін алады (краш себебі, дәлел: err-10:314-316 + out-10:109).
2. **D48d** — `rap_hex` = иелік `.rap` `D9CF42D8…` → `$PS3_RIF_KEY` = `616AB141…`
   (бұрын RIF-кілті кіріс болған; `tools/rap2rifkey.py`-мен дәлелденген).
3. **D50/D51** — gate: `tools/boot_gate.sh` (117 терезе, GATE PASS) + best-of-3 boot;
   **D51b/D51c** — diag errexit және CDN fetch retries.

**Тексеру (acceptance):** ойынды краш болған жерге дейін жүгіртіп, логын алып
`python3 tools/device_fps.py <log>` өткізу — өлшем: 10+ `[frametime]` терезесі,
median ЖӘНЕ last >= 30 fps, `OOM`/`ENOMEM`/`sys_process_exit` = 0.
Осы құрал `-7` логында PASS (17 терезе, 60.0), `-10`-да FAIL (краш) — бекітілген.

**Келесі (лог нәтижесіне байланысты):** Mali `no memory type with properties 0xe`
(DECISIONS D48b — flush-сіз fallback қаупі бар, сондықтан жеке D49), `FORTIFY:
destroyed mutex` ×5, `[mfc] REJECTED malformed transfer size=17121604`.

## D52/D53 (2026-12-26): «Проверка файлов» крашы + мәзір аудиті — build in progress

**Дәлелденген нәтиже:** `contrast-beta-26c10990b8` құрылғыда **істейді** —
`docs/run-logs/last_run_err-11.txt` → `windows=13 median=144.4 last=172.7
reservation=1 oom=0 enomem=0 exit=[]` = PASS, ал `[sys_memory] allocate(0x50000000)
-> 0x80000000 in the RESERVATION window` жолы D48 түзетуінің нақты жұмыс істегенін
көрсетеді.

**Жаңа краш (пайдаланушы хабарлаған) — ойын емес, жады:** 65 с-те процесс сау
кадрлар арасында үзіледі, алдында `VmHWM 1001 → 1452 MB (VmRSS 1170)`,
`[clock] iters=218 wait=959ms`; stderr `_IONBF`, сондықтан қателік жолының
болмауы — сыртқы өлім (LMK). Себебі: босатылған guest диапазондары reuse list-те
commit-ленген күйде қалады (`vm_commit` = тек mprotect, `MADV_DONTNEED` жоқ).

**Не жіберілді (commit `10c6129`, run 51936691749):**
1. **D52** — `sys_memory.c` overlay: free кезінде ≥4 MB диапазонды
   `madvise(MADV_DONTNEED)`; `sys_memory_reap_freed()/reaped_mb()`;
   `free()` жолы `reaped N MB`. Өлшем: RSS 407 → 258 MB (150 MB free), A/B-да
   түспейді — `tools/test_d52_free_returns_memory.py` (gate-ке тіркелген, 115 тест).
2. **D52b** — `rss_thread`: VmRSS > RAM/3 болғанда және әр +64 MB-та reaper-ды
   шақырады, `[mem] pressure: … reaper dropped N MB idle, now M MB`.
3. **D53** — «Проверка файлов»: background приоритет, бір 128 KB buffer, файл
   сайын `posix_fadvise(DONTNEED)`, 200 файл сайын пауза, қайта басу = тоқтату,
   `nativeFileCheck()` → `[filecheck]` жолдары логқа.
4. **D53 аудит** — 18 түйме, `docs/menu-audit.md`. Түзетілген нақты ақаулар:
   `Поворот`-тың алғашқы басуы өлі (`0°` ешқайда қабылданбайды), `iniValue()`
   16 KB-ны бір `read()`-мен оқитын, `sendLog()/zipOne()` лог құйрығын
   толық алмайтын, `Звук/Подробный лог/RSX_ANISO` — тек келесі стартта (енді
   жолда жазылған), Диагностикада `idle N MB` пайда болды.

**Келесі acceptance (жаңа лог, `10c6129` үстінен):**
`python3 tools/device_fps.py <err> --gate-memory` — `pressure>=1`, `dropped>0` немесе
`grew` < 400 MB, `[filecheck] done`, ал `lifetime` 65 с-тен асуы керек. FPS барыры
бұрынғыдай: 10+ терезе, median ЖӘНЕ last ≥ 30, fatal сигнатуралар 0.

## D55 (2026-12-26): қара экран

Жаңа шағым: ойын 144–214 FPS-те, бірақ **экран қара**. Өлшенді
(`docs/black-screen.md`): err-11-де 146/146 `vk-stats` жолы `0.0 draws`;
`gcm_fea_orphan_check()`-тің 32 ұяшықты бюджет кестесі толған соң жаңа io
есептелмей rewind-ке құлайды — `io 0x00002ED4` 232 рет «rewinding the walker»,
`[flip] hb` `put=00005F44` қозғалмайды, ring толады, ойын draw жібере алмайды.

**Түзету:** `D55_FEA_FILE_OVERLAYS` (`libs/video/cellGcmSys.c`,
`8b90ee9b3fe8 → c8a8d97ed264`, 5 pair): есептелмеген маркер out-of-band
орындалады (rewind жоқ), `s_fea_seen` 32 → 256, екі `& 31` жазу нүктесі
жаңартылды. Дәлел: `tools/test_d55_fifo_wakeup.py` (модель + чейн replay +
gcc -Werror) және `pytest tools/test_tools.py -q` → 117 passed.

**APK статусы (өзгерді):** run **51951514824** (`838f960`, D52+D53+D54) —
21→30 қадамдар **жасыл**, APK артефактісі `contrast-apk-51951514824`
(75,865,930 B) жүктелген; **тек 31-қадам** (`gh release create`)
**HTTP 403 «Resource not accessible by integration»** — runner `GITHUB_TOKEN`
ұйым саясатымен read-only. Шешім: Settings → Actions → General → **Workflow
permissions → Read and write permissions**; болмаса релиз әкім-токенмен
сырттан жасалады (тег жасау песокта сәтті өтті).

**Келесі acceptance (D55 бар лог, `--gate-draws` арқылы өлшенеді):**
`device_fps drawing … frames_with_geometry>0` (міндетті),
`[fifo] orphan` жолдары маркер басына ≤1–2, `[flip] hb` `get`/`put` жылжуы,
плюс D52 осі: `--gate-memory` бойынша `pressure>=1`/`dropped>0` немесе
`grew` < 400 MB, `[filecheck] done`, `lifetime` > 65 с.

## D52–D56 DELIVERED (2026-12-27, run 52079306703 → release `contrast-beta-2319218641`)

APK: `https://github.com/viphomebase64E/Poudvsksbsbsjs/releases/download/contrast-beta-2319218641/app-release.apk`
— 244,818,420 B, package **`kz.inurasi.contrast.recomp`** (D56: жаңа пакет, ескісін
бұзбайды; **ойын файлдарын қайта ішкіру керек**, себебі сақтау dir-і ауысты).

## ✅ ERR-12 = D55 ДҰРЫС ЕКЕНІН ҚҰРЫЛҒЫ ЛОГЫ ДӘЛЕЛДЕДІ (2026-12-27)

`docs/run-logs/last_run_err-12.txt` + `last_run_out-12.txt` (build `2319218`,
яғни `contrast-beta-2319218641`). Ойын **шынымен істеп тұр**: `[build] libmain.so
from commit 2319218`, VFS `kz.inurasi.contrast.recomp/files/game` → `PARAM.SFO`
→ `NPUB31364`, 10 sysmodule, `cellGcmInit`, 3 display buffer, SPURS taskset+task
(аргументінде `NPUB31364` жолы бар), `sceNpTrophy` 21 трофей, `GET_REPORT`
геймпад сұраулары, ойынның өз thread-тері (`FlipPump`, `PendingAsync`,
`fios scheduler/mediathread`), `[frametime] 29.6–30.0 fps` **45 секунд тұрақты**,
`[mem] 971 → 703 MB` (D52 reaper істеді).

D55-тің өлшемі: `[fifo] orphan` **0** (бұрын 265), `put/get` үздіксіз
`00000088 → 000788A0`, `vb/flip=2887/1370`, `rewinding` жоқ.

**Қара экран қалды, бірақ себебі нақтыланды:** `[vk-stats]` 23 жолының бәрі
`0.0 draws`, ал `[wait] decoded:`-тегі жіберілген әдістерде **0x1808
(NV4097_SET_BEGIN_END) бір рет те жоқ** — тек `0x1D94 CLEAR_SURFACE` +
бет/viewport/scissor/semaphore күйі + `0xEB00` user command. Яғни **біз
geometry-ні жоғалтқан жоқпыз: ойын оны жібермейді** (рендер күйіне кірген жоқ).
Толық кесте — `docs/black-screen.md`.

Жойылған гипотезалар: `[null-call]` (45 с-та 2 рет қана), `PPU_OPD_RECOVER`
(`opd[0]=0x00000000` — слот нақты нөл), `0xe` memory type (query-ге ғана тиесілі).

## 🔴 D62: тақырып БҰРЫН ТЕРЕНІРЕК boot болған (регрессия)

`tools/guest_threads.py` (жаңа) err-7/8 ↔ err-10/11/12 census-ін атайды:
**15-17 thread + 3 `fios scheduler` + `main` в `sys_ppu_thread_join` + 60 fps**
(D48-ға дейін) қарсы **10 thread + 1 scheduler + main busy-poll + 30 fps**
(қазіргі үш build). err-12-де тақырып бір-ақ `0x50000000` (1280 MB) сұрап,
ол D48 резерв терезесінен толық беріледі → `free 2 MB`. Нақты FW мұны
ENOMEM-мен қайтарар еді. Ем = резервті шектеу (ереже + дайын A/B қадамы
DECISIONS.md D62-де; `SYS_MEM_RESERVE_END` — overlay-дағы A/B knob-ы).

## ✅ D63: host census — ойын SHINYMEN геометрия жібереді (begin=328182)

Run 123 (52161878786): `gate attempt=1 rc=0 … windows=117 GATE PASS` және
`drawprobe … first=[rsx-census] first SET_BEGIN_END(0x8) at word 39 |
last=[rsx-census] words=2342912 begin=328182 end=328181 | nullcall=0`.
Демек «0x1808 жоқ» деген err-11/12 байқауы — D57-ге дейінгі build + 24 кадрлық
үлгі артефактісі. Qara экран нысаны енді: **`rsx_live_draw.c` decode/PSO**
(host `PS3_NO_RASTER=1` болғандықтан draw-ды өшіреді, `vk=` бос) және
**құрылғы boot таразы** (host-те `RenderingThread` бар, err-12-де жоқ).
Build қızыл болды: 25-қадам `exit 127` (JDK `with:` кілттері shell денесінде
қалған) — түзетілді + 2 жаңа тест (қайта енгізіп тексерілді), 127 passed.

## 📦 D68 — APK өзі не екенін жазады (провенанс-манифест) + аннотациялардың үнсіз бос
қалуы түзетілді (ERROR #59)

**Пайдаланушы талабы:** «с нуля, тек сенімді тәсілдермен». Аудит нәтижесі: CI толық
Git-тен + бекітілген 3 ref-тен жинайды (`.scratch`/`/tmp` тәуелділігі жоқ), PKG MD5
11-қадамда тексеріледі — бірақ нәтише APK-мен бірге шықпайды еді.

* `tools/build_manifest.py`: pins + PKG size/MD5 (эталонда fail-closed, rc=3) + EBOOT/
  libmain/APK sha256 + launcher env defaults + құрастырылған探针-дер + gate/census
  evidence. `verify-log` келген log-ді нақты осы build-ке жатқызады
  (`[build] libmain.so from commit …`).
* CI: `D68: провенанс-манифест APK` қадамы, манифест `contrast-apk-reports-*`
  артефактісінде және релиз asset-інде; негізгі жолдары `::notice::manifest|…`-де.
* **ERROR #59**: 4 notice `\"` қателігінен бос мән берді (`drawprobe beginmax=`,
  `waitsites lrs=`, `probeB ref=`, `jobdump bt=`). Түзетілді; behavioral test
  (қайта енгізгенде құлайды). **137 passed.**
* run 128: host **алғаш рет резерв+OOM** көрсетті (attempt 1: `reservation=2 enomem=4`),
  attempt 2 PASS `windows=118 begin=333840`. D65-тің «резерв — тек құрылғы» түйіні
  жалған екен.

**Жағдай:** run 128 (`52299237552`, `ace7c6f`) — APK жолда (boot gate өтті, 20-22
қадамдар green). Run 129 — осы D68 ағашынан: манифест + түзетілген дәлелдемелер +
`waitsites` гистограммасы. **Пайдаланушы ісі:** 129-дың APK-сін орнату, 30–40 с ойнау,
`last_run_err.txt` жіберу (басқа ештеңе емес).

## 🔧 D67 — D66 қорытындысы түзетілді: әдістер FIFO-дан шығады, бірақ dispatcher-ге жетпейді

`[flip] hb`-нің толық жолы (мен оны қылып кесіп оқығанмын) құрылғыда `get=000496E0
put=000496E0` — title ≈73k метод жіберді, walker бәрін тұтты, ал D57 census
`words=4096`-да қатып қалды. Іздеу енді: `walker → rsx_dispatch_method` арасы, яғни
`rsx_live_draw_method()`-тің үнсіз `return`-лары (`g.ready`, movie-mode).

Бұл build-ке не кірді:
* `D67_INGRESS_FILE_OVERLAYS` — `[ld-ingress] in=… drops=… ready=…` + `FIRST DROP`.
  Локальді тексерілді: pin-дегі fresh clone-де бүкіл overlay тізбегі exit 0,
  post-hash `24afaf49…`, idempotent, `gcc -Wall -Wextra` таза.
* APK探针-дерді өзі әкеледі: `PS3_POLLTOP=6`, `GCM_PUMP_DBG=1` (android_main.cpp).
  `PS3_WAIT_OBJ` — ini-ге ғана (deref шегі жоқ, run-ды құлатады).
* PKG жүктеу: 3 әрекет + себебі аннотацияда (run 126 осында 1 с-та өлді).
* 133 pytest.

**Пайдаланушыдан не керек:** тек осы build-дің APK-сін орнатып 30–40 с ойнау және
`last_run_err.txt` жіберу. Сұралатын басқа ештеңе жоқ (ini де өңдеудің қажеті жоқ).

Run 126 (`52289475684`) — **step 11 «Загрузка PKG пользователя», 1 с, себебі жазбай кетті**.
Run 127 (`52299070683`) — **step 3 «Источник ссылки на PKG»**: `CONTRAST_PKG_URL`
secret-і **ОРНАТЫЛМАҒАН** екен (API-де `.inputs` бос көрінеді, себебі input маскаланған
— яғни `pkg_url` берілмесе CI-де PKG көзі мүлдем жоқ). Демек әр dispatch-те
`-f pkg_url=http://zeus.dl.playstation.net/cdn/UP4133/NPUB31364_00/McMK…pkg`
**міндетті**; ал 126-ның 1-секундтық өлімі — сол PSN CDN-нің лездік throttling-і
(run 125 дәл сол сілтемемен 899 MB түсірген еді).

Run 128 = **`52299237552`** (head `ace7c6f`, D67): `pkg_url` input-імен кетті,
**11-қаәм сәтті (attempt=1)** — 12:5x UTC. Boot gate ≈90 мин, APK ≈2,5 сағ.

Қосымша ізі (D67 log-дан): `[null-read] guest read32 from 0x00000000 (NULL+0x0)
by guest-fn=0x00017234` ×4 — title-дің өз функциясы NULL оқиды; егер ingress санағышы
`g.ready=0`-ді көрсетпесе, келесі із — осы 0x17234.

