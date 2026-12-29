# Қара экран: FIFO walker livelock (D55)

## Шағым
`contrast-beta-26c10990b8` (D48дан кейін) ойын **144–214 FPS-те** жүгіреді, бірақ
экран **қара** (пайдаланушы: «ойында қара экран ғой, қақпасы»).

## Логтағы із (docs/run-logs/last_run_err-11.txt)

| Белгі | Сан | Мағынасы |
|---|---|---|
| `[vk-stats] … 0.0 draws` | **146 / 146** | бір де үшбұрыш жіберілмеген — кадр тек `CmdClearColorImage 2.0` |
| `[fifo] orphan FEAD … rewinding the walker` | **265** | walker бұрылыс маркерін «көріп, айналып өтті» деп санайды |
| — соның **232**-сі `at io 00002ED4` | get үнемі `00005DD8` | бір маркерде **құлыпталған** |
| `[fifo] orphan FEAD … keeps being skipped` | **32**, io әрқайсысы бір рет | `0x1C4, 0x32C, 0x4A4 … 0x2D6C` (қадам 0x168) |
| `[flip] hb` | **put=00005F44** — соңғы 23 семплде бірдей (t≈20s → 65s) | ойын producer-і ring толып **қозғалмай қалды** → бір де draw шықпады |
| `[flip] hb` get мәні | 0x4368 → 0x3340 → 0x5218 → 0x3050 → … | walker артқа-алға секіреді: **нақты прогресс жоқ** |

**32 саны кездейсоқ емес:** `gcm_fea_orphan_check()`-тегі кестелер дәл 32 ұяшық —
`static u32 dead[32]; static u32 tri_off[32]; static u8 tri_cnt[32];`.

## Себебі (кодта)

D40 әр orphan маркерге **2 rewind** бюджетін берген еді. Бірақ бюджет екі жерде
ұсталатын:

```c
for (k in 0..32) { if (dead[k]==off+1) {state=1;break;} if (tri_off[k]==off+1){slot=k;break;} }
…
if (state == 0 && free_slot < 32) { tri_off[free_slot] = off+1; tri_cnt[free_slot] = 1; }
if (state == 2) { …give-up… }
fprintf("… rewinding the walker to it"); s_fifo_getoff = off; return;
```

`dead[k]` **тек `tri_off[k]` табылған жағдайда ғана** жазылады. Демек кесте толған соң
(ойын әр кадрда жаңа маркер orphan етеді — 32 кадрда толады) жаңа io:

1. `tri_off`-те жоқ → бюджет сұралмайды;
2. бос ұяшық жоқ → `free_slot == 32` → **ешнәрсе тіркелмейді**;
3. `state` 0 күйінде қалады → **rewind** → `return`.

Келесі drain pass-та дәл солай. Яғни 33-маркерден бастап бюджет мүлдем істемейді:
walker мәңгі `io 0x2ED4`-ке қайтады, `get` қозғалмайды, ойынның producer-і
(`put=0x5F44`) ring-ге жазалмай бұғатталады, ал видео жағы **ешқандай draw алмайды**
→ қара экран, FPS жоғары (себебі кадр — тек clear).

Яғни тізбек: **бюджет ұмытылды → walker мәңгі қайтады → ring босайды → `put`
тұрып қалады → ойын бірде-бір draw жібере алмайды → экран қара, ал FPS жоғары**
(FPS санайны — тек clear кадрлары).

Бұл D30 тізіміндегі «endless rewind would pin the drain» ескертуінің нақты нұсқасы:
D30 бір ғана `(last_off, tries)` жұбын ұстаған, D40 32 ұяшыққа көшірген — бірақ екеуі де
**толған кезде** ақауланады.

## Түзету (D55, overlay: `libs/video/cellGcmSys.c`, 8b90ee9b → c8a8d97e, 5 pair)

1. **Есептелмеген маркерде rewind жасалмайды:** ұяшық табылмаса — `state = 2`, яғни
   сол маркердің flip-і D40-дің out-of-band жолымен **орындалады** (flip жоғалмайды,
   `s_flip_pending`/`s_flip_request_count`/prepared-күй жаңарады) және walker
   артқа қайтарылмайды → drain жылжиды.
2. **`s_fea_seen` сақинасы 32 → 256** (`FEA_SEEN_N`): «бұл маркердің flip-і орындалды»
   деген хатта 32 жазбадан асып кетсе, ескі жазбалар шығып қалып, сол io қайтадан
   «көрілмеген» болып, recovery қайта қаруланатын (дәл осы кластағы ақау).
   Екі жазу нүктесі де (`& 31` → `& (FEA_SEEN_N - 1)`) жаңартылды.
3. **Бюджет логикасы нақтыланды:** `slot` табылса ғана `++tri_cnt`, ал `dead[]`
   тіркеумен бір жерде жазылады — кесте толған/бос жолдары енді бір-бірімен
   шатыспайды.

## Дәлел (тек CI емес — лог сандары)

`tools/test_d55_fifo_wakeup.py` C кодындағы кесте есебін дәл қайталайды (claim →
cnt → dead → give-up → `s_fea_seen`) және логтағы io тізбегін (0x1C4 + 0x168·n, 40
маркер, 20 drain pass) береді:

```
pre-D55 rule : rewinds=192 giveups=32 untracked-rewinds=160
D55 rule     : rewinds=32  giveups=40 untracked-rewinds=0
```

- pre-D55: алғашқы 32 маркер = 1 rewind + 1 give-up (логтағы 64/32 санақ), қалғаны
  **pass сайын шексіз** — pass-тарды 2 еселегенде pinned rewind те 2 еселенеді
  (тестте тексерілген) — логтағы 232 жол — «қанша тұрса, сонша»;
- D55: `untracked-rewinds = 0`, rewind саны уақытқа тәуелсіз тұрақты, overflow
  маркерлері бір pass-та out-of-band шешіледі.

Сондай-ақ overlay чейні нақты fork дерегінде қайта ойнатылды
(RUNTIME → HLE_RUNTIME → FAILCLOSED1..4 → 11 → 12 → D55), хештер сәйкес,
функция бөлігі `gcc -Wall -Wextra -Werror -fsyntax-only` арқылы өтті.

## Не күтеміз (келесі құрылғы логы)

```
python3 tools/device_fps.py <err> --gate-memory --gate-draws
```

D55c: `--gate-draws` — «барлық кадр `0.0 draws`» болса, жүгіру **FAIL** болады
(бұрын fps осі мұны мүлдем көрмейтін: 144–217 fps + қара экран = PASS). Терезе сайын `device_fps drawing vk_frames=… max_draws=…
frames_with_geometry=…` жолы әрқашан басылады, сондықтан ескі fixture-лердің
үкімі өзгермейді, бірақ санды логтан бірден көруге болады.

- `[fifo] orphan FEAD` жолдары **аз** болуы керек (маркер басына ≤1–2), ал
  «keeps being skipped — performing its flip out-of-band» жолы io-ды қайталамауы тиіс;
- `[vk-stats] … N.M draws` **нөлден шығуы** керек — қара экран-ның нақты өлшемі;
- `[flip] hb` жолдарында `get` мен `drained` жылжуы керек (`get=00002ED4` мәңгі қалмауы);
- D52/D52b жады осьі (`reaped`, `pressure`, `[filecheck]`) бұрынғыша.

FPS бұрынғыдан төмендеуі мүмкін — себебі бұрын «FPS» тек clear кадрларын санаған.

## Екінші гипотеза: Mali-дің `0xe` memory type — **ЖОҚ** (дәлелденді)

err-11 логының 27-жолы: `[rsx engine/vulkan] no memory type with properties 0xe
among types 0x3; the device has: 0:0x7 1:0xb 2:0x11`. Бұл «draw-лар осыдан түспейді»
деуге өте қолайлы көрінеді — бірақ көз-кодта тексерілді:

- `rsx_vulkan_engine.c:710 mem_type()` — `props & want == want` (суперсет) істейді,
  ал `mem_alloc()`-та `want` тек үш мәнмен келеді: `GPU_MEM=0x7`, `HOST_MEM=0x6`,
  `DEVICE_LOCAL=0x1` (861, 1122 жолдар);
- `0xE` = `READ_MEM` (`HOST_MEM | HOST_CACHED`) — ол **екі жерде** қолданылады
  (`rsx_vulkan_encode.inc`): 1713 readback (алдында `HOST_MEM` fallback-і бар ✓)
  және **2293 `s_qbuf[i]` — query buffer, fallback-сіз**;
- Mali-G57 types {0x7, 0xb=DL|HV|CACHED, 0x11} — ешқайсысында `HOST_COHERENT +
  HOST_CACHED` бірге жоқ, сондықтан `0xE` сұранысы шынымен жеңіледі.

Демек бұл ақау **query-лерді өлтіреді, draw-ларды емес** — логтағы `0.0 queries`
сонымен сәйкес (ал `0.0 draws` мыңдаған кадрда басқа нәрсе). Келешекте
(D57-кандидат): 2293 жолға дәл readback-тегідей `HOST_MEM` fallback-ін қосу —
статистика қалпына келеді, бірақ қара экранды түзетпейді.

## Маңызды: D55 — жеткілікті емес болуы мүмкін (лог айтады)

Пайдаланушы сұрағына нақты жауап: **бұрынғы жиналған APK-лардың бірінде де сурет
көрінген емес**. Логтар да соны айтады — `0.0 draws` тек err-11-де емес:

| Fixture | `[vk-stats]` жолы | draw-бар жол |
|---|---|---|
| last_run_err-7.txt | 90 | **0** |
| last_run_err-10.txt | 3 | **0** |
| last_run_err-11.txt | 146 | **0** |

Ал err-11-де **бірінші** `[vk-stats]` жолы (363) FIFO құлыпталуынан (`put`
0x5F44-те тұрып қалған 719-жол) **бұрын** келеді — яғни ойын бірінші кадрдан бастап
ешқандай геометрия жібермеген. D55 сол drain-ді құлыптайтын **нақты, өлшенген**
ақауды алып тастайды (ол түзелмесе экран мәңгі қара болар еді), бірақ лог
геймдеңнің render-цикліне мүлдем жетпегенін де көрсетеді: `[waitprof]` 429 жол,
`stallmap`-те `worst_wait=575s`, `queue 5 FULL`, `efset=0` — бұл D45/D46
(SPURS/SPU job) отбасы.

Сондықтан D55-ден кейінгі алғашқы логта **екі нәрсе** оқылады:
1. `frames_with_geometry>0` болса — экранда сурет бар, FIFO құлыптауы себеп болған;
2. `0.0 draws` күйінде қалса — келесі нысана — ойынның render-ге жетпеуі
   (`spurs`/`wait` осі), ал `--gate-draws` мұны CI/лог үкімі ретінде бірден
   көрсетеді (D55c).

## D57: келесі лог «кім draw жібермеді» деп жауап береді

D55 drain-ді босатады, бірақ `0.0 draws` ешқашан бірінші кадрда-ақ болған — демек
екінші блокер бар, ал бар логтар екі нәрсені ажырата алмайды:
ойын `NV4097_SET_BEGIN_END` мүлдем жібермеді ме, әлде біз алып, тастадық па.

`rsx_dispatch_method()` — FIFO-дың **әр сөзі** өтетін жалғыз нүкте, ал
`SET_BEGIN_END` (0x1808, arg=примитив; 0=end) — draw туғыза алатын жалғыз метод.
Сол жерге санақ қосылды (`D57_CENSUS_FILE_OVERLAYS`,
`18e6ac53 → 2459e767`, 1 pair, `libs/video/rsx_dispatch.c`);
**D70 amended this: the census now also reports its block composition and the patched
hash is `260ac4f13780…` (base unchanged). `test_d57_draw_census_is_registered_and_reports_begin_end`
compiles and RUNS the block, asserting the exact line
`[rsx-census] words=4096 begin=4095 end=0 blk_prims=4095 blk_methods=1 top=0x1808x4095`**:

```
[rsx-census] words=4096 begin=4095 end=0
[rsx-census] first SET_BEGIN_END(0x3) at word 1
```

Оқу ережесі (таңбалаушы символдармен емес, бір санмен):

| Келесі құрылғы логы | Мағынасы | Келесі түзету |
|---|---|---|
| `begin=0`, `words` өседі | ойын **примитив жіберген жоқ** — render-ге жетпей тұр | SPURS/wait осі (`efset=0`, `[waitprof]`, `[null-call]` lr=0x000178C4) |
| `begin>0`, бірақ `[vk-stats] … 0.0 draws` | ойын жіберді, **біз түсіріп қалдық** | draw жолы: `rsx_live_draw.c` decode/PSO скаты |
| `words` мүлдем басылмаса | FIFO walker жүрмейді | D55-тің өзін қайта тексеру |

Тексерілді: толық чейн таза форк дерегінде қайта ойнатылды (lands on
`260ac4f1…` (D70; бұрын `2459e767…`), `cellGcmSys.c` D55 күйінде `c8a8d97e…`), енгізілген блок
`gcc -std=gnu17 -Wall -Wextra -Werror` арқылы өтіп, **нақты істейді**
(alғашқы `SET_BEGIN_END` бірден хабарланады) — `test_d57_draw_census_…`.

## err-12 (build 2319218 = D55+D56): ойын істеп тұр, FIFO ағып тұр, бірақ draw жоқ

Бұл — D55 орналған алғашқы құрылғы логы. Бірінші blocker **шешілген**:

| Өлшем | err-11 (D55-ге дейін) | err-12 (D55) |
|---|---|---|
| `[fifo] orphan … rewinding` | 265 (232-сі бір `io`) | **0** |
| `[flip] hb … put=` | `00005F44` мәнінде құлыпталған | `00000088 → 0002F268` үздіксіз |
| `vb/flip` | — | `1128/535` өседі |
| `[frametime]` | 144–217 fps (холдинг) | **29.6–30.0 fps**, 45 с — тұрақталған цикл |
| `[mem]` | — | 971 MB → 703 MB (reaper істеді) |

Ойын шынымен қосылған: `PARAM.SFO` → `NPUB31364`, 10 sysmodule, `cellGcmInit`,
3 display buffer, `FlipPump`/`PendingAsync`/`fios scheduler`/`fios mediathread`
тақырып-аттары, SPURS taskset+task, `sceNpTrophy` 21 трофей, `GET_REPORT`
(геймпад сұрауы), `cellGcmSetPrepareFlip` 22/с.

**Қалғаны — екінші blocker:** 23 `[vk-stats]` жолының бәрінде `0.0 draws`
(`CmdClearColorImage 2.0` — тек тазарту). Демек маркерлер ағып, flip орындалады,
бірақ примитив келмейді.

Жойылған гипотезалар (err-12 дәлелімен):

- `[null-call]` — 45 секундта **2 рет** қана (шегер 4/таза) → тұрақты ақау емес;
- `PPU_OPD_RECOVER` — лог `r12(opd)=0x404600A8 opd[0]=0x00000000` дейді, яғни слот
  **нақты нөл**; рекуперация `opd[0] != 0` талап етеді → көмектеспейді;
- `0xe` (Mali memory type) — тек occlusion query-ге тиесілі (жоғарыда).

Шешуші сұрақты D57 санағы жабады (`[rsx-census] begin=`), ал оны **менің**
тексеруім үшін Linux host boot анықтамалыққа шығару керек еді — D58.

## err-12-дегі кадр ағыны: жіберілетін әдістердің тізімі (0.0 draws-тың себебі)

`[wait] decoded:` жолдары FIFO-дан шынымен оқыған сөздерді басады (форматы:
`<байт саны><әдіс>@<оффсет>`). err-11 (33 кадр) және err-12 (24 кадр) үшін қайталанатын
әдістер:

| Әдіс | Аты (`rsx_commands.h`) | err-12 жиілігі |
|---|---|---|
| 0x018C / 0x0194 / 0x0198 | NV4097_SET_CONTEXT_DMA_COLOR_B / COLOR_A / ZETA | 23 |
| 0x0200 / 0x0208 / 0x0220 / 0x022C / 0x0280 | SURFACE_CLIP_HORIZONTAL / SURFACE_FORMAT / COLOR_TARGET / PITCH_Z / PITCH_C | 23 |
| 0x0394 | SET_CLIP_MIN | 23 |
| 0x08C0 | SET_SCISSOR_HORIZONTAL | 23 |
| 0x0A00 / 0x0A20 | SET_VIEWPORT_HORIZONTAL / VIEWPORT_OFFSET | 23 / 46 |
| 0x0A70 / 0x0A74 | SET_DEPTH_MASK / SET_DEPTH_TEST_ENABLE | 23 |
| 0x1D6C / 0x1D70 / 0x1D88 | walker ұстайтын semaphore/label жолдары | 46 |
| **0x1D94** | **NV4097_CLEAR_SURFACE** | 23 |
| 0x1800, 0x0064/0x0068/0x006C, 0x0100, 0x01B4, 0x02B8, 0xEB00 | context DMA / user command | 23..46 |
| **0x1808** | **NV4097_SET_BEGIN_END — бір рет те жоқ** | **0** |

Яғни тақырып әр кадрда **тек тазарту (CLEAR_SURFACE) + бет/viewport/semaphore
күйін** жібереді; `SET_BEGIN_END`, `0x1740+` (вертекс форматтары), `0x1C00+`
(текстуралар), `0x17FC` (шейдер жүктеу) — **мүлдем жоқ**. Сондықтан
`0.0 draws` — бізgeometry-ні түсіріп қалған жоқпыз, **ол жіберілмейді**.

Бұл D57 санағының `begin=0` тармағын құрылғы логынан-ақ растайды (CI Linux
boot-і run 122-де сол санды `drawprobe beginmax=` аннотациясымен қайталайды).

Қосымша: err-12 thread census`і` — `main` (tid 1, `sys_timer_usleep` 645/с ×132 мкс),
`PendingAsync` (tid 2), `FlipPump` (tid 3 — ойынның өз аты), `fios mediathread 2/3/4`
және `fios scheduler 1` (tid 6-9, `sys_lwcond_wait` ~880/с ×1,1 мс — бұлар **істеп
тұр**, өлі емес). **Рендер ешқайда жоқ**: тақырып өз геометриясын жіберетін
күйге әлі кірген жоқ — parked стектер `func_008AD00C+0xF8 → func_008B93FC+0x30`
(6 рет) және `func_008B0958+0x1F8`, `func_008B07F4+0x100`.

Демек келесі нысана — сол `0x008AD00C`/`0x008B0958`/`0x008B07F4` нүктелері не
күтіп тұрғаны (CI disassembler-мен атайды), ал `queue 5 FULL / evrecv q=5=1`
жұбы — кім осы кезекті оқымайтынын көрсетеді.

## err-12 жады: reaper 0 MB түсірді (түзету)

```
[sys_memory] free(0x4E200000) size=0x440000 (live=226 MB, free 4 MB in 1 blocks, reaped 4 MB)
[mem] VmHWM 971 MB, VmRSS 971 MB
[mem] pressure: VmRSS 971 MB >= 929 MB (device 2788 MB), reaper dropped 0 MB idle, now 971 MB
[mem] VmHWM 993 MB, VmRSS 761 MB
[mem] VmHWM 993 MB, VmRSS 703 MB
```

`971 → 703` — reaper емес (ол `dropped 0 MB` деп хабарлады); қысым шегінен кейін
RSS гость босатуымен түсті. D52 reaper дәлелі err-11-де (`dropped 300 MB`).

## err-12 device gate (D61, `tools/device_fps.py --gate-memory --gate-draws`)

`windows=9 median=29.7 last=29.7 best=30.0 frames=1343` + `note: ... IS the 30 fps
vsync cadence` + `memory samples=5 grew=307 MB reaped=4 MB pressure=1 dropped=0` →
**бір PROBLEM: `all 23 [vk-stats] frames report 0.0 draws`**. Яғни құрылғы логы
бойынша жалғыз кедергі — геометрияның жіберілмеуі (жоғарыдағы 0x1808 кестесі).

## Thread census (D61-құрал: `tools/guest_threads.py`) — err-7/8 ↔ err-12

`[GSTACK ... nid=0x........]` — рантайм басады; `tools/hle_nid_symbols.py`
ол NID-ті **хеш алдын-бейнесімен** атайды (sha1(name+salt) == nid), сондықтан
аты табылған әр функция дәлелденген.

| Лог | build | медиан fps | жасалған thread | `[flip]` |
|---|---|---|---|---|
| err-7 | (D48-ға дейін) | **60.0** | **15** (`main` parked in `sys_ppu_thread_join`) | 44 |
| err-8 | (D48-ға дейін) | — | **17** | 37 |
| err-10 | `728b04f` | — | **9** | 2 |
| err-11 | `26c1099` | 144.4 | 9 | 33 |
| err-12 | `2319218` | **29.7** | **9** | 24 |

err-12 census (толық): `1 main`(busy: 645 `sys_timer_usleep`/с) · `2 PendingAsync` ·
`3 FlipPump` (`cellGcmSetPrepareFlip`, `sys_timer_usleep` 33.5 мс = 30 fps) ·
`4 _SPU_printf_server` (`sys_event_queue_receive`) · `5 PoolThread`
(`sys_event_queue_receive`) · `6-8 fios mediathread 2/3/4` (`sys_lwcond_wait`) ·
`9 fios scheduler 1` (`sys_lwcond_wait`) · `10 TrophyInfo` (`sys_event_queue_receive`).

err-7-де **осының үстіне** `fios scheduler 4`, `fios scheduler 7`,
`fios mediathread 5/6/8/9/10` бар, ал `main` — `sys_ppu_thread_join`-де.
Яғни ескі build тақырыпты **CRI fio-ның 3实例-іне дейін** жеткізген, ал D48-дан
кейінгі үш build те **10 thread-те тоқтайды**. Бұл — қара экраннан бұрынғы
регрессия белгісі.

Себебі үміті (err-12 жолдары):

```
[sys_memory] primary window exhausted at 0x4E640000 -- continuing in 0x70000000..0x80000000
[sys_memory] allocate(size=0x50000000) -> 0x80000000 in the RESERVATION window 0x80000000..0xD0000000 (both pools exhausted; live=226 MB)
[sys_memory] allocate -> 0x4E200000 (reused; live=1508 MB, free 2 MB in 1 blocks)
```

Тақырып бір-ақ **1280 MB (0x50000000)** сұрайды — нақты PS3-те (256+256 MB)
мұндай сұраныс **ENOMEM** қайтарар еді; біз оны D48 резервация терезесімен
толық қандырамыз, терезе сол сұраныспен таусылады (`free 2 MB`), әрі қарай CRI
өз кезекті fio объектсін бөте алмайды. Яғни D48 «әрқашан бер» стратегиясы
ойынды жалған жолға салуы мүмкін.

Тексеру (CI-да, құрылғысыз): `SYS_MEM_RESERVE_BASE/END` — env knob-тары бар,
сондықтан келесі build-те екінші boot-ты **тарылтылған** резервациямен жүргізіп,
екі thread census-ті салыстырамыз (D62).

# D63 — host census: GEOMETRY ШЫНЫМЕН жіберіледі (err-12 grep-і — үлгілеу артефактісі)

Run 123 (`52161878786`, sha `aa5c256`), 21-қадам `gate attempt=1 rc=0 … GATE PASS`
(windows=117). Eң маңызды аннотация:

```
drawprobe beginmax= census=573
  first=[rsx-census] first SET_BEGIN_END(0x8) at word 39
  last =[rsx-census] words=2342912 begin=328182 end=328181
  vk= nullcall=0
```

Яғни D57 санағы бойынша **тармақ = `beginmax > 0`**: тақырып Linux host-те
**328 182 рет `NV4097_SET_BEGIN_END`** жіберді (біріншісі — 39-шы сөзде), `end`
жұбы да соңына дейін ілеседі (328181). Ал err-11/err-12-дегі `[wait] decoded:`
кадрларында `0x1808`-дің табылмауы — **сол логтар D57-ге дейінгі build-тен** және
үлгі тек 24-33 кадр (wait оқиғаларында) — sampling артефактісі екен. D57
ережесі: `begin>0` + `0.0 draws` → **үзіліс `rsx_live_draw.c` decode/PSO жағында**.

Қосалқанай дәлелдер (сол run):

| Аннотация | Мәні |
|---|---|
| `guestboot attempt=1 rc=124 lines=216646 mode=1 frames=117 lastfps=4.1` | boot терең, 216k жол, кадence 4.1 fps — **нақты draw басталғанда fps түседі** (бұрын 144-217 болатын, clear-only болғандықтан) |
| `w85|[stutter] tid 14 **RenderingThread**` | host boot-та RenderingThread бар; err-12 (құрылғы) census-інде **ЖОҚ** (10 thread) |
| `[spurs-job] dispatch HIT … job RETURNED rc=0` | SPURS жұмыстары аяқталады |
| `probeA|efw=[cellSpurs] EventFlagWait WAKE … got=0x0001 (waits=0)` | flag-тар оянады |
| `stallmap … ebusyq= 528 queue 5 FULL … 1 q=5 receive RETURNED` | 5-кезек толты, оқылым 1 рет — D62 сұрағы |
| `census … LQinit=2 LQpush=112 stallflag=43 efset=0 usercmd=14 taskexit=4 asserts=0` | жалпы фон |

Build неліктен қızыл: 25-қадам `exit 127` — JDK `with:` кілттері D58 бөлінген кезде
shell денесінде қалып қойған (`distribution: temurin` → command not found). Түзетін
тесттер: `test_no_yaml_keys_are_inside_a_run_body`,
`test_standalone_command_substitutions_cannot_abort_a_step`.

## Енді сұрау (run 124, sha 0b7ca10)

1. `hostthreads …` — host census-індегі thread саны/есімдері (device 10-мен салысу үшін).
2. `::notice::reserveAB base_threads=… ab_threads=… base_render=… ab_render=…` —
   `SYS_MEM_RESERVE_END=0x81000000` резервті тарылтқанда тақырып тереңіре boot
   бола ма (D62 ережесі: `ab_threads > base_threads` → D48 «әрқашан бер» ережесін
   шектеу керек).

## D66: құрылғы census-і `begin=0` — қара экранда үнсіз қалған жақ табылды

Бірінші рет құрылғы `tools/guest_threads.py` + D57 census-ін көрсетті
(`docs/run-logs/last_run_err_head-4.txt`, build `8c99a26`):

```
[rsx-census] words=4096 begin=0 end=0
[waitprof] calls: tid  1 main  sys_timer_usleep  site 008D8280  274 calls/s  141.3 us avg
[WAIT] t=…us timer_usleep(30 us) lr=0x008D82B8 cia=0x00000000      (×56)
[flip] hb status=1 tick=298 req=298 … delivered vb/flip=626/297 fifo q/r/c=0/0/0
[hitch] frame 865: 34.5 ms (walker blocked on the GPU 0.0 ms … 0 textures … 0 vertex conversions)
```

Салыстыру (сол ағаш, Linux host): `begin=246108` / `313806` / `328182` және
`first SET_BEGIN_END(0x8) at word 39`. Host↔device айырмасы енді бүкіл ойын:
title render thread-ін жасамайды (10 thread, RenderingThread жоқ) және бір
метод та жібермейді — `0.0 draws`-ты encode жағынан түсіндіру мүмкін емес.

Не істелді:
* `tools/device_fps.py` census + waitprof оқиды; `begin=0` болса — «guest үнсіз»,
  `begin>0` болса — «engine тастайды» (D64-ке жол). Spin сүзгісі: `>=100/s` және
  `<200 µs` орташа ұйқы — vsync pumping (FlipPump 30/s @33 ms) мен PendingAsync
  (66/s @15 ms) дұрыс, ал `main`-ның 30 µs-тық poll-і — жоқ.
* D64 (`rsx_vulkan_encode.inc` санағыштары) ship-телмейді: құрылғыда жоғалтылатын
  draw жоқ.
* Фиксация: `main`-ның `site 008D8280` poll-і err-12 build-інде де бар (645/s) —
  бұл regression емес, title ешқашан RenderingThread-ке жеткен жоқ.

Ашық сұрақ және оны жабатын құрал (CI күту керек емес — `apply_ini` кез келген
кілтті env етеді): `iceage3.ini`/`contrast.ini`-ге `PS3_POLLTOP=5` және
`PS3_WAIT_OBJ=8D82B8` қосу → `[wait-obj] lr=0x008D82B8 r28=…[..] r29=…[..]
*(r30+0x50)=… -> … (r29 target=…)` — poll етілетін объект, яғни кім release
етпейді.

## D67: әдіс қайда жоғалады — `walker → rsx_dispatch_method` аралығы

Дұрыс оқылған `[flip] hb` (D27) құрылғыда мынаны көрсетеді:

| өлшем | мәні (head-4, tick 835) | мағынасы |
|---|---|---|
| `put` | 0x496E0 | title ~300 KB FIFO жазды |
| `get` | 0x496E0 | walker бәрін оқыды (қалдық жоқ) |
| `drained` | 400496E0 | HLE-дің өз айнасы дәл сол |
| `[rsx-census] words` | 4096 (бір жол) | dispatcher-ге тек ~4–8k сөз жетті |
| `[vk-stats]` | 0.0 draws, 14 кадр | ештеңе растерленбеді |

Сондықтан қара экранның үш мүмкін жауабының біреуі ғана қалды:
`rsx_live_draw_method()` ерте `return` жасайды (`g.ready == 0`, movie-mode,
`serialized`) немесе walker оны шақырмайды. Өлшеу: `[ld-ingress]` санағышы
(D67 overlay) — `in` өссе де `drops` өссе — осы қабат; `in` 4096-да тоқтаса — walker.

`begin=0` енді «title үнсіз» дегенді **білдірмейді**: census dispatch-ті санайды.

Қосалқан белгі (сол log): `[null-read] guest read32 from 0x00000000 (NULL+0x0)
by guest-fn=0x00017234` ×4 — title өз ішінде NULL оқиды, яғни оның бір init тармағы
қате белгімен бұрылуы мүмкін. `[ld-ingress]` `ready=1` көрсетсе, келесі қадам — осы
0x00017234 аймағын disasm-тау (CI-де EBOOT қолжетімді).
