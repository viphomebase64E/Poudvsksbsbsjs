# PROGRESS.md — история прогресса

## 2026-12-13 — Contrast (NPUB31364): импорт базы + фаза 1 (аудит) + прототип PKG-конвейера

- **Контекст:** новая задача — Android Native Port игры Contrast (PS3, NPUB31364)
  на базе инфраструктуры Ice Age 3 (промпт в `PromtQ.txt`). Рабочая ветка —
  `arena/a4450e6a-poudvsksbsbsjs` репозитория `viphomebase64E/Poudvsksbsbsjs`;
  база импортирована из `INurasI/Mancjosgagah` @`f5e12ab` (ветка
  `arena/4393ab81-mancjosgagah`, провенанс зафиксирован в коммите `671450d`).
- **Фаза 1 (аудит) ВЫПОЛНЕНА:** прочитаны все memory-файлы (AGENTS/mid/PROGRESS/
  NEXT_STEPS/DECISIONS/BUGS/TEST_RESULTS/BUILD_HISTORY/docs), изучены
  `sp00nznet/ps3recomp` (найден authority для PKG — `tools/pkg_extract.py`)
  и `timboat/demons-souls-recomp` (Android-референс). Созданы обязательные
  документы: `CONTRAST_STATUS.md`, `CONTRAST_ARCHITECTURE.md`,
  `CONTRAST_COMPATIBILITY.md`, `CONTRAST_TESTS.md`; решения D11–D15.
- **Фаза 2 (прототип):** `tools/pkg_analyzer.py` — Stage-1 анализатор PS3 PKG
  (auto-detect keystream finalized AES-128-CTR PS3_GPKG / debug SHA-1; таблица
  записей; PARAM.SFO/Title ID/регион; сверка с `config/contrast.json`;
  извлечение модулей с traversal-защитой; CLI с отчётами). 13 новых тестов
  (suite 89/89), AES — FIPS-197 KAT. PSP-пакеты — явный отказ.
- **Фаза 4 (каркас приложения):** `android-contrast/` (D11): `PkgInstaller.java`
  (PKG на устройстве: inspect/quickVerify/MD5/установка с resume +
  install-state.json + «Проверить файлы»), `ContrastLauncherActivity` (SELECT
  GAME → PLAY, свой нуар/ар-деко дизайн, настройки графики/управления,
  диагностика), `ContrastActivity` (без libmain.so — честная диагностика),
  `ContrastGame` (константы + contrast.ini). Java-синтаксис 4/4 (tree-sitter),
  `tools/check_java_syntax.py`, `.github/workflows/contrast-ci.yml`.
- **Границы честности:** реальный NPUB31364 PKG НЕ разбирался (файла нет);
  рекомпиляция/запуск игры не выполнялись; EBOOT SELF (D8) не расшифровывается
  (key revision неизвестен); «1–2 минуты» не измерены. Подробные блокеры —
  `CONTRAST_STATUS.md`.
- **Проверки:** pytest 89/89; py_compile tools; Java tree-sitter 4/4; YAML
  контраст-workflow валиден; базовые 76 тестов Ice Age 3 не сломаны.

## 2026-12-12 — Раунд 16: B-022-диагностика в устройстве — «Захват звука» из меню

- **Пользователь отметил:** Latest APK не менялся (r15 был docs-only) — верно; этот раунд несёт
  КОД: диагностику зззз.
- **Захват звука из панели:** СИСТЕМА → «Захват звука: 15 с» → nativeAudioCapture (JNI) →
  AUDIO_WAV + AUDIO_PORT_RAW(+PORT0) на 15 с; микшер перечитывает env каждые ~2 с (cellAudio
  c915d628→d8f785bc); файлы audio_capture_mix.raw (~5.7 МБ) + audio_capture_port0.raw (блоки
  голосового порта — дефект зззз живёт в них) попадают в «Экспорт диагностики» целиком.
- **SPURS-аргумент дефолт-on** (spu_channels 26771289→997858f9): LS[0x2FD0] num=0-задачи в логе.
- **Проверки:** Unit 69/69; verify 20 файлов; cellAudio+spu compile OK; android_main OK; Java OK;
  самотест обе ветки PASS (вшит в CI).

## 2026-12-12 — Раунд 15: clock-фикс доказан числами (gaps ≈ 0); остаток «зззз» = новая ветка B-022

- **Пользователь подтвердил**: «Істелінген сияқты» — гарбл исчез, речь разборчива. g17 доказывает
  числами: gaps 0 в большинстве окон; 23 gap-блока за сеанс, кластеры только на входах в новые
  зоны (кадр 2905 = 1265 мс компиляций — prewarm не видел этих вариантов). Остаточные одиночные
  5.3-мс дырки слышны как короткие пип, не гарбл.
- **Остаток:** «ззззз» в озвучке слонов — непрерывный, гэпами не объясняется → новая ветка B-022:
  голос/семпл-специфичный дефект (SPU ADPCM лупинг / неподдержанный SPURS-сисколл num=0, 24 строки
  в логе). Следующий шаг — AUDIO_PORT_RAW-дамп и SPURS-диагностика, не слепой фикс.
- **7-й пункт Досымжана (меню/UI) закрыт раундами 10–11** (B-016/B-017: влезание, якорь, тапы).
- FPS: 44–58 @0.75 (worst только на входах в зоны — компиляции новых вариантов; известный
  честный остаток r11).

## 2026-12-12 — Раунд 14: гарбл «хзазпзахазпз» — burst-пейcинг ронял notify-очередь гостя

- **g16-доказательства:** [audio-peak] работал — микс нёс здоровую энергию (0.2–0.52, тишина только
  в меню до 32 с) при полном слуховом гарбле → поряхдок сэмплов, не энергия. Ни одного [audio-dev] —
  паузы не было. FPS не изменился (36–41 @0.75 — гост-CPU-предел, см. раунды 7/12).
- **Корень (код):** Android-микшер пейсил глубиной очереди; AAudio тянет 960-кадровые bursts
  (≈3.75 блока) → смешивание burst'ами → notify-события burst'ами → одноглубокая notify-очередь
  FMOD роняла события → игра писала меньше потребления → миксер читал протухшие блоки кольца.
  Windows-путь уже переписан на часы по той же причине (документировано в fork'е).
- **Фикс:** clock-pacing дефолт на Android (5.33 мс/блок, 1 notify на период, очередь ≤6 блоков —
  как десктопы); self-heal перенесён в clock-ветку (опрос SDL-paused 0.5 с); AUDIO_GAPS дефолт +
  «gaps» в [audio-rate] — прямая числовая метрика гарбла. Самотест CI теперь гоняет ОБЕ ветки.
- **Честный компромисс:** запас очереди при часах ~32 мс — редкий гост-хич >32 мс даст короткий
  повтор вместо постоянного гарбла; [audio-gap] покажет каждый такой случай с RSX-кадром.

## 2026-12-12 — Раунд 13: звук доказан БЕЗ устройства (CI-самотест) + [audio-peak] на устройство

- **g15-анализ:** все аудио-счётчики здоровы весь сеанс (187.5/187.5, dry 0, paused 0, dev 21,
  ни одного stall) при слуховой тишине у пользователя → гипотеза r12-паузы не подтвердилась на
  этом логе; неизмеренным остался КОНТЕНТ (громкость) и физический выход телефона.
- **Пользовательская просьба выполнена:** «Дыбысты эмулятор арқылы тексер; менің тексеруімсіз ақ
  істегенін білу қажет» — написан `tools/audio_selftest.c` (+ `ci_audio_selftest.sh`, стабы vm):
  патчтеленный cellAudio.c на SDL3-dummy + фейковый гост (синус BE-блоками): RMS 0.212/с, 187.5
  blocks/s, пауза стрима → самовосстановление за 1.5 с → звук продолжился. Шаг вшит в
  linux-runtime CI — каждый ран теперь доказывает звук без устройства. Локально PASS; CI
  49018683575 SUCCESS.
- **Инструмент на устройство:** `[audio-peak]` дефолт-on на Android (cellAudio f1a3c073) —
  следующее устройство-лог отвечает, производит ли игра звук в момент тишины.
- **Инфра-сбой:** Android-сборка a1876cc собрала APK (101M, подписан), но `gh release create`
  упал 3× (storage-flake GitHub); артефакт тоже не скачивался. Ретриггер push'ем
  android/README (cd8605b) — релиз появится от этой сборки.

## 2026-12-12 — Раунд 12: звук умирает полностью → SDL-стрим самовосстановление (g14)

- **Доказано g14:** прогрев пайплайнов работает («73 of 73 built ahead, 0.1 s»; worst хич 126 мс
  вместо 1052). Звук при этом умирает ЦЕЛИКОМ при здоровом логе до конца (187.5/187.5, dry 0) —
  умирает уровень НИЖЕ гост-очереди: SDL-стрим/AAudio-устройство. Он создавался один раз и никогда
  не восстанавливался: Android ставит его на паузу при кратковременной потере фокуса (согласуется
  с миллисекундными миганиями экрана) или отвал устройства → тишина навсегда.
- **Фикс:** cellAudio-оверлей (58b02630 → 24078aad): stall-детектор (очередь на target ≥1.5 с →
  SDL_ResumeAudioStreamDevice; ≥5 с → полное пересоздание стрима), retry стрима каждые 5 с в
  ветке «нет устройства», [audio-rate] теперь несёт `dev N paused P` — следующий лог точно
  назовёт болезнь. Мигания — B-020 OBSERVED: слепо не чинились; [audio-dev]-строки дадут
  корреляцию миганий с аудио-паузами.
- **Проверки:** Unit 69/69; verify 19 файлов; cellAudio compile OK (desktop + Android).
- **Честный статус 60 fps (g14, RSX_SCALE=0.75):** mean 22.9 мс → 43 fps, GPU 22-23 мс —
  GPU-bound на 0.75. На 0.5 GPU ~12 мс → предел ставит гост-CPU ~23 мс (43-44 fps). ≥60 требует
  гост-CPU <16.6 мс — это лифт-работа (вывод r7 остаётся); настроек, которые это дают, в форке нет.

## 2026-12-12 — Раунд 11: горизонтальный якорь панели + прогрев пайплайнов (g13)

- **Меню (B-017):** g13-скриншот доказал корень «меню дұрыс көрінбейді» — общий text-Paint
  CENTER-выровнен, drawPanel якорил метки слева → левая половина каждой строки срезалась клипом
  («Графика: 640x360» читалось как «ика: 640x360»; шапка «ЗВУК И УПРАВЛЕНИЕ» → «И УПРАВЛЕНИЕ»).
  drawPanel теперь рисует LEFT (шеврон CENTER), исходный align восстанавливается. Вертикальный
  r10-фит работает (скриншот: все 18 рядов в панели без скролла).
- **Дыбыс (B-018):** g13-лог доказал очередь здоровой (dry=0 весь хвост, [WAIT]=0 — троттлинг r10
  работает), а «қату» = стопы самой игры: кадр 4119 = 1052 мс компиляций Vulkan-пайплайнов, opaque
  draw'ы ждали 310–350 мс, гост-потоки копились на lwmutex (LWM-строки) → аудио-контент замирал.
  Корень: PS3RECOMP_GUEST_DIR/RSX_GUEST_PREWARM не задавались на Android → гост-список пайплайнов
  не писался, прогрев форка не работал. Оба env заданы (`files/cache/guest`); 1-я сессия пишет,
  2-я строит всё на бут-экране. Драйверный vkpipelines.bin удешевляет повторные компиляции.
- **Проверки:** Unit 69/69; android_main syntax OK; Java tree-sitter syntax OK. CI: Linux runtime
  49001142412 SUCCESS, Android 49001142359 SUCCESS → релиз `beta-74ebf2529e` (APK 105 296 520 B).
- **Честный остаток:** новые варианты шейдеров на впервые посещаемых уровнях компилируются в игре
  (дизайн форка: opaque-wait, пропуск оставлял бы дыры в геометрии); `RSX_ASYNC_OPAQUE_WAIT=0` в
  ini меняет их на однозкадровый pop-in. Ожидание устройства: метки меню целиком, строка
  «N of M listed pipelines built ahead» в бут-логе со 2-й сессии, отсутствие стоп-кластеров
  компиляций в игре.

## 2026-12-10 — Этапы 6–8 реализованы: сенсорное управление, бэкапы сохранений, launcher

- **Этап 6 (управление):** `TouchControls.java` (адаптация MIT-референса
  timboat/demons-souls-recomp + расширения) — два плавающих стика, кнопки, плечи,
  D-pad, START/SELECT/R3, мультитач; скрывается при подключённом геймпаде. Состояние
  идёт через JNI (`TouchControls.nativeTouchPad` → `android_main.cpp` →
  `cellPad.c ps3_pad_touch_set`) и мержится в порт 0 третьим verified SDK-оверлеем
  (base `bbcdf5ab..` → patched `b92a3cad..`): кнопки OR-ed, тронутый стик побеждает,
  давления следуют мерж-кнопкам. Хост-компиляция не меняется (новый код в
  `#if defined(__ANDROID__)`). Раскладка (позиции+масштаб, стики, прозрачность)
  сохраняется в `files/touch_layout.json` экранно-относительными долями;
  `IA3_TOUCH_EDIT=1` в iceage3.ini включает редактор (drag/SIZE±/OP±/SAVE),
  `IA3_TOUCH_OPACITY` — начальную прозрачность.
- **Этап 7 (сохранения):** `Saves.java` — backup/restore простым копированием
  каталогов реальных корней сохранений (`gamedata/` от PS3_GAMEDATA_ROOT,
  `hdd0/home/`; cellSaveData хранит в `{gamedata}/dev_hdd0/home/00000001/savedata/`),
  таймстемп-каталоги `backups/`, restore затирает цели заранее (точный), кэш hdd1
  не бэкапится (run чистит сам), держатся 10 последних. Восстановление — до запуска игры.
- **Этап 8 (launcher):** `LauncherActivity.java` — новый LAUNCHER в манифесте:
  статус игровых файлов (`game/PS3_GAME/USRDIR/EBOOT.elf`; выбор ISO на устройстве
  не предусмотрен — D4), «Играть», настройки из iceage3.ini (PS3_VERBOSE,
  SPU_INTERP_UNLIFTED, PS3_NO_SAIL, PS3RECOMP_VK_GUEST_PROGRAMS, IA3_TOUCH_OPACITY;
  чекбоксы показывают эффективные дефолты android_main.cpp), бэкапы сохранений,
  диагностика — хвост `files/logs/last_run_err.txt`. `IceAge3Activity` запускается
  явно и больше не exported.
- **CI:** три зелёных Stage 3 прогона: `48510711091` @`4ef3e04` (база), `48528092388`
  @`534c690` (+Этап 6), `48536836320` @`b243342` (+Этапы 7–8). Релизы
  `beta-4ef3e04d87`, `beta-534c690eaf`, `beta-b243342738` (подписанный APK ~95.8 MB).
- **Инфра-находка:** runs-list API на runner'е отвечает прерывисто (в одном job —
  6 пустых попыток дискавери подряд, затем те же запросы 3× успешны: total=120,
  32 Recomp runs, selected верный). Фикс `534c690`: запрос без `--paginate` (новейший
  успешный run всегда на первой странице) + 10 попыток × 15s. Компактные диагностики
  (total/count/selected) оставлены в error-пути.
- **Этап 4 (RSX→Vulkan) — интеграция завершена:** наш `build_so.sh` не передавал
  `PS3RECOMP_RSX_VULKAN=ON` (опция в pinned CMake opt-in), поэтому libmain.so не
  содержал Vulkan-бэкенд, а `PS3RECOMP_VK_*` env были неактивны — на устройстве был
  бы чёрный экран. `fe7cd58`: флаг добавлен (+ `PS3RECOMP_FFMPEG_RUNTIME=OFF` для
  паритета с референсом); зелёный прогон `48540204609` @`fe7cd58`, релиз
  `beta-fe7cd58113`. glslang 15.4.0 в arm64-prefix даёт гостевые программы
  (HLSL→SPIR-V), vulkan/vulkan.h берётся из sysroot NDK, libvulkan грузится в рантайме.
- **Этап 5 (аудио) — Android-опыт:** оверлей `cellAudio.c` (base `0fb01257..` →
  patched `c30a57ea..`): SDL ставит устройство на паузу в фоне, микшер продолжал
  копить очередь (у референса — 14 s за минуту). SDL event watch ставит atomic-флаг
  на WILLENTERBACKGROUND, submit дропает блоки, на возврате — ClearQueuedAudio и
  снятие флага. Хост-компиляция не меняется. Пятый зелёный прогон `48547000290`
  @`af4c5bb` — релиз `beta-af4c5bb737` (итог: все 5 SDK-оверлеев: fiber, affinity,
  cellPad-touch, cellAudio-bg; Vulkan-бэкенд; Этапы 6–8 в APK).
- НЕ доказано запуском: всё перечисленное собрано и проверено компиляцией/юнит-тестами,
  но не запускалось на TECNO Spark Go 1. Реальное поведение (раскладка под большие
  пальцы, сохранения, запуск через launcher) — предмет следующего этапа (QA на устройстве).

## 2026-12-10 — Этап 3 (Android) завершён: первый зелёный CI-прогон и beta APK

- **Android beta build (Stage 3) run `48510711091` на commit `4ef3e04` — SUCCESS.** Все
  фазы зелёные: гейт-трансфер Stage 2 → lift → SDL2 2.30.12 + glslang 15.4.0 arm64-v8a →
  NDK `libmain.so` → подписанный APK → artifact `ice-age3-apk-48510711091` (27.4 MB zip) →
  GitHub Release `beta-4ef3e04d87` (подписанный `app-release.apk`, 95.8 MB, -beta1).
- Гейт D3 реализован как transfer: workflow автообнаруживает последний успешный Recomp run
  ветки, сверяет 11 lifting-путей между его commit и текущим HEAD (run `48500236751` @
  `b7a921e` — свежая сертификация overlay-коммитов), ревалидирует strict gate по manifest.
- Цепочка блокеров шага `libmain.so (NDK arm64-v8a)` и их фиксы (каждый — verified):
  1. `no ppu_recomp.h` — vendored шаблон жёстко требовал PPU_DIR `modules/EBOOT/ppu`;
     slug фактический — hash-suffixed. `0dcf92f`: build_so.sh находит модуль по его
     расшифрованному `source/EBOOT.elf` вместо хардкода slug.
  2. bionic не реализует getcontext/makecontext/swapcontext/setcontext — pinned
     `cellFiber.c` не компилировался. `879ed35`: `SDK_ANDROID_FILE_OVERLAYS`
     (content-hash гард: base `d9896247..` → patched `efe6d3fa..`) — `__ANDROID__`-ветка
     по подходу референс-порта (host_create = fail как no-host-stack; resume/yield abort;
     fiber_leave без свитча). Заголовок титула не импортирует libfiber. Хост-компиляция
     байт-идентична (новые строки только внутри ветки).
  3. `pthread_setaffinity_np` (glibc-only; bionic с API 36) в `win32_compat.c`. `b7a921e`:
     второй overlay (base `d300c8ce..` → patched `08102d63..`) —
     `sched_setaffinity(pthread_gettid_np(pt), ...)` по референсу. Символьный sweep всех
     undefined-символов host-сборки vs bionic export set (AOSP libc/libm/libdl map.txt)
     подтвердил: других libc-гэпов нет.
  4. `SDL.h` не найден для `android_main.cpp` — SDL2 include dirs у рантайма PRIVATE,
     а `android_main.cpp` Android-only, поэтому host smoke его никогда не собирал.
     `10d80d1`: `main`-цель линкует `SDL2::SDL2` из arm64-prefix (заодно DT_NEEDED
     libSDL2.so для упаковки APK).
  5. `fopen(path)` со `std::string` + нет `#include <SDL_system.h>` для
     `SDL_AndroidGetExternalStoragePath`. `b2562bf`: `fopen(path.c_str())`, include добавлен.
     android_main.cpp теперь проверяется host `g++ -fsyntax-only -D__ANDROID__` с реальными
     SDL2-заголовками и стабами `android/log.h`/`jni.h` (rc=0) — локальная проверка без NDK.
  6. линкер: `undefined symbol: __android_log_print`. `4ef3e04`: `target_link_libraries(main
     PRIVATE log)`.
- `ee0b717`: диагностика падений — аннотация с error-строками (`error:|FAILED:|CMake Error`)
  вместо предупреждающих хвостов + артефакт `ice-age3-buildlogs-<run>` с полными хвостами
  консольных логов.
- НЕ доказано запуском: APK собран и подписан, но не запускался на устройстве
  (статический лифт + компиляция ≠ работающая игра). Следующий этап — реальное
  тестирование на TECNO Spark Go 1 и Этапы 6–8 (fps-нормализация, сохранения, мелкие
  доводки) по мере нахождения фактических проблем.

## 2026-12-10 — Этап 2 завершён: строгий гейт PPU/SPU PASSED

- **Recomp run `48472986586` на commit `c6bd6e0` — SUCCESS (9m57s, check-run `148901582337`).**
  Впервые строгий Stage 2 гейт пройден полностью: `functions=34537/26860`, `missing=0`,
  `failed_modules=0`, `TODO=0`, `unsupported=0`, потерянных continuations/внешних целей = 0;
  все найденные PPU NID сопоставлены зарегистрированным HLE handlers (unresolved imports=0);
  SPU `candidates=2, registered=2, unsupported=0, complete=True`. CI run `48472986571` — success.
- Путь от baseline `48350480632` (TODO=15556, 35 unresolved): verified HLE overlays
  `7e97938` (cellL10n), `2f5fc7b` (mcrfs), `80c2e58` (cellSail, 24 NID), `5f8458b`
  (sha-гард data-words), `fd62207` (cellResc/cellGcmSys/cellSaveData), `64372d2`
  (sysPrxForUser + 6 audited ctx handlers), `88f6ac3` (cellMsgDialog + sceNpTrophy) —
  36 overlay NID, 1280 generated handlers + 6 audited runtime context handlers, 93 модуля.
- `544267c`: лифтер-фикс «потерянных продолжений» — регистрация main-function fallthrough,
  repair хвостовых границ, emit-guard за краем code-окна (overlay pinned lifter
  `471c73de..→4b384758..`, `EXPECTED_INSTRUMENTED_SHA256→448db902..`). Каждый патч проверен
  синтетическими PPC-пробами (pristine даёт marker, overlaid — нет).
- `ea34a02`+`6846244`: fail-visible диагностика (crash-manifest, консоль-хвост в ::error
  annotations, stderr-прогресс/таймауты харнесса). Выявила: каждый Recomp run с `64372d2`
  падал в `verify_hle_overlay_runtime` — раньше это маскировалось MEGA-инфра сбоями.
- `c6bd6e0`: корневая причина — gcc 14 на ubuntu-latest делает implicit declaration ошибкой;
  фикстуры sysPrx/msgdialog/trophy вызывали `ppu_hle_register_all()` без объявления.
  Объявления добавлены; харнесс больше не использует blanket `-w`, вместо него
  `-Werror=implicit-function-declaration/-Werror=incompatible-pointer-types/-Werror=int-conversion`.
- D3-гейт открыт: Android-интеграция (Этап 3) разрешена после подтверждённого гейта.

## 2026-12-09 — Этап 0: аудит и фундамент

- Изучен публичный репозиторий; на старте был только `README.md`.
- Выполнен аудит `ps3recomp` (MIT), `demons-souls-recomp` (MIT) и `Resistance2Port`
  (с отдельным учётом GPL-2.0 RPCS3-патча). Подробности — `docs/AUDIT.md`.
- Проверена публичная страница MEGA: `Lednikovyj period 3 - E'ra dinozavrov (Russia).iso`,
  заявленный размер 4.11 GB. Это не подтверждает структуру ISO, Title ID или регион.
- Базовый фундамент отправлен в GitHub коммитом `aca4b4e` на
  `arena/4393ab81-mancjosgagah`.
- Ни ISO, ни рекомпиляция, ни Android/APK не были выполнены.

## 2026-12-09 — исправление и усиление конвейера

- MEGA-загрузчик использует MEGAcmd/`mega.py==1.0.8`, требует HTTPS file-link,
  проверяет встроенный MEGA MAC и SHA-256; настоящий сетевой download не тестировался.
  MEGA URL/key удалён из публичного config/test/workflow; recomp workflow требует GitHub Secret
  `MEGA_LINK` и проверяет его наличие до checkout крупных зависимостей.
  Исправлены повреждённый manifest и уборка временной загрузки через `TMPDIR`.
- ISO-анализатор разбирает стандартные PSF entries, работает потоково, считает SHA-256,
  извлекает только нужные модули во временный каталог и блокирует Stage 1 при неполных
  метаданных, неизвестном регионе, нестандартных основных путях или multi-extent модулях.
- Добавлен `tools/recompile_game.py`: SELF/fSELF, PPU EBOOT, PRX-релокации, SPU discovery,
  HLE NID inventory и dependency graph по библиотеке/NID. EBOOT exports независимо разбираются
  через закреплённый `elf_parser.py`; PRX imports/exports сверяются с ELF-таблицами. Любые
  неполные/неоднозначные/unlinked dependencies и data imports/exports блокируют PASS.
- `tools/recomp_stats.py` проверяет найденные PPU-функции, TODO/unsupported, внешние цели,
  dependency inventory, релокации, HLE imports, полный SPU inventory и ошибки pipeline.
  Отсутствие SPU-кандидатов само по себе PASS не даёт.
- Workflow закрепляет `ps3recomp` commit `e85647a...` и MIT SELF-tools commit `50e2e9a...`;
  ISO/SELF/PRX/C/C++ остаются во временном runner-каталоге. Artifact path больше не зависит
  от env, записанной через `$GITHUB_ENV`; перед upload staging допускает только JSON manifest.
  В job добавлен безусловный финальный отказ при непройденном гейте, `continue-on-error`
  на шаге лифтинга/статистики удалён.
- Проверки локально: **36/36 unit-тестов**, `py_compile`, CLI, синтетические ISO/dependency cases,
  YAML/schema validation и `bash -n` всех 18 shell-шагов прошли.
- Push commit `8c3de71`: CI tools прошёл (Actions run `48253083466`). Recomp workflow
  (`48253083315`) завершился на preflight: переменная `MEGA_LINK` в job оказалась пустой;
  ISO download, Stage 1 и лифтинг не запускались. Только отчётный artifact (1.8 KB), без игровых файлов.
- Этапы 1/2 остаются незавершёнными; перед повторным запуском владелец должен настроить
  Actions Secret `MEGA_LINK`.

## 2026-12-09 — дополнительные fail-closed workflow-гейты

- CI теперь запускается при изменении любого workflow; добавлены action schema validation,
  YAML parsing и `bash -n` для всех встроенных shell-шагов.
- Android build workflow принимает только успешный Recomp run того же репозитория,
  ветки и commit, скачивает только report artifact и повторно проверяет manifest через
  `recomp_stats.py`. Пока Runtime/Gradle/APK нет, job явно завершается ошибкой; сборка
  не изображается успешной.
- QA workflow больше не запускает пустой Android emulator job и не выдаёт ложный PASS;
  он явно сообщает, что APK и тестовые сценарии ещё не реализованы.
- Локальная проверка: 36/36 unit-тестов, `py_compile`, CLI, action-validator и YAML/shell
  validation всех 4 workflow (19 `run`-шагов) прошли. GitHub CI run `48262383549` на commit
  `3de3e83` — success (тесты, workflow validation, CLI). Реальных игровых данных нет.

## 2026-12-09 — реальные Stage 1/2 результаты и диагностика

- Recomp run `48286866030` на `d84bceb8ad3a39aeb1a3368ab1c5bed0138c73cb`: Secret preflight, ISO download, ISO analysis, SELF self-test/key setup и разбор EBOOT/PRX прошли; workflow дошёл до Stage 2.
- Строгий Stage 2 завершился FAIL. EBOOT сообщила 15 556 TODO-инструкций (`.word: 15 216`, `rld: 40`, `vmx_x531: 19`, `vmx_x35: 13`, `ld: 8`, `std: 7`) и continuation blocker; HLE/dependency inventory содержит 42 нерешённых NID/edges. Подробности занесены в `BUGS.md`.
- SPU inventory фактического run: 2 кандидата, 2 registered, 0 unsupported, `complete=True`.
- Metadata-only artifact run `48286866030` размером 16 KB создан, но `gh run download` в sandbox завершился `EOF`; поэтому полный JSON/Markdown отчёт не изучен локально и точные сведения Title ID/region/version/hash не перенесены в `compat/`.
- CI run `48286866024` на `d84bceb` завершился success. Он предшествует текущим диагностическим изменениям.
- Добавлена comment-only instrumentation закреплённого `ppu_lifter.py`: сырые instruction words остаются только во временном generated C/C++ и используются для агрегирования opcode-групп; в manifest публикуются только family counts. Новый реальный прогон ещё не запускался.
- После этих изменений локально: **46/46 unit-тестов**, `py_compile`, `git diff --check`, action-validator, YAML/shell и embedded strict-gate Python syntax — PASS.

## 2026-12-09 — Stage 2 opcode-family diagnostics (run 48298065667)

- Recomp run `48298065667` на `ceefced7878175fc9ec1fd1acc7cb63314e3dcd7`: ISO download, Stage 1 и SELF setup прошли; строгий Stage 2 снова FAIL. Текущая сводка: `functions=34537/26860`, `missing=0`, `failed_modules=1`, `TODO=15556`; continuation blocker; unresolved HLE/dependency records=42. SPU inventory 2/2 registered, `complete=True`.
- Group diagnostics (`encoded=15556/15556`): `op00:10531`, `op11:634`, `op09:444`, `op01:401`, `op16:351`, `op05:349`, `op3F_xo3AC:311`, `op06:278`, `op3F_xo3C0:226`, `op3F_xo3C8:122`, `op3F_xo2CA:75`, `op3F_xo3A6:69`. Сырые слова в report не выводились.
- Сопоставление с pinned `ppu_disasm.py` подтвердило, что major families без decoder branch попадают в generic `.word`; `op11` (hex, primary 17) распознаётся только как `sc` при установленном bit 30; неизвестные FP XO в `op3F` дают `.word`, unknown op4 VMX получает `vmx_x...`. Это причина TODO на уровне пути декодера, но не доказывает ISA-valid encoding или игровую достижимость без raw word/context.
- Подтверждена диагностическая потеря суффикса `?`: старый regex показывал `rld??`, `ld?`, `std?` как `rld`, `ld`, `std`. На следующую версию добавлены address marker только во временном generated file, необязательная Capstone reference-классификация и aggregate counts `distinct/zero/max-repeat`; manifest/annotation сохранят только mnemonic/family/shape counts, gate остаётся неизменным.
- Artifact `ice-age3-analysis-48298065667` (16,604 bytes) существует; GitHub API/check annotations доступны. `gh run download` и endpoint run logs завершились `EOF` на signed storage host, поэтому JSON/Markdown локально не прочитан. Не считать annotations заменой полного manifest.
- CI `48298065856` на `ceefced` — success, но он предшествует этой расширенной диагностике. Текущие локальные проверки: 48/48 tests без Capstone и 48/48 с Capstone, `py_compile`, `git diff --check`, action-validator, YAML, 20 shell steps и embedded Python syntax — PASS.
- Исправлений PPU-семантики не сделано; следующий Recomp run нужен для проверки расширенной диагностики. Игровой PASS не заявляется.

## 2026-12-09 — Capstone reference results (run 48301655900)

- Recomp `48301655900` на `a5894f323c86e401495bb5c9f98b36e81219a729`: ISO download, Stage 1, SELF setup прошли; strict Stage 2 FAIL с теми же основными blocker-ами (EBOOT TODO=15 556, missing continuation, unresolved HLE/dependencies=42). CI `48301655769` на этом commit — success.
- Capstone 5.0.7 распознал 108 из 15 556 TODO words; 15 448 не распознаны. Из `op00:10531` не распознаны 10 508; остальные 23 Capstone распознал. Все остальные top-11 families в reference summary остались полностью unrecognized. Shape: 4 018 distinct words, 2 665 zero words, max repetition 2 665. Сами non-zero words не публиковались.
- Исправлен suffix parser: мнемоники теперь отражены как `.word:15216`, `rld??:40`, `vmx_x531:19`, `vmx_x35:13`, `ld?:8`, `std?:7`. По pinned decoder видно fallback route; Capstone unrecognized не является доказательством reserved/invalid encoding, а recognized words ещё надо разложить по family/mnemonic.
- Artifact `ice-age3-analysis-48301655900` размером 17 668 bytes создан, но `gh run download` вернул `EOF` на signed storage host; check-run annotations доступны, полный JSON/Markdown не изучен.
- Чтобы получить недостающую per-family разбивку без artifact ZIP, в текущей рабочей копии добавлена annotation на каждую из 12 крупнейших групп с Capstone recognized/unrecognized, top mnemonics и shape counts. PPU semantics не менялись; локально после этого изменения 48/48 tests без Capstone и 48/48 с Capstone, py_compile, diff-check, YAML/shell/embedded Python и action-validator — PASS. На момент этой записи новый real Recomp run ещё не запускался.

## 2026-12-09 — per-family annotations (real run 48303427064)

- На commit `995f06de0e6facdd3e826da6a08ada1f75f1687e` GitHub CI run `48303427104` прошёл; real Recomp run `48303427064` загрузил ISO, прошёл Stage 1 и SELF setup, но завершился FAIL на строгом Stage 2. Сводка: `functions=34537/26860`, `missing=0`, `failed_modules=1`, EBOOT `TODO=15556`, continuation blocker, unresolved HLE/dependency records=42. SPU inventory: 2/2 registered, 0 unsupported, `complete=True`.
- Aggregate PPU TODO shape: `encoded=15556/15556`, `distinct=4018`, `zero=2665`, `max-repeat=2665`; Capstone 5.0.7 распознал 108, не распознал 15 448. Top groups остались прежними.
- Check-run annotations `148301461646` доступны через GitHub API. Per-family детали видны только для первых шести групп: `op00` (23 Capstone `attn`, 10 508 unrecognized), `op11`, `op09`, `op01`, `op16`, `op05` (по 0 recognized). В API ровно 10 `notice` annotations: четыре общие сводки плюс шесть family details; остальные family/reference/HLE/dependency notices отсутствуют. Workflow code просит до 12 деталей, поэтому похоже на лимит публикации notices на шаг, не на лимит анализа.
- Artifact `ice-age3-analysis-48303427064` (18 793 bytes) создан, но `gh run download` завершился `EOF` на signed artifact-storage host. По коду `scan_lift_output()` сохраняются только агрегаты; raw instruction words намеренно не сериализуются. Поэтому точные 23 слова `attn` проверить из artifact нельзя.
- Подтверждён только Capstone mnemonic aggregate `attn:23` для `op00`. Generic QEMU commit `7223ad1c9ba358d5ead37c5b536061dfe2b3257c` содержит exact ATTN decode; его translation требует `TARGET_PPC64 && !CONFIG_USER_ONLY` и использует model-specific HID0/checkstop/exception path. Capstone smoke-test распознал две близкие reference-кодировки как `attn`; фактические игровые слова недоступны, а generic QEMU behavior не подтверждает PS3 PPU semantics. Никаких PPU semantics не меняли, strict gate не ослабляли.
- Локальные synthetic tests на commit `995f06d`: 48/48 с Capstone и 48/48 без него; эти fixtures не являются real ISO verification. Игровой Stage 2 остаётся FAIL; Android/APK/игровой PASS не заявлены.

## 2026-12-09 — исправление annotation cap и ATTN pattern counter

- Per-family details теперь собираются в одну aggregated GitHub annotation (top-12 вместо отдельных notices), чтобы не потерять последние группы из-за observed 10-notice ceiling.
- `scan_lift_output()` дополнен только diagnostic counter exact matches с generic QEMU ATTN reference pattern, общим и per-family. Сырые words/addresses не сериализуются; результат не участвует в gate и не задаёт PS3 PPU semantics.
- Добавлены synthetic tests на exact-vs-near encoding и одну annotation со всеми 12 семействами. `pytest`: **50/50 PASS** с Capstone и без него; `py_compile`, YAML/shell/embedded Python syntax, action-validator, synthetic inline-workflow check и `git diff --check` — PASS.
- На момент этой записи новый real run ещё ожидался; последующая проверка на ISO описана в следующем разделе `real verification top-32 PPU family diagnostics`. Strict Stage 2 gate не изменён.

## 2026-12-09 — real verification top-32 PPU family diagnostics

- Commit `23ac27b` расширил top family summary до 32 записей; CI `48310144510` прошёл. Реальный Recomp run `48310144494` загрузил ISO, прошёл Stage 1 и SELF setup, но строгий Stage 2 завершился FAIL. API показал, что одна detail annotation обрезана на 4096 символах; synthetic test этого GitHub display limit не выявил.
- Диагностика была ограничена до нескольких сообщений короче лимита, commit `0d27d46`. CI `48311495513` прошёл; real run `48311495560` повторно прошёл ISO download, Stage 1 и SELF setup и FAIL на строгом Stage 2. Check-run `148329546699` содержит 18 annotations, включая две family-details длиной 3447 и 1157 символов. API подтвердил 32/32 уникальные top groups без обрезания.
- Представленные 32 семейства покрывают `14272` из `15556` PPU TODO; `1284` остаются вне top-32 details. Aggregate run: `functions=34537/26860`, `missing=0`, `failed_modules=1`, EBOOT `TODO=15556`; unresolved PPU dependencies=42, unresolved HLE handlers=42. SPU: 2 candidates, 2 registered, 0 unsupported, `complete=True`.
- В `op00` Capstone сообщил `attn:23`; агрегированный exact generic-QEMU pattern counter равен 15. Это только diagnostic/reference data, не подтверждение PS3 PPU semantics; сырые instruction words и addresses не публикуются и не сохраняются в manifest. Никакие PPU semantics не менялись.
- Локальные synthetic tests после chunking: 50/50 с Capstone и 50/50 без Capstone; `py_compile`, diff-check, workflow YAML/shell/embedded-gate validation и synthetic fail-closed проверка прошли. Synthetic результат не является проверкой ISO; реальный Stage 2 всё ещё FAIL и строгий gate не менялся.

## 2026-12-09 — full PPU opcode-family coverage and address redaction

- Реальный Recomp run `48324819246` на commit `f9555d5` показал, что limit был не только в annotation helper: `scan_lift_output()` сам сериализовал лишь top-32 groups. Coverage summary подтвердил 32 groups / 14 272 TODO, 1 284 без family attribution.
- Commit `c571164` удалил cap на serializing `unsupported_instruction_opcode_groups` и per-family details. Та же change убрала `missing_functions_sample` и `missing_continuation_addresses` из report metrics и исключила адресный suffix из pipeline failure; gate по-прежнему использует counts.
- CI run `48326840975` на commit `c571164` — SUCCESS. Реальный Recomp run `48326840846` прошёл ISO download, Stage 1 и SELF setup, но строгий Stage 2 снова FAIL: `functions=34537/26860`, `missing=0`, `failed_modules=1`, EBOOT `TODO=15556`, unresolved dependencies=42, unresolved HLE handlers=42. SPU inventory 2/2 registered, 0 unsupported, `complete=True`.
- Check-run `148384169048` содержит 19 annotations; в family summaries опубликовано 584/584 buckets: 32 top groups с подробными агрегатами и 552 compact family/count records. Сумма `grouped-TODO=15556` совпадает с `module-TODO=15556`; `ungrouped-TODO=0`. Шесть family-related messages длиной 188, 1157, 3447, 276, 3486 и 3487 символов — все ниже 4096; API validation нашла ноль address-like tokens в annotations.
- По primary-prefix aggregate крупнейшие buckets: `op00=10531`, `op3F=1810`/254 subgroups, `op11=634`, `op09=444`, `op01=401`, `op16=351`, `op05=349`, `op13=321`/131, `op06=278`, `op04=178`/85, `op1F=102`/88. Это групповые счётчики, не утверждение о валидных инструкциях/семантике.
- Synthetic tests после изменений: 52/52 с Capstone и 52/52 без; они не подтверждают игру. Семантика PPU и строгий Stage 2 gate не изменялись. Artifact metadata `ice-age3-analysis-48326840846` (25 456 bytes, ID `16296214241`) проверена; ZIP не скачивался.

## 2026-12-09 — HLE symbol candidates and real Recomp rerun

- По 42 библиотекам/NID из run `48326840846` получены 42 hash-validated symbol candidates: 37 по `REG_FUNC`/`REG_FNID` из pinned RPCS3 source и 5 из pinned `ps3recomp` NID database. Run `48334334330` подтвердил те же 42 pairs. Таблица и ограничения доказательности: `docs/HLE_NID_RESEARCH.md`.
- `tools/hle_nid_symbols.py` проверяет NID hash, source, формат и уникальность; на том commit имена добавлялись только как diagnostic metadata. Check-run annotation `148411067680` перечислила все 42 candidates одним сообщением длиной 1 982 символа.
- CI run `48334334159` — SUCCESS. Реальный Recomp run `48334334330` прошёл ISO download, Stage 1 и SELF setup, затем FAIL на строгом Stage 2: `functions=34537/26860`, `missing=0`, `failed_modules=1`, EBOOT `TODO=15556`, unresolved PPU dependencies=42, unresolved HLE handlers=42. SPU `2/2 registered`, `0 unsupported`, `complete=True`.
- Check-run `148411067680` содержит 18 annotations, включая 584/584 opcode-family buckets (32 detailed + 552 compact), grouped/module TODO `15556/15556`, ungrouped `0`; максимальная длина annotation 3487. API scan нашёл ноль address-like tokens и raw-word fields. Metadata-only artifact `ice-age3-analysis-48334334330` (26 092 bytes, ID `16301955362`); ZIP не скачивался.
- Проверка pinned HLE library C source нашла только две прямые `cellL10n` definitions (`l10n_convert_str`, `l10n_get_converter`); их ABI/return contract расходится с RPCS3 registration signature. Отдельный обзор runtime registration был проведён ниже.
- Local verification на этом этапе: **56/56 tests** с Capstone и **56/56** без него; все map hashes проверены. Новая рекомпиляция на том commit подтвердила blockers, но не уменьшила PPU TODO/HLE count. Strict gate не менялся.

## 2026-12-09 — runtime HLE registration audit (code change; before real rerun)

- Подтверждено, что generated `ppu_hle_nids.cpp` inventory не включал `ps3_hle_register_ctx` entries из runtime `ppu_sysprx.cpp`, хотя pinned `templates/project/main.cpp` вызывает `ppu_sysprx_register()` и CMake компилирует этот source.
- Новый `tools/hle_runtime_inventory.py` fail-closed проверяет все 45 прямых registrations в этой функции, точные name/NID/handler definitions для шести подтверждённых handlers и wiring в template. `recompile_game.py` объединяет только эти шесть NIDs с generated C table; generic `crt_ok` registrations не засчитываются.
- Синтетический join с 42 известными library/NID pairs: 6 становятся зарегистрированными HLE handlers; остаются 36 unresolved (среди них два намеренно исключённых `_sys_process_*spawn` success-only stubs). Это не результат ISO run.
- Unit tests для helper покрывают boot wiring, неполный parser и запрет placeholder resolution. Полный прогон перед Recomp: **60/60 tests** с Capstone и **60/60** без; YAML, 20 shell blocks, embedded workflow Python, `py_compile`, diff check прошли. На момент записи real rerun ещё ожидался; фактический результат — в следующем разделе.
- PPU instruction semantics, TODO metrics и строгий Stage 2 gate не изменялись; Android Runtime не начат.

## 2026-12-09 — fresh real Recomp after runtime HLE inventory integration

- Коммит `795a5d035c8b5163c15f3d116cf9c05b9d73bc79` прошёл CI run `48338786136`. Реальный Recomp `48338786385` прошёл ISO download, Stage 1 и SELF setup; Stage 2 завершился FAIL на прежних PPU TODO и оставшихся imports.
- Check-run `148427113473` подтвердил `functions=34537/26860`, `missing=0`, `failed_modules=1`, EBOOT `TODO=15556`, `36` unresolved dependency records / `36` missing HLE imports, SPU `2/2 registered`, `0 unsupported`, `complete=True`. Сравнение с предыдущими 42 показывает, что шесть context-aware runtime handlers теперь учитываются в resolver. Сам gate не менялся.
- Check-run сохранил 584/584 opcode-family buckets: grouped/module TODO `15556/15556`, ungrouped `0`; 18 annotations. Unresolved annotation содержит 36 оставшихся library/NID pairs (1 722 символа); raw instruction words не выводились.
- Local audit exact pinned sources: generated HLE table `1,244` NIDs; runtime parser `complete=True`, `45` direct context registrations, шесть audited allowlisted runtime handlers, сгенерированная+runtime union `1,250` unique NIDs (без пересечения). Это source inventory; ZIP artifact manifest недоступен для прямой сверки этих полей.
- Artifact metadata `ice-age3-analysis-48338786385`: 26 120 bytes, ID `16303451322`. `gh run download` и `gh run view --log` получили `EOF` на signed storage/log host; использованы доступные GitHub check-run annotations. ISO/SELF/PRX/game-generated C/C++ не сохранялись в workspace.
- Полный local suite: **60/60** с Capstone и **60/60** без; CI run success. Строгий Stage 2 FAIL остаётся ожидаемым — `TODO=15556`, 36 unresolved imports, один failed module. Android Runtime не начинать.

## 2026-12-09 — verified `cellPamf` HLE overlay и real Recomp (`48350480632`)

- Новый content-hash-guarded `tools/hle_overlays.py`: fail-closed overlay для `libs/codec/cellPamf.{h,c}` на pinned `ps3recomp` `e85647a` (base/patched SHA-256 проверяются, запись через temporary + `os.replace`, повторный запуск идемпотентен). Overlay исправляет коды libpamf на SDK-значения и реализует `cellPamfReaderSetStreamWithTypeAndIndex` (`28B4E2C1`) с type-relative выбором stream.
- Native fixture `tools/fixtures/test_cell_pamf_type_index.c` компилируется против точного patched `cellPamf.c`, перехватывает `ps3_hle_register`, вызывает generated `ppu_hle_register_all()` и вызывает registered handler через eight-GPR generic adapter: type-relative AVC idx0→abs1/idx1→abs3, M2V→abs0, SDK error codes, uninit/null reader, границы. `recompile_game.py` применяет overlay до лифтинга и отказывает, если verified NID отсутствует в generated table; resolver считает PAMF unresolved без verified registration.
- Helper-проверка на pinned source: ровно одна регистрация `28B4E2C1` в generated tables, all-module table компилируется, fixture линкуется с cellPamf-only registration TU и проходит; CMake glob, `${HLE_NID_TABLE}`, `ppu_hle.cpp` в project CMake, `ppu_hle_init()` в `main.cpp` — wiring audit прошёл. Локально **64/64** tests в обоих окружениях; `py_compile`, `git diff --check`, YAML + 20 shell steps, pinned `test_pamf_uninit_reader.py`, `mktemp -p` — всё прошло.
- Commit `d329172` прошёл CI run `48350480522`. Real Recomp `48350480632` (check-run `148469319629`) прошёл ISO download, Stage 1 и SELF setup; strict Stage 2 FAIL: `functions=34537/26860`, `missing=0`, `failed_modules=1`, EBOOT `TODO=15556`, **35** unresolved dependency records / 35 missing HLE imports, SPU `2/2 registered`, `complete=True`.
- Unresolved annotation (1 664 символа) больше **не содержит** `cellPamf:28B4E2C1` — единственное изменение между `795a5d0` и `d329172` — verified overlay, поэтому снижение 36 → 35 объясняется им; остальные 35 pairs без изменений. Два `_sys_process_*spawn` `crt_ok` registrations остаются намеренно unresolved.
- `gh run view --log` и снова вернул `EOF` (signed storage/log host); ISO/SELF/PRX/game-generated C/C++ не сохранялись. Strict gate не менялся; Android Runtime не начат.

## Этапы 1–8

1. Исследование ISO — реальный run Stage 1 прошёл; точные metadata ещё нужно сохранить из Actions artifact.
2. Полная PPU/SPU-рекомпиляция — запущена на реальном ISO, строгий Stage 2 FAIL; исправление PPU/HLE blockers продолжается.
3. Android ARM64 Runtime — не начат (гейт Stage 2).
4. RSX → Vulkan — не начат.
5. Аудио — не начато.
6. Сенсорное управление — не начато.
7. Сохранения — не начаты.
8. Launcher/APK/QA — не начаты.

## 2026-12-13 — раунд 17 (`SYS_FS_DIGEST` оверлей + ISO-хэш-шаг): B-022 — данные против кода

- g18-анализ `ia3-diag.zip` (Device TECNO KL4, beta-118ff6a944): захват 15 с; порт 0 (8ch, L/R/C);
  mix = ch0+0.707*ch2 поблочно точно (2789/2793, масштаб 1.000); кольцо переписывается (~98%, 0%
  застывших); зззз = гармонический контент 130–400 Гц без PCM-лупа и без гребёнки; SPU пуст в
  геймплее; файлы/паузы/клиппинг чисты → зззз пишет сам guest (FMOD/surMixer на PPU).
- Код: `SYS_FS_DIGEST_FILE_OVERLAY` (runtime/ppu/ppu_fs.cpp, base dd16e7da → patched 46a20b9f):
  SHA-256 всех чтений per-fd, дайджест на close; `AUDIO_FS_DIGEST` деф-on Android, '0' откл.
  recomp.yml: шаг «SHA-256 банков ISO» (все файлы USRDIR, артефакт iso-bank-sha256.txt).
  tools/fs_digest_compare.py: сверка устройства с ISO (OK/CORRUPT/PARTIAL/UNKNOWN), pytest +5.
- Верификация: verify 21 файлов; pytest 74/74; g++ -fsyntax-only ppu_fs.cpp чист; sha-алгоритм
  сверен с hashlib (abc/fox/пусто + 3 МБ блочный), harness обвязки: повторный close молчит,
  never-read fd молчит, fd=999 безопасен.


## 2026-12-13 — раунд 18 (device file-check + простая раскладка): B-022 — прямая сверка данных

- g19 (beta-cf344aa33a): дайджесты бут-фазы пришли; пробел — .000-архивы не закрываются никогда,
  close-дайджесты для них невозможны; артефакт CI недоступен из песочницы (egress).
- TouchControls.java: ряд «Проверка файлов игры» (SHA-256 всех файлов USRDIR на устройстве →
  filelist-sha256.txt, прогресс в строке), ZIP несёт его; fs_digest_compare.py --device-list;
  «Раскладка: простая» (hidden[] persistance, skip draw/hit/grab), простые формулировки
  («Сохранить копию», «Отправить отчёт разработчику», «Лог текстом»).
- Верификация: pytest 76/76; tree-sitter Java OK (оба файла); overlay verify 21/21.

- **2026-12-16 — Шаг 3 выполнен: 9 NID реализованы, gate 0 unresolved закрывается (D18).**
  Восемь HLE-обработчиков в библиотеках (cellPngDecExtCreate, cellSpursLFQueueDetachLv2EventQueue,
  _cellSpursLFQueuePushBody (W-протокол), cellStorageDataImport, cellOskDialogSetKeyLayoutOption,
  cellOskDialogSetDeviceMask, sceNpTrophyGetTrophyIcon, cellKbRead) + cellFsSdataOpenByFd
  (реальный MSELF member open в runtime/ppu/ppu_fs.cpp по контракту firmware fcntl 0x80000009;
  D13 пересмотрен → D18). Доставка — оверлейная группа PPU_IMPORTS_FILE_OVERLAYS
  (14 файлов, replacements-пары, цепочные base-хэши), вызов сразу после FS-группы;
  конвейер apply_verified_hle_overlays даёт 14/14 patched-хэшей (проверено).
  Аудит 9 NID в hle_runtime_inventory (nids=49). Тесты: pytest 105/105,
  test_ppu_fs_imports PASS, синтаксис 6/6, скан gen_hle_nids 8/8 (локально).

- **2026-12-16 — Stage 3 запущен: build-contrast-apk.yml (recomp gate → libmain.so → APK).**
  Полный цикл по плану Ice Age для контраста: PKG-гейт (Этап 1) → лифтинг PPU/SPU →
  строгий Stage 2 гейт (жёсткая остановка до NDK) → SDL3+glslang arm64 → libmain.so
  (runtime SDK soyjxck@7c346c0a, оверлеи форка применяет build_so.sh через
  `tools/hle_overlays.py --target android-runtime`) → jniLibs+SDL Java в
  android-contrast/ → подписанный release APK (apksigner + zipalign 16 KB) →
  beta Release `contrast-beta-<sha>`. libia3install.so не требуется: PkgInstaller
  контраста — чистый Java (D11/D14). SPR-вопрос закрыт (D19).
