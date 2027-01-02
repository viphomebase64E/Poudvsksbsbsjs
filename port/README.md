# ps3port — PS3 → Android статикалық рекомпиляциясы

Бұл — Contrast (NPUB31364) сияқты PS3 ойындарының PPU кодын ARM64 Android үшін
қайта құрастыруға арналған жоба: ELF талдау, PPU → C++ лифтер, compatibility
runtime (HLE + RSX), Vulkan рендерері және NDK/JNI арқылы APK. Ойын файлдары,
кілттер және шифрды ашу құралдары бұл жерде жоқ: пайдаланушы өзінің заңды
түрде алынған декодталған `EBOOT.ELF` файлын өзі береді.

## Кезеңдердің күйі

| # | Кезең | Күйі | Файлдар |
|---|---|---|---|
| 1 | Ойын ELF файлын талдау | ✅ Дайын | `src/elf/Ps3Elf.*`, `ps3port analyze` |
| 2 | Функциялар мен тәуелділіктерді анықтау | ✅ Дайын | `discoverFunctions` (entry, символдар, `bl`, `.opd`, `.data/.rodata` көрсеткіштері), `analyzeFunctions` |
| 3 | Recompiler архитектурасы | ✅ Дайын | `src/ppu/PpuLift.*` (PPC64 → C++, печворк емес) |
| 4 | ARM64 код генерациясы | ✅ Дайын | бүтін, FPU және VMX жиындары; C++ NDK clang arm64-v8a үшін |
| 5 | PS3 API (HLE) функциялары | ✅ Негізі дайын | `src/hle/Hle.*`, `hle/nids.txt`, `systemtime/memory` сyscall-дары |
| 6 | Vulkan рендерері (RSX) | 🔶 Бөлігі дайын | `src/rsx/Rsx.*` (NV packet декодері), `android/VulkanRenderer.*` (clear + present) |
| 7 | Android APK (NDK, JNI) | ✅ Дайын | `android/CMakeLists.txt`, `android/jni_bridge.cpp`, `contrast-app/`, `tools/build_apk.sh`, CI |
| 8 | SPURS/SPU эмуляциясы | 🔶 Негізі дайын | `src/spu/Spu.*` (SPU интерпретаторы), `src/spurs/Spurs.*` (taskset, SPU task, LFQueue, event flag) |

«Дайын» = код бар және синтетикалық fixture арқылы host-та тексерілген.
Нақты ойын `EBOOT.ELF` файлында және нақты Android құрылғысында тексерілмеді
(төмендегі «Шектер» бөлімін қараңыз).

## Қалай жұмыс істейді

```
EBOOT.ELF (пайдаланушы береді)
   │
   ▼
Ps3Elf            ELF64 big-endian оқу: PT_LOAD, секциялар, символдар,
   │              релокациялар, .opd
   ▼
discoverFunctions entry + STT_FUNC + bl мақсаттары + .opd + .data көрсеткіштері
   ▼
analyzeFunctions  әр функцияны лифтерден өткізіп, қолдау бар/жоқ
   │              командаларды санайды
   ▼
liftModule        әр функция → C++ (goto басқару ағыны, тікелей шақырулар
   │              тура C++ шақыруы; --nids болса HLE NID-тері де жазылады)
   ▼
lifted.cpp        NDK clang оны arm64-v8a машина кодына құрастырады
   │              (host-та g++ арқылы да тексеріледі)
   ▼
Runtime           қонақ жады (big-endian), PPU күйі, диспетчер, `sc`
   │              → LV2/сынақ syscall немесе HLE импорт (r11 = NID)
   ▼
Rsx + Renderer    GCM FIFO NV packetтері → clear/present → Vulkan (Android)
```

## Қолдау бар PPU командалары (4-кезең)

- Арифметика: `addi/addis/addic/addic.`, `mulli`, `add/subf/neg`, `addc/adde/addze/addme`,
  `subfc/subfe/subfze/subfme`, `mullw/mulld`, `mulhw/mulhwu/mulhd/mulhdu`,
  `divw/divwu/divd/divdu` (OE нұсқалары да; OV жалаушасы модельденбейді).
- Логика: `and/andc/or/orc/xor/nor/nand/eqv`, `ori/oris/xori/xoris/andi./andis.`.
- Ығысу/айналдыру: `slw/srw/sraw/srawi/sld/srd/srad/sradi`, `rlwinm/rlwimi/rlwnm`,
  `rldicl/rldicr/rldic/rldimi`, `cntlzw/cntlzd`, `extsb/extsh/extsw`,
  `sraw/srawi/srad/sradi` үшін XER[CA] есептеледі.
- Салыстыру: `cmp/cmpl/cmpli/cmpi` (32/64 бит), `mfcr/mtcrf/mtocrf/mfocrf`, `mcrf`,
  CR логикалық командалары.
- Тармақталу: `b/bl/bc/bclr/bcctr/blr`, `sc`.
- Жүктеу/жазу: D, X, DS формалары (`lwz/lwzu/lwzx/...`, `lbz/lhz/lha/lwa/ld`, `stw/stb/sth/std`,
  `lwbrx/stwbrx/lhbrx/sthbrx/ldbrx/stdbrx`), атомика `lwarx/stwcx.` (бір ағынды
  runtime-да резервтік белгі ретінде).
- `mfspr/mtspr` LR, CTR, XER үшін; `sync/lwsync/isync/eieio` — no-op.
- **FPU**: `fadd/fsub/fmul/fdiv/fmadd/fmsub/fnmadd/fnmsub/fsel/fsqrt/fres/frsqrte/fmr/fneg/fabs/fnabs/fcpsgn/frsp`,
  `fcmpu/fcmpo`, `fctiw/fctiwz/fctid/fctidz/fcfid`, `mffs/mtfsf/mtfsb0/mtfsb1/mtfsfi/mcrfs`,
  `lfs/lfsu/lfd/lfdu/lfsx/lfsux/lfdx/lfdux`, `stfs/stfsu/stfd/stfdu/stfsx/stfsux/stfdx/stfdux`;
  жалғыз дәлдік нұсқалары да (`fadds`, `fmuls`, `fsqrts`, ...). `fres/frsqrte` дәл
  кері мәнмен есептеледі (жуықтау емес). FPSCR және дөңгелектеу режимі модельденбейді.
- **VMX/AltiVec**: `lvx/stvx/lvxl/stvxl`, `lvsl/lvsr`, `vxor/vor/vand/vandc/vnor/vsel`,
  `vperm`, `vsldoi`, `vspltb/h/w`, `vspltisb/h/w`, `vmrgh*/vmrgl*`,
  `vaddubm/adduhm/adduwm/addudm`, `vsububm/...`, `vmaxub/uh/uw/sw`, `vminub/uh/uw`,
  `vslb/srb/srab/slh/srh/srah/slw/srw/sraw/sld/srd/sl/sr`,
  `vpkuhum/pkuwum/pkshus/pkshss`, `vupkhsb/khsh/klsb/klsh`,
  `vcmpequb/uh/uw`, `vcmpgtub/uh/uw/sw` (± `Rc`), `vaddfp/vsubfp`.

Қолдаусыз (лифтер `s.unsupported(...)` тұзағын шығарады, `analyze` отбасылар
бойынша санайды): қалған VMX командалары (бөлшектеп көбейту, `vpermr`, PPC440
қосымшалары), беттік/жүйелік командалар (`lswi/stswi`, `dcbz`, TLB), SPU.

## HLE (5-кезең)

PS3 импорттары `sc` арқылы шақырылады, r11-де 32-бит NID болады. Runtime
NID-ді кесте бойынша атауға бейнелеп, сол атаумен тіркелген C++ тіркеушіні
шақырады:

- `cellSysutilRegisterCallback/UnregisterCallback/CheckCallback/GetSystemParamInt/Exit`
- `cellGcmInit/SetClearColor/SetClearSurface/SetFlip/SetWaitFlip/Flush/SetDisplayBuffer`
- `cellPadInit/End/GetData` (батырмалар маскасы Android кірісінен беріледі)
- `sys_time_get_system_time`, `sys_memory_allocate`

NID мәндері микробағдарламаға байланысты, сондықтан `hle/nids.txt` файлында
сақталады (`атау nid_hex`): оны `ps3port lift ... --nids nids.txt` арқылы
`lifted.cpp` ішіне жазуға болады, немесе host runner `PS3PORT_NIDS`-пен оқиды.
Белгісіз NID кездессе runtime «unresolved import NID 0x...» деп тоқтайды.
`sс` арқылы шақырылатын сынақ syscall-дары: 0x100 (жадқа 64-бит жазу),
0x101 (halt).

## RSX (6-кезең)

`src/rsx/Rsx.*` GCM FIFO-дағы NV packetтерін (method header + аргументтер)
декодтайды. Қазір қолдау бар әдістер: `NV4097_SET_COLOR_CLEAR_VALUE` (0x1D8),
`NV4097_CLEAR_SURFACE` (0x100), ішкі `RSX_FLIP`. `cellGcmSetFlip/WaitFlip`
кезінде FIFO өңделіп, `Renderer`-ге clear + present беріледі.

- Android: `android/VulkanRenderer.cpp` `ANativeWindow` бетінде swapchain,
  render pass жасап, әр flip сайын экранды таза түспен бояп көрсетеді.
- Host: `NullRenderer` (тестте clear/present санын тексереді).

Шейдерлер, текстуралар, геометрия және RSX шейдер аудармасы әлі жоқ: нақты
ойынның графикасын көрсету үшін RSX → Vulkan трансляторын қосу керек
(төмендегі «Келесі қадамдар»).

## Құрастыру және тестілеу (host)

Тәуелділік жоқ (C++17 компиляторы және Python 3 жеткілікті):

```bash
cd port
make            # build/ps3port
make test       # синтетикалық ELF: талдау → лифт → компиляция → орындау
```

`make test` не істейді: `tests/gen_fixture.py` қолмен ассемблерленген кішкентай
PS3 ELF жасайды (ойын коды емес), оны `ps3port analyze` талдайды, `ps3port lift`
C++-қа айналдырады, `g++` оны компиляциялап, host-та орындайды және күтілетін
мәндермен салыстырады. Тексерілетіндер: бүтін арифметика, FPU (`fmul/fmadd/fsub/
fctiwz/stfs/fcmpu/lfd`), VMX (`lvx/stvx/vaddubm/vspltisb/vxor`), `lwarx/stwcx.`,
`.data` көрсеткіші арқылы табылған функцияны жанама шақыру, HLE (`cellGcmInit`,
`cellGcmSetClearColor`, `cellGcmSetClearSurface`, `cellGcmSetFlip`, `cellPadInit`
NID кестесі арқылы, `cellPadGetData`), RSX FIFO декодері мен `NullRenderer`.
Қолдаусыз команда бар нұсқасы тұзаққа айналатыны да тексеріледі.

## Өз файлыңызбен қолдану

```bash
cd port
./build/ps3port analyze /path/to/EBOOT.ELF
./build/ps3port lift /path/to/EBOOT.ELF -o build/my_game --nids hle/nids.txt
```

`analyze` нәтижесінде: сегменттер, секциялар, символдар/импорттар,
`sc` шақыру орындарының саны, функциялар саны, қолдаусыз командалардың тізімі
(мысалы `op04_xo...` = VMX, `op31_xo...` = X-form). Осы тізім келесі қадамда
қай командаларды қосу керегін нақты көрсетеді.

`lift` шығысы: `lifted.h` (кіріс нүктесі мен `registerFunctions`), `lifted.cpp`
(тіркеу кестесі, `kEntry`), `lifted_parts.h` (барлық функцияның хабарламасы)
және `lifted_p0.cpp`, `lifted_p1.cpp`, ... бөлік файлдары (әрқайсысы ~4 МиБ;
үлкен EBOOT-ты параллель компиляциялау үшін). Бөліктерді де құрастыру керек.
Host-та тексеру:

```bash
g++ -std=c++17 -O1 -I src -I build/my_game \
  src/elf/Ps3Elf.cpp src/runtime/GuestMemory.cpp src/runtime/Fiber.cpp src/runtime/Runtime.cpp \
  src/hle/Hle.cpp src/rsx/Rsx.cpp build/my_game/lifted.cpp \
  build/my_game/lifted_p*.cpp src/host_runner.cpp -o build/my_game/runner
./build/my_game/runner /path/to/EBOOT.ELF
```

Үлкен EBOOT үшін бір файлды бір рет компиляциялау қиын (2.8 млн команда →
~200 МиБ C++). Бөліктерді `xargs -P"$(nproc)"` немесе CMake/Gradle арқылы
параллель құрастырған жөн; `tools/diagnose.sh` осылай істейді.

### Толық тізбек: `tools/diagnose.sh`

```bash
tools/diagnose.sh /path/to/EBOOT.ELF [nids.txt]
```

Скрипт ретімен орындайды: `analyze` → `lift` → host runner → APK. Әр қадамның
журналы `port/build/diagnose/` ішінде сақталады (`01_analyze.txt`,
`02_lift.txt`, `03_host_build.txt`, `04_host_run.txt/.err`, `05_apk.txt`).
Host runner дәліздері (`lifted_p*.cpp`) және core файлдары `xargs -P` арқылы
параллель компиляцияланады, содан кейін бір рет link жасалады. Ортаның
айнымалылары:

- `BUILD_JOBS` — параллель компиляция саны (әдепкі: `nproc`);
- `RUNNER_OPT` — host runner оптимизациясы (әдепкі: `-O0`; үлкен EBOOT-та
  `-O2` өте ұзақ);
- `RUN_TIMEOUT` — runner-дің жұмыс уақыты, секунд (әдепкі: 30);
- `NIDS_FILE` — APK қадамына берілетін NID кестесі (2-аргумент немесе env);
- `SKIP_APK=1` — тек analyze/lift/host runner орындалып, APK қадамы өткізіледі;
- `PS3PORT_FS_ROOT` — ойын деректері бар бума. Оның ішінде `PS3_GAME/USRDIR/...`
  болса (немесе тікелей `USRDIR` мазмұны болса) жеткілікті: `/dev_bdvd/...`,
  `/dev_hdd0/...` және FIOS-тың `FIOS-UNREALENGINE3/...` жолдары осы бумаға
  байланып, `cellFsStat`/`cellFsOpen`/`cellFsOpendir`/`cellFsReaddir` нақты
  файлдарды көреді. Мысалы:
  `PS3PORT_FS_ROOT=/path/to/disc ./build/diagnose/runner ../dl/x/EBOOT.elf`.
  SPURS шақырулары `src/spurs/Spurs.cpp` арқылы орындалады: taskset/SPU
  task жасалады, SPU ELF интерпретатормен жүргізіледі (`src/spu/Spu.cpp`).
  JobChain функциялары ғана `CELL_ENOSYS` қайтарады.

`lift`/`analyze` ескертулері:
- `unsupported ...` жолдары — лифтер білмейтін опкодтар (олар runtime-да
  `s.unsupported(...)` тұзағына айналады). `analyze` соңындағы «unsupported
  families» тізімі қайсысын қосу керегін көрсетеді.
- Функция денесі алғашқы `op00` (негізгі опкод 0: нөлдік толтыру, кесте,
  жол деректері) сөзінде кесіледі, сондықтан `.rodata` код ретінде
  лифтталмайды.
- Егер EBOOT кіріс нүктесінде функция дескрипторы болса (`e_entry` код
  сегментінде емес), `ps3port` дескрипторды {код, TOC} түрінде шешіп,
  `kEntry` = код мекенжайы, `r2` = TOC болады (ELFv1, 8 немесе 16 байт).
- Runtime қатесінде «dispatch trace» басылады: соңғы жанама секірістер
  (мақсат және `lr` = шақыру орны). Байланбаған кітапхана импорты осылай
  көрінеді: stub өз слотын нұсқап, `no lifted function at 0x...` береді.

## Android APK (7-кезең)

Екі жол бар; екеуінде де ойын коды репозиторийге кірмейді:

1. **Өз компьютеріңізде** (Android SDK + NDK 26.3.11579264 + CMake 3.22.1 + Gradle 8.7):

   ```bash
   port/tools/build_apk.sh /path/to/EBOOT.ELF
   ```

   Скрипт: `make` → `ps3port lift` → `port/build/android_lifted` (git-те жоқ) →
   Gradle `:app:assembleDebug` → `contrast-app/app/build/outputs/apk/debug/app-debug.apk`.
   ELF жанында `nids.txt` болса, ол автоматты түрде қосылады.

2. **GitHub Actions арқылы**: `.github/workflows/android-port.yml` жұмысы
   `workflow_dispatch` кезінде `elf_url` кірісін қабылдайды — өз
   `EBOOT.ELF` файлыңыздың сілтемесін берсеңіз, CI сол файлды лифттап, APK
   құрастырып, 7 күндік artifact ретінде береді. Кіріс бос болса, APK
   синтетикалық fixture кодымен құрастырылады (ойын деректері жоқ, тек
   құбырды тексеру үшін).

APK ішінде: `lib/arm64-v8a/libcontrastcore.so` (runtime + HLE + RSX + сіздің
ELF-тен генерацияланған `lifted.cpp` + Vulkan рендерері + JNI көпірі).
Қолданбада «EBOOT.ELF таңдау» батырмасы файлды құрылғыдағы жеке бумаға
көшіріп, ELF тақырыбын тексереді, native runtime-қа береді, содан кейін PLAY
батырмасы SurfaceView (Vulkan) ашады және ойынды жеке ағында іске қосады.

Ойын деректері (`PS3_GAME/USRDIR/...`): қолданба `PS3PORT_FS_ROOT`-ты өзі
орнатады — `Android/data/kz.inurasi.contrastport/files/gamedata`. Осы бумаға
`PS3_GAME/USRDIR` мазмұнын көшіріңіз (мысалы `adb push PS3_GAME
/sdcard/Android/data/kz.inurasi.contrastport/files/gamedata/`). Жол native
логқа `PS3PORT_FS_ROOT=...` болып жазылады.

## Шектер (әділ тізім)

- Нақты `EBOOT.ELF` файлында және нақты Android құрылғысында ештеңе
  тексерілмеді: репозиторийде ойын файлы жоқ. Барлық тест — синтетикалық
  fixture. Алғашқы нақты іске қосуда қолдаусыз команда, белгісіз NID немесе
  қате құрылым анықталуы ықтимал; `analyze` мен runtime қате хабарлары қай
  компонент жетіспейтінін нақты айтады.
- HLE шақыру конвенциясы: `sc` + r11 = 32-бит NID. Егер сіздің ELF-те
  импорттар басқаша (мысалы, r11 = stub мекенжайы) кодталса, `analyze` `sc`
  орындарын көрсетеді, бірақ сол форматты қосу керек болады.
- `cellPadData` құрылымының орналасуы (len=24, батырмалар +4-те) PSL1GHT
  үлгісіне сәйкес; нақты ойын күткен орналасу әртүрлі болуы мүмкін.
- RSX: тек clear + present. Нақты ойын графикасы (шейдер, текстура, буфер)
  үшін RSX → Vulkan аудармасы керек.
- FPU: FPSCR, дөңгелектеу режимі, NaN/exception семантикасы модельденбейді;
  `fres/frsqrte` дәл есептеледі; `OE` нұсқаларында OV жалаушасы жоқ.
- VMX: жоғарыдағы тізім ғана; қалған VMX командалары тұзаққа айналады.
- Бір ағын: `lwarx/stwcx.` резервтік белгі ретінде, бірнеше PPU ағыны жоқ.
- Android UI (Play қабаты, Vulkan терезесі, енгізу) құрылғыда тексерілмеді.

## Құқықтық шекара (әр талап жеке)

- **ELF/PKG оқу**: ашықформатты метадеректерді оқу заңды. Бұл жобада PKG
  шифрын ашу, RAP/RIF, NPDRM жоқ.
- **Ойын файлы**: пайдаланушы өзінің заңды көшірмесінен алынған декодталған
  `EBOOT.ELF` және ойын деректерін өзі береді; олар репозиторийге кірмейді.
- **Тарату**: порттың коды мен құралдары таратылады; ойын кодынан жасалған
  `lifted.cpp`/APK тек пайдаланушының өз құрылғысында/құрастыруында қалады
  (`.gitignore`).
- **Эмуляция / статикалық рекомпиляция / compatibility runtime** — үш бөлек
  міндет: бұл жоба статикалық рекомпиляцияға (1–4) және compatibility runtime-ға
  (5–6) арналған; толық PS3 эмуляторын жасамайды.

## Келесі қадамдар

1. SPU/SPURS: SPU float нұсқаулары (`fma/fms/frest/frsqest/cflts/...`),
   SPU-дан PPU-ға сигнал, `cellSpursSendWorkloadSignal`, SPU жақ event flag
   Wait (SPU тапсырмасының күту слот іздерін толтыру).
2. Ойын деректері (`PS3_GAME/USRDIR`) қосылғанда `0x178C4` маңындағы
   `DISPFAIL` себебін тексеру (виртуалды әдіс 0 қайтарады).
3. RSX → Vulkan: шейдер (NV30/RSX ISA → SPIR-V), текстура, буфер, draw
   құбырын қосу.
4. HLE тереңдету: `cellFs`/`cellSaveData`, `cellSysmodule`, `cellAudio`,
   `sys_ppu_thread` (көп ағын), `sys_event_queue`.
