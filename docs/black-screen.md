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
