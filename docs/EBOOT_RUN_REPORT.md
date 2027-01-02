# EBOOT.elf үшін іске қосу есебі (2026-12-30)

Бұл есеп пайдаланушы берген декодталған `EBOOT.elf` (PS3, NPUB31364, PPU ELF64,
16 543 920 байт, entry `0xFB2498`) бойынша алынған нәтижелерді сипаттайды.
Ойын файлдары репозиторийге кірмейді (`dl/`, `*.elf`, `*.BIN` — `.gitignore`).

## 1. analyze (түзетулерден кейін)

- сегменттер: 8; код сегменті `0x10000..0xF76C68` (ішінде `.rodata` да бар)
- символдар/импорттар/релокациялар: 0 (stripped ELF)
- функциялар: **11 205** (кіріс нүктесі дескриптор арқылы: `0x892A90`, TOC `0xFBB4A0`)
- `sc` орындары: **166** (бәрі LV2 жүйелік шақырулар: `0x15d`, `0x193`, ...)
- командалар: **2 876 426**, қолдаулы **2 873 943 (99.9%)**
- қолдаусыз қалған **2 483** — барлығы дерлік дерек (мысалы `0x04084084`,
  `0xBF000000` тұрақтылары, `op01`/`op47`/`op17`), нақты кодта емес.

## 2. Лифтерге қосылған командалар

| Топ | Командалар |
|-----|-----------|
| VMX arithmetic | `vmaddfp`, `vnmsubfp`, `vmaxfp`, `vminfp`, `vrefp`, `vrsqrtefp`, `vmhaddshs`, `vmhraddshs`, `vmladduhm`, `vmsumuhm`, `vmsumshm` |
| VMX compare | `vcmpeqfp`, `vcmpgefp`, `vcmpgtfp` (+ `Rc` нұсқасы, CR6) |
| VMX convert | `vcfsx`, `vcfux`, `vctsxs`, `vctuxs`, `vpkuhus`, `vpkuwus`, `vrlb`, `vrlw` |
| Cell unaligned load/store | `lvlx` (XO 519), `lvrx` (551), `stvlx` (647), `stvrx` (679), `stvewx` (199) |
| Басқа | `mftb`, `stfiwx`, `dcbt`, `isel`, `rldcl`, `rldcr` (op30 XO 8/9) |

Сонымен қатар:
- функция денесі алғашқы `op00` сөзінде кесіледі (`.rodata` лифтталмайды);
- ELFv1 кіріс дескрипторы шешіледі (`kEntry = 0x892A90`, `r2 = 0xFBB4A0`);
- `lift` шығысы 50 бөлікке (`lifted_p0..49.cpp`, ~4 МиБ) бөлінеді, сондықтан
  құрастыруды 2 ядрода параллель жасауға болады (host g++ -O0: ~10 с/бөлік,
  NDK clang -O2: ~18 с/бөлік).

## 3. Host runner нәтижесі

`build/runner_real` — 50 бөлік + runtime, 110 МиБ (g++ -O0). Іске қосу:

```
$ timeout 20 ./build/runner_real ../dl/x/EBOOT.elf
halt=1
rsx: packets=0 flips=0 clears=0 unknown=0 lastColor=0x00000000 flags=0x0 renderer=null
renderer: clears=0 presents=0 lastColor=0x00000000
runtime error: no lifted function at 0x39800000
dispatch trace (last 1): 39800000(lr=E09A68)
```

Талдау: кіріс коды (`0x892A90` → `0x892B98`) іске қосылады, `0xE09A40`
мекеніндегі «импорт стабы» `r12 = *(0xF810B0)` жүктеп, `*(r12)`-ді
`ctr`-ге алып `bctrl` жасайды (lr = `0xE09A68`). Бастапқы ELF-те
`0xF810B0` слоты өз стабының мекенжайына (`0xE09A40`) сілтейді; оны PS3
жүктеушісі SCE импорт кестесі бойынша кітапхана функциясының мекенжайына
жаңартады. Біздің runtime мұны жасамайды, сондықтан `*(0xE09A40)` = бірінші
команда (`0x39800000`) `ctr` болып, «no lifted function» қатесі шығады.

Келесі кедергілер (үшін әзірге іске асырылмаған):
1. Кітапхана импорттарын байланыстыру: `0xE09A08..0xE0A048` аралығында
   ~28 импорт стабы, слоттары `0xF810AC`, `0xF810B0`, ...; олардың NID/атау
   кестесі декодталған ELF-те жоқ (SCE метадеректерінде қалады).
2. LV2 жүйелік шақырулары (`sc` 166 орын): thread, memory, event queue,
   lwmutex/rwlock, SPU, файлдық жүйе — бұл толық HLE қабаты.
3. RSX командалық ағыны (графика) және SPU бағдарламалары (SPURS/DSP).

## 3a. `tools/diagnose.sh` (нақты EBOOT-пен)

`BUILD_JOBS=2 RUNNER_OPT=-O0 tools/diagnose.sh dl/x/EBOOT.elf` толық тізбекті
өткізді: analyze (50 бөлік, 206 МиБ) → host runner (51 бірлік параллель
компиляция + link, ~5 мин) → run (нәтиже жоғарыдағыдай: `no lifted function
at 0x39800000`) → APK. Журналдар: `port/build/diagnose/`. Бұл жолмен тағы бір
қате түзетілді: Gradle/CMake бөліктер тізілімін ескі күйде сақтап, fixture-ден
кейін EBOOT жиынтығында жоқ `lifted_p10.cpp`-ны іздейтін; енді
`file(GLOB ... CONFIGURE_DEPENDS)`.

## 4. Android APK

`port/tools/build_apk.sh <жол>/dl/x/EBOOT.elf` нақты ELF-пен іске қосылды (NDK
r26d, cmake 3.22.1, Gradle 8.7, JDK 17):

- 50 бөлік NDK clang -O2 арқылы arm64-v8a-ға құрастырылды, Gradle
  `BUILD SUCCESSFUL` (14 мин 14 с, 2 ядро, 4 ГиБ RAM);
- нәтиже: `contrast-app/app/build/outputs/apk/debug/app-debug.apk`,
  39 975 535 байт (2026-12-31 қайта жиналған), ішінде
  `lib/arm64-v8a/libcontrastcore.so` (39 934 224 байт), JNI таңбалары
  `Java_kz_inurasi_contrastport_NativeRuntime_*` (8 әдіс, тексерілді);
  `diagnose.sh` толық тізбекпен `DIAG_RC=0` берді;
- осы жолмен табылып түзетілген қате: `jni_bridge.cpp` ішіндегі JNI атаулары
  `Java_kz_inurasi_contrastport_core_NativeRuntime_*` болып, Java класының
  пакетіне (`kz.inurasi.contrastport.NativeRuntime`) сәйкес емес еді; енді
  `Java_kz_inurasi_contrastport_NativeRuntime_*` (8 әдіс) — APK қайта
  құрастырылды;
- APK ішіндегі лифтталған код — пайдаланушының EBOOT.elf-інен (репозиторийде
  жоқ, `dist/contrast-port-debug.apk` — тек fixture нұсқасы);
- құрылғыда тексеру мүмкін болмады: бұл VM-де `adb` жоқ, Android құрылғы
  қосылмаған. Күтілетін мінез: қосымша ELF-ті таңдап, PLAY басқанда runtime
  осы есептің 3-бөліміндегідей — байланбаған импорт стабында тоқтайды
  (`no lifted function at 0x39800000`), себебі APK ішінде де NID/импорт
  кестесі және толық HLE әлі жоқ.

## 5. Қолданба мүмкіндіктері (2026-12-31)

`contrast-app` қолданбасына мыналар қосылды:

- **Басқару раскладкасын өңдеу** (`LayoutEditorActivity`, `TouchOverlayView`,
  `core/PadConfig.java`): 17 элемент — стик, D-pad (4), △ ○ ✕ □, L1/L2/R1/R2,
  L3/R3, SELECT/START. Әр батырма:
  - саусақпен сүйреп орын ауыстыру (экраннан шықпайтындай қысылады);
  - мөлшері 50–200% жеке жүргізуішпен;
  - мөлдірлігі 10–100% жеке жүргізуішпен.
  Раскладка `SharedPreferences`-те сақталады, файлға экспортталады және
  импортталады (`contrast-pad.txt`), бір батырманы да, барлығын да әдепкіге
  қайтаруға болады.
- **Графика баптаулары** (`SettingsActivity`, `core/GraphicsSettings.java`):
  рендер масштабы 50–100%, сүзгі (nearest/linear), FPS шектеуі (шектеусіз,
  30, 60, 120), VSync, FPS көрсеткішін қосу/өшіру. Мәндер native жаққа JNI
  арқылы беріледі: `VulkanRenderer` кадр лимитін `sleep_until` арқылы қолданады,
  VSync келесі swap chain құруда `FIFO`/`IMMEDIATE`/`MAILBOX` таңдауымен
  қолданылады, нақты көрсетілген FPS 0.5 с терезеде өлшенеді.
  Рендер масштабы сақталады, бірақ ағымдағы рендерер тек clear+present
  жасайтындықтан көрінетін әсері әзірге жоқ.
- **FPS көрсеткіші**: ойын кезінде жоғарғы сол жақта `FPS: N` (native
  көрсетілген кадрлар; native 0 болса — UI кадрлары). Баптаулардан өшіруге
  болады.
- **Лог**: қолданба логы (`core/LogBuffer`, 800 жол) + native лог
  (`Runtime::log`, 400 жол: іске қосу, тоқтау, шешілмеген импорт/жүйелік шақыру
  қателері). Ойын мәзірінде «Лог» диалогы, баптауларда блок, файлға экспорт.
- **Сақтауларды экспорттау/импорттау** (`core/SaveArchive.java`): қолданбаның
  `files/saves` бумасы ZIP-ке жиналып, SAF арқылы таңдалған жерге жазылады;
  импортта ZIP қауіпсіз (жолдан шығатын жазбалар қабылданбайды) қайта ашылады.
  `AndroidManifest.xml`-де `allowBackup=true`.
- **Ойын HUD**: толық экран (immersive), «≡» мәзір батырмасы (Жалғастыру,
  Раскладка, Баптаулар, Лог, Шығу), `Back` батырмасы мәзірді ашады.

Тексеру: `CoreTests` — 114 тексеру өтті (PadConfig, GraphicsSettings,
LogBuffer, SaveArchive, ескі тесттер). APK осы өзгерістермен қайта жиналды.

Импорт стабтары байланды (төмендегі 6-бөлім). Ойналуға әлі де жетпейді:
қалған LV2/HLE функциялары және RSX → Vulkan трансляторы (әзірге тек
clear+present).

## 6. Импорт кестесін оқу және HLE-ге байлау (2026-12-31)

- `Ps3Elf::parseImportTables()` ELF ішінен 44 байттық libent тізбегін табады
  (struct size `0x2C`, нұсқа 1): кітапхана атауы, NID кестесі және слот
  кестесі. `EBOOT.elf`-тен **16 кітапхана, 225 NID** оқылды:
  `sys_net` 19, `cellNetCtl` 6, `sys_io` 16, `sys_fs` 19, `cellSysutil` 30,
  `cellSpurs` 29, `cellSysmodule` 3, `cellRtc` 6, `cellAudio` 6, `sceNp` 3,
  `sceNpTrophy` 14, `cellGame` 6, `cellPngDec` 7, `cellSysutilAvconfExt` 1,
  `cellGcmSys` 27, `sysPrxForUser` 33.
- NID — атаудың `SHA-1(name || suffix)` хэшінің алғашқы 4 байты (little-endian).
  Атаулар ps3_common/PSL1GHT/RPCS3 атауларымен салыстырылып, барлық 225 NID
  анықталды және `port/hle/nids.txt`-ке жазылды.
- `Runtime::bindImports()` әр импорт үшін гост жадынан 8 байттық дескриптор
  `{trampoline, TOC}` салады, слотты (`slotTable + i*4`) сол дескрипторға
  ауыстырады, ал `trampoline` (`0xFFF00000 + i*4`) NID бойынша HLE өңдегішіне
  бағытталады. Ескі стаб `lwz r0,0(r12); lwz r2,4(r12); mtctr r0; bctrl`
  арқылы дескрипторды оқып, HLE функциясын шақырады.
- `Hle.cpp`-ге нақты өңдегіштер қосылды: `sysPrxForUser` (ағымдағы жіп/TLS,
  lwmutex/lwcond, mmapper, процесс/уақыт), `cellSysutil` (жүйелік параметрлер,
  VideoOut/AudioOut, сақтаулар, диалогтар), `cellGcmSys` (`_cellGcmInitBody`,
  flip/clear/display buffer, tile), `sys_fs` (толықтай дерлік in-memory VFS +
  қажет болса `PS3PORT_FS_ROOT` дискісінен оқу), `cellPad`, `cellAudio`,
  `cellGcmSys`. Қалған атаулар «HLE stub» болып тіркеледі: атауы логқа
  жазылып, `CELL_OK` қайтарады.
- `Runtime`-ке LV2 жүйелік шақырулары қосылды: процесс/жіп, жады
  (`sys_memory_get_user_memory_size` = 0x160, allocate/free), уақыт, timer,
  event flag/queue/port, semaphore, mutex, cond, lwmutex/lwcond, rwlock.
- `discoverFunctions()` енді дерек сегменттеріндегі жергілікті ELFv1
  дескрипторларды `{code, TOC}` да оқиды: **20 802** жаңа функция басы
  қосылды (барлығы **32 006** функция, **3 657 269** команда, 99.9% қолдаулы).
  Бұл жанама шақырулардағы `no lifted function` қатесін жояды.

Host runner нәтижесі (жаңа лифтпен): қараңыз `port/build/diagnose/04_host_run.txt`.

## 7. Соңғы іске қосу (2027-01-01)

- Host runner (`build/diagnose/runner dl/x/EBOOT.elf`): импорттар (225 NID,
  16 кітапхана) байланды, ойын `cellSpurs*` шақыруларына жетті. Барлық SPURS
  өңдегіші `CELL_ENOSYS` қайтарады (`HLE unsupported: ... -> ENOSYS`). Содан
  кейін `tty: edgezlib_inflate_queue.cpp:137 (0 == ret)` → `assertion failed`,
  `run: finished code 1`. Бұл `_cellSpursLFQueueInitialize` нәтижесінің
  `CELL_OK` болуын талап ететін ойын ішіндегі EDGE zlib кітапханасы.
- Android: `libcontrastcore.so` жүктелді, ELF дайындалды (32624 лифт
  функциясы, кіру 0x892A90), Vulkan рендерер қосулы, ойын ядросы іске қосылды,
  бірақ сол себеппен `halt=1` болып тоқтады.
- Android-та `PS3PORT_FS_ROOT` қолданба тарапынан орнатылады:
  `Android/data/kz.inurasi.contrastport/files/gamedata`.
- Келесі кедергі: SPURS/SPU орындалуы (SPURS taskset/LFQueue + SPU код
  интерпретаторы) жоқ; онсыз edgezlib ассерціне дейін жетеді. Одан кейін
  RSX → Vulkan трансляторы және нақты ойын деректері қажет.

## 8. SPURS/SPU эмуляциясы (2027-01-01)

- `src/spu/Spu.h/.cpp`: SPU интерпретаторы. 128 векторлық регистр (16 байт,
  word0 — preferred), 256 КиБ жергілікті жады (LS), SPU ELF32 (e_machine 0x17)
  жүктеу (гост жадынан да), бүтін/байт/жартылай сөз/сөз/квадросөз
  амалдары, `shufb/selb/fsm*/cbd/chd/cwd/cdd`, тармақталулар, `il/ilhu/ilh/
  iohl/ila`, `lqd/stqd/lqx/stqx/lqa/stqa/lqr/stqr`, MFC DMA каналдары
  (GET/PUT/GETL/PUTL/GETLLAR/PUTLLC/PUTLLUC/SNDSIG), тег жаңартулары
  (immediate/ANY/ALL), пошта жәшіктері (RdInMbox/WrOutMbox), оқиға
  жалаушалары, сигнал хабарламалары, `stop/stopd` және `brsl/bisl` link.
  Белгісіз опкод PC мен опкод нөмірін қате ретінде қайтарады.
- `src/spurs/Spurs.h/.cpp`: SPURS PPU жағы — атрибуттар, `cellSpursInitialize*`,
  `cellSpursCreateTaskset*` (taskset құрылымы гост жадында: bitsets, spurs@0x60,
  args@0x68, wid@0x74, size@0x1890), `cellSpursCreateTask` (TaskInfo
  жазбасы @0x80+id*0x30, TaskInfo-да ELF/контексттің төмен сөздері @0x14/0x1C,
  SPU ELF жүктеу; taskset тақырыбы 0x80 байт LS 0x2700-ге, TaskInfo 0x2780-ге
  көшіріледі, LS-өшпелі tasksetPtr@0x27B8, kernelMgmt@0x27C0, PM
  syscall@0x27C4=0xA70, spuNum@0x27CC, dmaTag@0x27D0, taskId@0x27D4,
  moduleId@0x2840, savedEventMask@0x2FB4=0x400, tasksetMgmtAddr@0x2FB8,
  SPURS ядро контексті LS 0x100-де: spurs@0x1C0/0x1C4, spuNum@0x1C8,
  dmaTag@0x1CC, wid@0x1DC, `TKTKTK` @0x1E4), тапсырма ABI: r1=0x3FFF0,
  r3 = 16 байт CellSpursTaskArgument (4 сөз), r4 = {taskset args, spurs EA}),
  `_cellSpursSendSignal` (SIGNALLED bitset 0x40 пен LS көшірмесін жаңартады,
  оқиға жалаушалары (`_cellSpursEventFlagInitialize/Set/Clear/Wait`),
  құлыпсыз кезек (`_cellSpursLFQueueInitialize` — 128 байттық құрылым,
  `_cellSpursLFQueuePushBody` — сақинаға жазу және иеленуші тапсырманы ояту),
  Lv2 кезектерін тіркеу. JobChain функциялары әдейі `CELL_ENOSYS`
  (0x8001003C) қайтарады.
- SPU тапсырмасы жасалған бойда интерпретатормен жүргізіледі (200 000
  қадам шегі); `stop` коды, күту каналы немесе қате логқа жазылады.
- PM syscall 0xA70 hook: `num = r3 & 0xF` (0 EXIT → `stop`, 1 YIELD → r3=0,
  2 WAIT_SIGNAL → SIGNALLED bit бар болса тазалап қайту, жоқ болса тапсырма
  `blockedChannel=100` күйінде қайта орындалатын адреске бұралу, 3 POLL,
  4 RECV_WKL_FLAG). Ояту: `signalTask`/`pump` тапсырманы күтуден шығарады;
  `SPU_RdInMbox` (29-канал) күтуіндегі тапсырмаға кіріс поштасына 1 қойылады.
- SPU тапсырмасының кіріс поштасына хабар келген әрбір жазба (`out-mailbox`
  0x3FD70, `out-intr-mailbox` 0x01000000) логқа түседі; 0x01000000 — тапсырма
  кітапханасының жұмыс күту хабарламасы.
- Host runner нәтижесі (`EBOOT.elf`, 2027-01-01): 25 SPURS шақыруының бәрі
  орындалды (2 SPURS, 2 taskset: `edgeZlibTaskSet`, `edgeDecompressorTaskset`,
  2 SPU тапсырмасы — екеуі де `edgezlib` SPU ELF-і, entry 0x3050). Екі
  тапсырма да интерпретаторда орындалып, 159 командадан кейін `SPU_RdInMbox`
  (29-канал)   күтуінде тоқтады: `blocked pc=0xAA2C steps=159 dma=0 mbox=0x3FD70 intr=0x1000000 ch=29`
  (жаңа taskset/ABI орналасуымен де дәл сол күй).
  Бұл — SPURS тапсырмасының жұмыс күтіп тұрған қалыпты күйі. Одан әрі ойын
  `cellFsStat` ENOENT (тіркелген файлдар жоқ) → `DISPFAIL target=0 lr=178C4`
  (виртуалды әдіс объектінің орнына 0 қайтарады, себебі ойын деректері
  табылмады) → `no lifted function at 0x0` қатесіне жетеді.
- `Runtime::hleNameAt()` және `DISPFAIL` диагностикасы кеңейтілді: соңғы 64
  жанама секіріс (мақсат, `lr`, HLE атауы) басылады; бұл қай модульдің
  нөлдік көрсеткіш қайтарғанын табуға көмектеседі.
- Тексеру: `make`, `make test` (барлық синтетикалық тест өтті), host runner
  жоғарыдағы нәтижемен. `tests/test_spu.cpp` — SPU интерпретаторының жеке
  синтетикалық сынағы (қолмен кодталған бағдарлама: `il/a/ai/stqd/lqd/shufb`,
  және MFC GET DMA тегімен); `run_tests.sh` оны құрастырып іске қосады.
- `tests/test_spurs.cpp` — SPURS ояту жолының синтетикалық host тесті (54 тексеру,
  ойын деректері қажет емес): гол жадына жазылған шағын SPU ELF32 (EM_SPU)
  арқылы taskset/TaskInfo орналасуы, тапсырма ABI-і (r1=0x3FFF0, r3 = 16 байт
  аргумент, r4 = {taskset args, spurs EA}), 29-каналдағы күту мен
  `signalTask`-тың кіріс поштасы арқылы оятуы, 0xA70 `WAIT_SIGNAL` бұралуы
  (күтуде pc = r0-4, r3-те шикі syscall сөзі сақталады), SIGNALLED bit-тің
  гост жадындағы taskset-ке (0x40) және LS көшірмесіне (0x2740) қойылуы,
  `consumeSignal` екеуін де тазалауы, `pump` тек нақты сигнал/пошта кірісінде
  оятуы, дайын сигналмен басталған тапсырманың бірден өтуі тексеріледі.
  Тест `consumeSignal`-ның гост жадындағы битті тазаламайтынын және күтуде
  r3 нөлденіп, қайта орындауда `num=0` (EXIT) болып кететінін тауып, екеуі
  түзетілді.
- Аяқталмаған жерлер түзетілді (2027-01-02): event flag енді 128 байттық
  гост жолымен жұмыс істейді (`events` @0x00 be u16, `direction` @0x0E,
  `clearMode` @0x0F, иесі @0x70 be u64; SPU күту слоттары 0x08/0x0A/0x10/
  0x30/0x50, ояту `_cellSpursSendSignal` арқылы); `_cellSpursEventFlagInitialize`
  түзетілген конвенция `(spurs, taskset, flag, clearMode, direction)`;
  Wait/TryWait mode 0=OR, 1=AND, `*bits`-ке сәйкес биттер жазылады, AUTO
  тазарады, сәйкес бит жоқта `TryWait` BUSY (0x8041090A), `Wait` блоктайды
  (runtime event flag) немесе AGAIN (0x80410901) қайтарады — жалған сәттілік
  жоқ; GetDirection/GetClearMode/GetTasksetAddress қосылды. LFQueue 128 байттық
  жолы толық жазылады (init=2, size/depth/buffer/direction, any2any порт/сақина,
  signal target @0x70 be u64), Push/Pop (`_cellSpursLFQueuePopBody` қосылды)
  сақинадағы күтуші тапсырманы оятады, толық/бос кезекте AGAIN/BUSY қайтарады;
  `cellSpursFinalize` енді иеленуші taskset-терді дұрыс тазалайды;
  `cellSpursCreateTask` жарамсыз SPU ELF-те NOEXEC (0x80410907) қайтарады және
  task id жұмсамайды; HLE кестесіне `cellSpursEventFlagTryWait`,
  `cellSpursSendSignal`, `_cellSpursLFQueuePopBody`, `cellSpursGetNumSpuThread`
  және т.б. атаулар қосылды. Тест енді 90 тексеру (event flag, LFQueue,
  CreateTask қатесі, Finalize тазалауы қосылды).
- APK GitHub Actions арқылы қайта жиналды (2027-01-02):
  `.github/workflows/android-port.yml` жұмысы (`freebuff/8986bd8b4a4bd910965ccef7`
  тармағы, b904359) барлық қадамын `success`-пен өтті (host тесттер, NDK+CMake,
  Gradle debug APK, artifact `contrast-port-debug-apk`), бірақ ELF кірісі бос
  болғандықтан APK тек синтетикалық fixture кодымен жиналды. Ойын кодымен APK
  үшін `workflow_dispatch`-та `elf_url` беріңіз немесе `port/tools/build_apk.sh`
  іске қосыңыз. `android/CMakeLists.txt`-та `src/spu/Spu.cpp` және
  `src/spurs/Spurs.cpp` бар, сондықтан APK оларды қамтиды.
- Келесі кедергілер: (1) ойын деректері (`PS3_GAME/USRDIR`) жоқ — осының
  салдарынан 0x178C4 кезіндегі `DISPFAIL`; (2) SPU тапсырмасына жұмыс беру
  жолы (PPU тарапы LFQueue/сигнал хабарламасы және Mailbox) модельденген
  (SIGNALLED bit + кіріс поштасы + PM syscall), бірақ оны нақты ойын
  деректерімен тексеру мүмкін емес — ойын деректерсіз SPU жұмысын
  жібермейді, сондықтан тапсырма әлі де `SPU_RdInMbox` күтуінде тіркеледі;
  (3) RSX → Vulkan трансляторы әлі тек clear+present.
