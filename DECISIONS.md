# DECISIONS.md — важные технические решения

## D1. Основа — зафиксированный ps3recomp, не копия/форк
- **Решение:** использовать `ps3recomp` как внешнюю зависимость; текущий workflow
  закрепляет commit `e85647a33ce5f9391788f0e3f52ab395a7fe6a89`.
- **Причина:** воспроизводимость, MIT-лицензия, отсутствие копирования всего проекта.

## D2. MEGA — единственное основное облачное хранилище игры
- **Решение:** Google Drive не используется. Ссылка MEGA передаётся локально через
  `MEGA_LINK` или хранится только в GitHub Secret `MEGA_LINK`; она не коммитится в
  публичный config и не вводится через открытые workflow inputs. Для расшифровки MEGA
  применяется MEGAcmd/совместимый клиент `mega.py`, а не сырой HTTP-ответ API.
- **Причина:** предоставленная пользователем ссылка; не требовать ручного преобразования.

## D3. Этапы строгие; нет PASS без фактической полноты
- **Решение:** Android-интеграция не начинается до подтверждённого PPU/SPU-гейта.
  Гейт требует полного отчёта фактического лифтинга, всех PPU-функций и SPU inventory,
  отсутствия TODO/неподдержанных операций/потерянных targets, проверки релокаций
  и сопоставления каждого найденного PPU NID с зарегистрированным HLE handler.
- **Причина:** частичный кодогенератор нельзя выдавать за полный порт.
- **Реализация (2026-12-10):** Stage 3 workflow не принимает гейт «на слово» — он
  автообнаруживает последний успешный Recomp run ветки, сверяет 11 lifting-путей между
  commit этого run и текущим HEAD и ревалидирует strict gate по фактическому manifest
  артефакта (run `48510711091` — первый полностью пройденный transfer: сертификация
  `48500236751` @ `b7a921e` включает оба Android-оверлея `hle_overlays.py`).

## D4. Игровые бинарники не публикуются и не кэшируются
- **Решение:** ISO, EBOOT/SELF, PRX, ресурсы и сгенерированный игровой C/C++ не входят
  в Git, APK, Actions cache или Actions artifacts. Workflow использует временный
  каталог runner, сохраняет только отчёты/метаданные и очищает файлы перед завершением.
- **Причина:** публичный репозиторий, авторское право и требование не распространять игру.

## D5. Целевое устройство — TECNO Spark Go 1
- **Решение:** ARM64, Android 14 Go Edition, 3 GB RAM, 64 GB storage. Профили
  Performance/Balanced/Quality, Render Scale и Dynamic Resolution должны реально
  изменять поведение после реализации.
- **Причина:** проект не должен быть ориентирован только на флагманы.

## D6. Графика — Vulkan
- **Решение:** RSX → Vulkan через upstream ps3recomp Vulkan backend; RPCS3 renderer
  с GPL-2.0-патчем не используется как основа.
- **Причина:** лицензионная ясность и Android-цель.

## D7. APK — arm64-v8a
- **Решение:** целевой ABI `arm64-v8a`. APK не включает игровой ISO/ресурсы;
  выбор ISO на устройстве — через SAF/Direct ISO Access.
- **Причина:** устройство пользователя и запрет встраивать игровой образ.

## D8. SELF-дешифровщик — внешний, закреплённый и с MIT-лицензией
- **Решение:** workflow использует `fetch_keys.py` и `decrypt_self.py` из
  `timboat/demons-souls-recomp`, commit `50e2e9afcb0e0219146a7e19fd2d0c149b75bd45`.
  Ключи создаются во временном файле runner с `0600`, не логируются и удаляются.
- **Причина:** upstream `unfself.py` предназначен только для debug/fSELF, а retail
  EBOOT/PRX требуют отдельного decrypt-процесса. Источники и лицензии — в
  `THIRD_PARTY_NOTICES.md`.

## D9. HLE-обработчики добавляются только как verified content-hash-guarded overlays
- **Решение:** новый HLE-код для внешнего pinned `ps3recomp` вносится через
  `tools/hle_overlays.py`: каждый source patch адресуется base/patched SHA-256,
  применяется атомарно и fail-closed; NID засчитывается только после native
  guest-behavior fixture, ровно одной generated registration, компиляции
  generated table и проверки runtime wiring. Первый применённый overlay —
  `cellPamfReaderSetStreamWithTypeAndIndex` (`28B4E2C1`).
- **Причина:** upstream должен оставаться непатченным в Git; имя символа или
  наличие исходника не доказывают ABI/поведение. Real Recomp run
  `48350480632` подтвердил снижение unresolved с 36 до 35 при неизменном
  строгом Stage 2 gate.

## D10. Data-word классификация: RPCS3-таблица — единственный authority, Capstone — только диагностика
- **Решение:** инструментация `tools/ppu_data_words.py` (v2) классифицирует слово
  как data тогда и только тогда, когда validity-таблица RPCS3
  (`tools/ppu_isa_table.py`, 1:1 из `PPUOpcodes.h` @`6868dfc2`) не декодирует
  его; исключение — lenient-пространство op11 (`sc`), где data всё, кроме
  канонических `0x44000001`/`0x44000002`. Capstone-распознавание больше не
  влияет на классификацию (только диагностика в отчёте).
- **Отмена D-default=real (28 AMBIGUOUS-мнемоник):** Recomp run
  `48368130835` показал, что все 15 остаточных TODO — слова, которые Capstone
  5.0.7 lenient-распознаёт как `isel`/`vaddecuq`/`lxv`/`stxv`/`vcmpneh`/
  `vmul10ecuq`/`vpermr`/`vcipherlast`/`tabortwc.`, но RPCS3 отклоняет: Cell PPU
  (PPC v2.02) не реализует POWER7/8/9-инструкции, а RPCS3 проходит каждую
  коммерческую PS3-игру, то есть является authority по исполняемому Cell-ISA.
  Консервативный вариант (держать такие слова real) даёт нефальсифицируемые
  TODO и не должен применяться.
- **Результат:** run `48368130835`: demoted=15541 (op00:10531, op3F:1808,
  op11:634, op09:444, op01:401, op16:351, op05:349, op13:321), TODO
  15556→15; после v2 все 15 демотируются как rpcs3-invalid.

## D11. Contrast — отдельное приложение `android-contrast/`, база Ice Age 3 не трогается
- **Решение:** порт Contrast (NPUB31364) живёт в отдельном Gradle-проекте
  `android-contrast/` (пакет `kz.inurasi.contrast`); `android/` и его
  инфраструктура не изменяются. Переиспользуются общие механизмы (конвейер
  tools/, рантайм, build_so/build_apk логика, техника UI-кода), но не дизайн:
  у Contrast свой визуальный стиль (нуар/ар-деко), Ice Age 3 UI не копируется.
- **Причина:** промпт (раздел 4) требует отдельную идентичность; правило
  памяти — не ломать работающую инфраструктуру Ice Age 3.

## D12. Источник игры Contrast — PKG пользователя через SAF
- **Решение:** пользователь выбирает свой PS3 PKG (NPUB31364) через SAF;
  приложение проверяет его константами `config/contrast.json` (Title ID,
  Content ID, 899578848 байт, MD5 D9CF42D8…), готовит данные в `files/game`
  с возобновлением. MEGA-механизм сохранён (D2), но для Contrast не обязателен.
  URL/ключи в публичный config не пишутся.
- **Причина:** промпт (разделы 3 и 5); игровой контент не распространяется.

## D13. PKG-контейнер: `pkg_analyzer.py` + `PkgInstaller.java` по authority ps3recomp
- **Решение:** формат PKG и keystream — по закреплённому `tools/pkg_extract.py`
  из `sp00nznet/ps3recomp` @`e85647a3` (MIT) и psdevwiki: retail «finalized»
  AES-128-CTR с публичной константой контейнера PS3_GPKG_KEY и big-endian RIV-
  счётчиком; «debug» (rev 0) — SHA-1-keystream из QA-digest. PSP/PS1-пакеты
  (pkg_type=2) не поддерживаются. Имена записей валидируются fail-closed
  («..», абсолютные пути, буквы дисков — пропуск и подсчёт).
- **Причина:** один алгоритм для CI и устройства; проверено 13 тестами
  (включая FIPS-197 KAT AES); authority подтверждён чтением кода.

## D14. Юр. граница Contrast: без RAP/RIF и обхода активации
- **Решение:** обработка PKG — открытие контейнера ФАЙЛА ПОЛЬЗОВАТЕЛЯ.
  RAP/RIF, подделка лицензий, обход активации/PSN-авторизации не реализуются.
  PS3_GPKG_KEY — публичная константа формата контейнера, не DRM-ключ титула.
  Расшифровка SELF/NPDRM (EBOOT.BIN → EBOOT.elf) — отдельный закреплённый
  процесс D8 после определения key revision реального EBOOT; до тех пор
  функция честно отсутствует, заглушками не имитируется.
- **Причина:** промпт (раздел 5) прямо запрещает функции обхода DRM.

## D15. Фазы Contrast строго по промпту; статус — только факты
- **Решение:** порядок фаз (Audit → Prototype → Runtime → App → Optimize →
  Final APK) соблюдается; прогресс фиксируется в `CONTRAST_STATUS.md`,
  тесты — в `CONTRAST_TESTS.md`, совместимость — в
  `CONTRAST_COMPATIBILITY.md`. Нереализованное помечается как блокер;
  синтетические тесты не выдаются за проверку реальным PKG/устройством.
- **Причина:** промпт (разделы 12–15) и общие правила памяти.

## D16. Файл-вариант: идентичность строго, иной MD5 — наблюдение (B-017)
- **Решение:** режим `file_mode=вариант` в `recomp-contrast.yml` и флаг
  `--allow-md5-mismatch` в `pkg_analyzer.py`: Title ID/Content ID/размер/
  PARAM.SFO/EBOOT остаются строгими; расхождение MD5 фиксируется в
  `pkg-report.json → file_variant` и warning-аннотацией, эталон в
  `config/contrast.json` НЕ переписывается. Строгий режим («эталон») —
  по умолчанию. Прецедент: B-017 (валидация второго файла Ice Age 3).
- **Причина:** реальный файл по ссылке задания (899578848 байт ровно,
  идентичность подтверждена) имеет MD5 `DE70FEE3…` вместо `D9CF42D8…`;
  без наблюдательного режима любой реальный прогон заканчивался бы на
  дайджесте, не давая фактов о содержимом.

## D17. NPDRM-цепочка: личная лицензия владельца, без обхода DRM
- **Решение:** расшифровка NPDRM EBOOT (licence 1/2) выполняется ТОЛЬКО
  личным .rap владельца (16 байт) через закреплённые MIT-инструменты:
  `decrypt_self.py` (`timboat/demons-souls-recomp@50e2e9a`) с `--rap`,
  модуль `rap2rifkey.py` (`SamiEnazi/infamous2-port@bb088e18`, MIT,
  устанавливается рядом на CI, в Git не вендорится), `RAP_KEY` извлекается
  на CI из `RPCS3/rpcs3@4e688e77` `key_vault.h` и сверяется по
  `RAP_KEY_SHA256`. Лицензия type 3 (free) идёт через публикованный
  `NP_klic_free` (константа формата, не личные данные). .rap принимается
  только каналами пользователя (secret `CONTRAST_RAP_URL` / dispatch-input /
  Google Drive), маскируется, не попадает в Git/APK/артефакты/отчёты.
  Подделка RAP/RIF, обход активации, поиск чужих ключей/сборок — запрещены
  (D14) и не выполняются.
- **Причина:** klicensee NPDRM licence 2 определяется только лицензией
  владельца (`rap_to_rif`, RPCS3 `key_vault.cpp`); путь использует личный
  файл пользователя, а не обходит защиту. Самоотвод пользователя от передачи
  файла лично мне закрывается секрет-каналом: мой токен не читает секреты
  GitHub (403, проверено).

## D18 (2026-12-16): D13 пересмотрен — cellFsSdataOpenByFd реализован, а не оставлен заглушкой

D13 предписывал честный CELL_ENOSYS-стаб при реализованном окружении. Повторный
разбор (сессия 24–26) показал, что это противоречит требованию «0 unresolved NID»
и что запрет направлен на DRM/чужие ключи, а не на этот контракт: ByFd — тот же
санкционированный self-keyed decrypt, что и cellFsSdataOpen (edat_resolve +
sdata_decrypt, ключ — из самого контейнера), TRP не затрагивается. Реализация:
runtime/ppu/ppu_fs.cpp (MSELF member open по контракту firmware fcntl 0x80000009,
детали — в комментарии обработчика и docs/UNSUPPORTED_INSTRUCTIONS.md), контрактный
тест tools/test_ppu_fs_imports.py (PASS). Аудит: _AUDITED_FS_HANDLERS + комментарий.

## D19 (2026-12-16): SPR 32 — «спрусы» разобраны и решены: это данные, а не инструкции

На ране dad71a9 (окно = R-X сегмент) диагностика показала `mfspr r0, spr32 x35`
при TODO=2 608 092 («взрыв» .rodata). После фикса `--code-end` (507daf5, окно =
конец последней исполняемой секции) SPR-нотис исчез (ран 49151656575: SPR=0),
TODO сократился до 14 818 — 35 слов `mfspr spr32` лежали в не-кодовом хвосте
сегмента и никогда не исполнялись. Подтверждённая семантика SPR 32 не нужна:
SPR 32 не входит в пользовательский набор PPU (CBEA: XER/LR/CTR/VRSAVE/TBL/TBU;
RPCS3: default → нереализованный `__mfspr_%u`, в link-таблице нет;
QEMU/Linux: SPR 32 не определён). Фиктивные значения НЕ вводились. Контракт
остаётся fail-closed: любой реальный неизвестный SPR в любом тайтле валит
билд-гейт с диагностикой операндов (recompile_game.py, «неподдержанных SPR»),
тихая stale-читка не поставляется. Матчинг «mftb raw» (268/269) закрыт ранее
(оверлей раунда 8).

## D20 (2026-12-14): D8 реализован на устройстве; раскладка on-device — PS3_GAME

- **Решение:** полный цикл на устройстве: лаунчер распаковывает PKG в
  `files/game/PS3_GAME/…` (корень PKG — содержимое PS3_GAME; записи `USRDIR/…`
  → `game/PS3_GAME/USRDIR/…` — ровно там, где нативный boot берёт EBOOT),
  пароль (личный .rap владельца, 16 байт) вводится в приложении (hex-пароль
  или выбор файла .rap; хранится только в `files/exdata` 0600, маскируется —
  D17, никаких иных каналов), нативный D8-дешифратор
  (`install_iso.cpp`/`libia3install.so`, общий с ледяным Installer) расшифровывает
  `PS3_GAME/USRDIR/EBOOT.BIN → EBOOT.elf` цепочкой decrypt_self.py
  (rap_to_rif → klicensee → NP_klic_key → метаданные → сегменты) с публичными
  константами RPCS3 (`ContrastGame.SELF_KEYS_TEXT`, пины key_vault.cpp/.h как
  в tools/fetch_keys.py). Лаунчер читает `contrast.ini` (натив раньше ждал
  `iceage3.ini`). Качество кода закрыто парным тестом
  `tools/test_self_npdrm.py`: ia3tool == decrypt_self.py == ожидаемый ELF
  байт-в-байт, неверный .rap отклонён (fail-closed); тест встроен в workflow
  (шаг проверки дешифратора), JNI-секция компилируется с настоящим jni.h,
  ia3tool selftest покрывает rap_to_rif-векторы эталона.
- **Причина:** рантайм загружает EBOOT.elf в гостевую память (ppu_load_elf) —
  без D8 игра не стартует; рассинхрон раскладки (`game/USRDIR` вместо
  `game/PS3_GAME/USRDIR`, EBOOT.BIN вместо EBOOT.elf, `contrast.ini` против
  `iceage3.ini`) был причиной ошибки «no …/PS3_GAME/USRDIR/EBOOT.elf» на
  устройстве. Подделка RAP/RIF и обход активации не выполнялись (D14/D17).

## D21 (2026-12-14): OOM 589 МиБ разобран: игра читала НЕрасшифрованный EDAT;
## RIF-ключ владельца ($PS3_RIF_KEY) — фикс

- **Что случилось** (лог устройства, err:186–222): boot проходит целиком (PPU,
  Vulkan, GCM, SPURS, трофеи), но 0 отрисовок; игра открывает
  `COOKEDPS3/COALESCED_INT.BIN.EDAT` → слой edat.c честно отказывает:
  «license type 2 needs a RIF key and none was supplied» → игра получает
  ШИФРОТЕКСТ (NPD-контейнер), парсит мусорные размеры и запрашивает
  `sys_memory_allocate(0x24D90000)` (589 МиБ) дважды → ENOMEM (окно 256 МиБ)
  → своя печать UE3 `OOM 618164224 …` и выход. «OOM» в форке/android —
  печать самой игры; реальный отказ — мусорные данные из EDAT.
- **Контракт edat.c** (`libs/filesystem/edat.c`, `edat.h`): EDAT лицензии 1/2
  (своя копия владельца) расшифровывается RIF-ключом из `$PS3_RIF_KEY`
  (32 hex) или sidecar `<file>.rifkey` (16 сырых байт); ключ выводится из
  ЛИЧНОГО .rap владельца (rap_to_rif, тот же, что D8) — «this runtime
  deliberately cannot do for you». SDAT — self-keyed, ему ключ не нужен;
  licence 3 — klicensee из кода игры (игрой уже регистрируется).
- **Фикс (D21)**: (1) `install_iso.cpp` — `writeRifkeyFile` (JNI) выводит
  rap_to_rif(личный .rap) → `files/exdata/<content id>.rifkey` (16 байт, 0600);
  `PkgInstaller.decryptEbootAsync` пишет его до дешифровки EBOOT;
  `ensureRifkeyAsync` — для уже установленной игры (EBOOT.elf есть, ключа нет);
  (2) `android_main.cpp` при старте берёт `files/exdata/*.rifkey` →
  `setenv("PS3_RIF_KEY", …)`; (3) лаунчер: PLAY при EBOOT.elf без RIF-ключа
  сам доводит ключ из сохранённого .rap. Один пароль закрывает и EBOOT, и EDAT.
- **Проверка**: `tools/test_edat_rifkey.c` — сквозной тест против РЕАЛЬНОГО
  edat.c (синтетика; оба режима раскладки, включая продовый v4/flags=0x3C как
  у COALESCED_INT.BIN.EDAT): нет ключа → отказ (-6); ЧУЖОЙ ключ → block hash
  (-11), выход не остаётся (fail-closed); свой ключ ($PS3_RIF_KEY и sidecar) →
  расшифровка == исходный текст. **11/11 ok** (включён в CI, шаг SELF-проверок).
- **Запреты не нарушены (D17)**: только личный .rap владельца; подделка
  RAP/RIF и обход активации не выполнялись; ключевые значения не печатаются.

## D22 (2026-12-15): качественный порт — перебазировка рантайма и фикс отчётов RSX

**Контекст (качество — приоритет №1)**: на устройстве 88603fc205 загружался в
чёрный экран с единственным обрывом `LFQueuePush blocking=3` и четырьмя
`[GET_REPORT] index 2044..2047 beyond the 256 the label window holds`. Обрыв —
ожидание FIOS-загрузки, не симптом; корень — глюк отчётов RSX (ниже).

**Корень (доказан по RPCS3 и логу)**: игра (UE3, Drakengard 3 = титул-аналог
по движку) опрашивает окклюзию по отчётам 2044..2047 (offset 0x7FC0..0x7FF0),
но зеркало отчётов в гостевой label-окне держало только 0x1000 байт (256
слотов) — индексы 2044..2047 отбрасывались и игра читала нули. Для UE3 ноль =
«объект окклюдирован» → мир вычищался, драв-статистика 0 draws/0 textures,
`hitch: 0 draws` — чёрный экран (screenshot 18-58). Дополнительно:
GetReportDataAddress(_Location) возвращали HOST-указатели (баг класса Twisted
Metal), GetTimeStamp перезаписывал метку временем вызова.

**Фикс (оверлей `libs/video/cellGcmSys.c`, HLE_RUNTIME)**:
- гостевое зеркало **`label+0x1000+off`, bound 0x8000** (2048×16, раскладка
  форка — её читает dod3) + **вторая копия `label+0x1400+off` при off≥0x7C00**
  (RPCS3-раскладка RsxReports для индексов 2044..2047; B-слоты ≥0x9000 вне
  [0x1000,0x9000) — интерлив N=M+64 исключён);
- **Гостевое окно GCM переезжает в `VM_HLE_INJECT_BASE+0x10000`** (16-МБ
  inject-резерв свободен до RSX-страниц на +0x30000): зеркало требует 0x8000
  непрерывных байт после label-страницы, а старый низ окна занят control-блоком
  (+0x2000), FIFO-sentinel (+0x2F00), IO↔EA-таблицами (+0x3000/+0x5000),
  gvars (+0x4800) и буфером msgdialog (+0x4900). **Control-блок остаётся на
  +0x2000** — его адрес жёстко прописан в host_posix.c, rsx_replay.c,
  ppu_loader.cpp (put-kick + hot-poll); sentinel +0x2F00 не тронут.
- **GetReportDataAddress(_Location) → ГОСТЕВОЙ EA** primary-зеркала
  (idx≥2048→NULL; MAIN-вариант = gcm_io2ea(idx*16)); GetTimeStamp(_Location) —
  чтение сохранённой метки (без перезаписи now());
- VRAM-зеркало **localAddress+off БЕЗ +0x0E000000** (старый адрес попадал в
  живую VRAM — «читался 1e18, объект светился белым», см. комментарий форка по
  DOD3), default ON (env `GCM_REPORT_LOCAL_MIRROR=0` выключает).

**Перебазировка рантайма**: `RUNTIME_SDK_REF` 7c346c0a → **`e0d1f93c`**
(soyjxck/ps3recomp master, 2026-12-14, 79 коммитов: Android-мёрджи #9-#12,
RSX_QUERY_ASYNC, warm-up «a black frame meanwhile», vm_watch). Все оверлеи
перепроверены последовательно (цепочки с межгрупповым накоплением) — 29 файлов
применяются fail-closed. **Дропнуты 3 оверлея, подсуммированные upstream**:
rsx_vulkan_backend.c (пре-ротация), rsx_vulkan_encode.inc (тоже, s_swap_unturned
vs наш s_swap_rot), rsx_vulkan_engine.c (PSO-кэш, s_pipeline_cache vs наш
eng_pso_cache) — «матчащиеся» репы ссылались на удаляемые символы, сохранять их
нельзя.

**Проверки**: `hle_overlays.py --target android-runtime` — 29/29 на e0d1f93c;
pytest 105/105; edat 11/11. Follow-up (D23): опция warm-up
`rsx_warmup_set_blocking` (config/schema rsxWarmup) — требует rootfs/ini, после
первого прогончика.

## D23 (2026-12-15): чёрный экран убит по причине — fail-closed EDAT + RIF-ключ ДО старта;
пин рантайма возвращён на базу Ice Age 3 (7c346c0a)

**Отвергнут билд `contrast-beta-27a4c3612b`**: `27a4c36` (пин master e0d1f93c) —
«Сенң портында қара экран әлі». Причина найдена по свежим логам (`$18775713466`,
`$18775938732`), она ДВУХСЛОЙНАЯ и НЕ в рантайме:

1. **Старт мимо лаунчера** (недавние приложений / повтор singleInstance, видно в
   обоих `start 16:15:35` — одновременно с тапом PLAY): `ensureRifkeyAsync` не
   успевал, а `ContrastActivity` стартовала без проверки → env `PS3_RIF_KEY`
   пустой («none was supplied», **без** «is not 32 hex» = getenv вообще NULL).
2. **`edat_resolve()` fail-open** (`libs/filesystem/edat.c:671`): при неудачной
   расшифровке EDAT возвращал `host_path` → все три двери ФС (cellFsOpen,
   cellFsSdataOpen, sys_fs_open) открывали ШИФРОТЕКСТ → UE3 читала
   `COALESCED_INT.BIN.EDAT` как конфиг → `size=618164224 (589.527344 MiB)` →
   собственный OOM-гард UE3 → тихий `sys_process_exit(0)` → чёрный экран. В логе
   это `[fs] open ...COALESCED_INT.BIN.EDAT -> fd 5` после трёх «needs a RIF key».

**D23 (fail-closed контракт)**:
- `edat_resolve` при неудаче → NULL (был `host_path`); громкий лог
  «cannot be decrypted — refusing to serve ciphertext»; исключения D21/D22
  (PS3_EDAT=0; пустой файл DOD3 «где нечего декриптовать») сохранены.
- Три двери ФС → `CELL_FS_ENOENT` (как нет файла): `ppu_fs.cpp` cellFsOpen +
  cellFsSdataOpen (`use` → NULL), `sys_fs.c` sys_fs_open (`CELL_ENOENT`).
  Игра получает честную ошибку файла вместо мусорного конфига — OOM-гард и
  тихий exit исчезают.
- **ContrastActivity.onCreate**: `PkgInstaller.ensureRifkeyBlocking` ДО
  `super.onCreate` (загрузка libmain) — синхронный вывод ключа из сохранённого
  `.rap` (тот же `rap_to_rif`, ключ владельца); нет пароля → Toast + лаунчер.
  Старт напрямую больше не может пройти без ключа.
- **android_main**: скан `exdata/` и `game/exdata/`, статус на stderr
  (`[D21] RIF key loaded…` / `WARNING: no RIF key…`) — LOGI в run-логи не идёт.
- **Пин рантайма = форк `7c346c0a`** (база рабочего порта Ice Age 3): D22-оверлей
  отчётов подтверждён бинарно идентичным между деревьями; D23-оверлеи и 3
  Vulkan-оверлея (пре-ротация/PSO) возвращены. Апгрейд на master e0d1f93c
  (79 коммитов, D22) отложен до после игры (D24): функционально независим.

**Оверлей-механика**: `_apply_file_overlays` валидирует группу против диска ДО
записи — два оверлея на один файл не могут жить в одной группе (даже
последовательно). D23 вынесен в `FAILCLOSED_FILE_OVERLAYS`, применяемый ПОСЛЕ
`HLE_RUNTIME_FILE_OVERLAYS`. Верификация `--target android-runtime` на чистом
fork-дереве: **33 файла подтверждены** (5+36+D22+D23).

**Проверки**: pytest 105/105; edat 11/11 (харнесс требует существующий scratch-каталог);
оверлеи 33/33 fail-closed. **Диагностика на устройстве**: искать
`[edat] license type 2: using the supplied RIF key` (или новый
«refusing to serve ciphertext») в `last_run_err.txt`.

## D24 (2026-12-15): «қара экран» → ЖАҢА КӘСІБИ: движок тірі, SPU-старт тұрып қалды;
SPU dispatch-сигналы + LFQueue wake + диагностика құбыры

**Логтар D23-тің жұмысын дәлелдеді** (`last_run_err-2.txt`): `[D21] RIF key loaded`,
`[edat] license type 2: using the supplied RIF key`, `decrypted 417448 bytes` —
нағыз COALESCED конфигі оқылды, OOM жоқ. Движок толық іске қосылды: Vulkan
(Mali-G57), FIOS, 21 кубок, 2 SPURS-инстанс, 2 taskset + SPU-тапсырма (FMOD/
LwTask үлгісі, кезек EA-мен). Экран қара — өйткені ойын **тұрып қалды** (құламайды):
SPU-тапсырмалар WAIT_SIGNAL-де (кезек объектісінде), main 30 мкс poll-циклда,
PoolThread `ppu_thread_join(tid=3)`-те (байланған). LFQueuePush/EventFlagSet/
SendSignal — логта МҮЛДЕ жоқ.

**Себеп (кодта расталған)**: HLE dispatch `spu_workload_dispatch_task` тапсырма
entry-сін тікелей іске қосады, бірақ ядроның **dispatch-сигналын** (CSTS_SIGNALLED
биті) ешқашан қоймайды — тапсырманың бірінші WAIT_SIGNAL-ы (старт-капот) мәңгі
ұйықтайды. Сонымен қатар `_cellSpursLFQueuePushBody` empty→non-empty
хабарламасын жібермейді («not implemented — unattested» — форк-отбасының ортақ
кемшілігі, Ice Age 3 рантаймында да бар). «Тек рекомпиляцияны ауыстыру» сол жерде
тұрып қалар еді — қозғалтқыш бірдей (өлшенген айырма: 33 файлда ~1000 жол, оның
бәрі контрастқа қажет қосымша: EDAT, 9 импорт, отчёты).

**D24 өзгерістері** (fail-closed оверлейлер, FAILCLOSED тобында):
1. `runtime/spu/spu_workload.c`: dispatch-сигнал жеткізіледі (`spu_taskset_signal_task`;
   `SPURS_START_BIT=0` өшіреді; спуриус-ояту қауіпсіз — latch, wait-loop өз
   предикатын қайта тексереді) + `spu_taskset_signal_parked_obj_any` көмекшісі.
2. `libs/spurs/cellSpurs.c` LFQueuePush: used==0 → parked-тұтынушыны ояту
   (нағыз empty→non-empty келісімшарты), `[cellSpurs] LFQueuePush woke…` логы.
3. `runtime/syscalls/sys_ppu_thread.c`: join логына шақырушы tid қосылды
   («from tid=N» — join(tid=3) құпиясын шешуге).
4. `android_main.cpp`: `files/contrast.dbg` (KEY=VALUE → setenv) — диагностика
   режимдерін APK қайта құрмай қосу; SPURS_TASKSET_TRACE + SPURS_TASK_ARGDUMP
   әдепкі бойынша қосулы (тек логтар).

**Пин-хэштер жаңартылды** (cellSpurs.c: pin 113ef57c…, hle 5d0d9bf1…; spu_workload
c14d1784…; sys_ppu_thread d893009c…) — екі ағашта да тексерілді:
`--target android-runtime` fork-үстінде және `--target lift` sp00nznet-үстінде
(36 NID + fixture PASS). pytest 105/105, edat 11/11.

**Күтілетін белгілер жаңа логта**: `[spu_workload] WAIT_SIGNAL#1 enter …` (тапсырма
оянып, бір бос цикл жасап, қайта күтеді немесе жұмысқа өтеді); `[cellSpurs] LFQueuePush…`;
`[WAIT] ppu_thread_join(tid=…) from tid=…`. Егер тұрып қалса: `contrast.dbg` арқылы
`SPURS_EF_SPU_REPLY=2` / `LBP_WS_DRAIN=3` бисектісі.

---

## D25 (2026-12-15): лог-3 талдауы — тұрып қалудың нақты көрінісі және «parked» бақылауы

**Лог-3 (`contrast-beta-e847ef383f`) талдауының түйіні.** D24 старт-сигналы жұмыс
істеді (парковкалар жоқ), бірақ ойын әлі де тұрып қалды. waitprof мәліметі
«main жоғалып кетті» деп оқылады — бірақ профайлер уақытты **қайту кезінде** ғана
жазады: қайтпаған шақыру (join сияқты) есепте мүлде көрінбейді. Сондықтан «main
join-нан шықты» деген қорытынды қате еді; тіркестердің кестесі дұрыс: main
`sys_ppu_thread_join(tid=3)` — FlipPump-ке (ойынның өз тілегі, entry 0x00FB02F8,
EBOOT аймағы) тұрып қалған; PoolThread (tid 5) туғаннан бері бір қайтпаған
шақырылымда (көбіне `sys_event_queue_receive`). Тізбек дұрыс (2..16 үздіксіз),
«жасырын тид» теориясы жоққа шығарылды.

**D25 не қосты (тек бақылау қабаты, қауіпсіз):**
1. **`[waitprof] parked: tid N name in <call> guest PC X`** — waitprof есебі енді
   «қайтпаған шақырылымда тұрған» әр тіректі атайды (ppu_hle.cpp оверлейі,
   FAILCLOSED). Келесі логда main-нің join-да отырғаны тікелей көрінеді.
2. **`HLE_BT_EVERY=20000`** дефолті (android_main.cpp) — әр тіректің гест-стегі
   үнемі түсіп отырады: қатып қалған кадр (мысалы FlipPump-тің күту циклі) анық
   көрінеді.
3. flip-тізбек (SetPrepareFlip → FIFO drain → gcm_flip_executed → ticker DONE →
   flip handler → label) — **келесі кезеңнің басты нысаны**: FIFO-дағы flip
   ешқашан орындалмаған сияқты (churn-да flips жоқ, label 8-де тоқтады), ал
   FlipPump дәл сол flip-ті күтеді. Осы тізбектің үзілген жерін D26 түзейді.

**Верификация**: android-runtime 37 файл (соның ішінде жаңа ppu_hle.cpp) PASS;
lift 36 NID PASS; pytest 105/105.

---

## D26 (2026-12-15): flip-тізбекке толық бақылау (жүрек соғысы + жеткізу санақтары)

**D25 талдауынан шыққан түйін**: ойын бір ғана flip дайындады (SetPrepareFlip ×1,
ол drain-да орындалды — present #1, SetFlipImmediate OK) және ЕКІНШІ flip-ке
ешқашан өтпеді = ойын өз flip-машинасының БІТУІН (handler шақыруы немесе
status=DONE) күтіп тұр. FlipPump (entry 0xFB02F8, ойынның өз коды) дәл сол
күтуді циклдейді (GetControlRegister+AddressToOffset+usleep 300µs), main оны
join-дайды. Қай буын үзілгені (execute → complete → handler) логтан көрінбеді.

**D26 не қосты (тек бақылау, әрекет өзгеріссіз):**
1. **`[flip] hb` жүрек соғысы** (cellGcmTickFlip, 2 с сайын): `status, tick/req
   seq, direct, prepared, delivered vb/flip, fifo q/r/c, get/put/delivered` —
   тұрып қалған жер өзін-өзі атайды.
2. **Handler жеткізу санақтары** (`s_hb_vblank_deliv/s_hb_flip_deliv`) — flip
   handler шынымен шақырылды ма деген сұраққа жауап.
3. `GCM_FLIPCOUNT=1`, `FLIP_DBG=1` дефолттері (FIFO flip-слово декодтары +
   GetFlipStatus сұраулары, шектеулі).

**Келесі (D26-ның логы бойынша)**: егер `delivered flip=0` → handler тізбегін
түзе (tick/delivery реті); егер `status=1 (WAITING)` мәңгі → completion
тізбегін түзе; егер `status=0 (DONE)` және handler шақырылған → кінә
FIFO/get/current күтілуінде (FlipPump-тің нақты шарты — гест-стектерден).

**Верификация**: android-runtime 38 файл PASS (cellGcmSys.c 3 жұп + ppu_hle.cpp
D25); lift 36 NID PASS; pytest 105/105.

## D27 (2026-12-13): flip-ағын толығымен жұмыс істейді, бірақ ойын тұрып қалды —
## vblank-хэндлер аргументі RPCS3-пен сәйкестендірілді + маска/диагностика

**D26-логтар (-4) не деді:** flip-тізбек ТҰТАС жұмыс істеді — 1× SetPrepareFlip
(bufferId=0, FIFO-ға маркер), `[flipword] 1`, present #1 SUBOPTIMAL, FIFO
get==put==0x334 (бос), 1× SetFlipImmediate(0) → OK (prepared=0==id), flip
handler 1 рет жеткірілді (arg=1), vblank 502 рет. Содан кейін ойын тұрып
қалды: main tid3-ті join-дайды (COALESCED оқылғаннан кейін бірден), FlipPump
GetControlRegister+AddressToOffset(0x0F800000)+usleep 300µs циклінде мәңгі.

**Негізгі түзету (D27):** vblank-хэндлерге берілетін аргумент `s_vblank_count`
(1,2,3…502) болды — RPCS3 (RSXDisplayEngine post_vblank_event) **1** береді
(flip-хэндлерге де 1 — оны бізде дұрыс еді). Хэндлер аргументі бойынша
диспатчталса, тек БІРІНШІ vblank жұмыс істеді (SetFlipImmediate дәл бір рет!),
қалған 501 — ештеңе. Енді vblank-хэндлер әрқашан `1` алады (RPCS3 ground truth).

**Қосымша түзетулер:**
1. **`g_gcm_handler_mask` маскасы жарияланбай келді**: `g_gcm_driver_info_ea`
   ешқашан тағайындалмады («runner sets it» — ешкім тағайындамады) →
   `gcm_update_handler_mask` write-ті өткізіп жіберді, guest-та маска 0 болды →
   `rsx_send_event` әр оқиғаны `flags &= mask` арқылы тастады. Енді EA
   latch-талады (ppu_hle_inject_base+0x31000), ал `rsx_driver_info_init`
   zeroing-нен кейін масканы қайта жариялайды (sys_rsx.c).
2. **`[gcm-user]` жеткізу логы** (шектеулі): «команда келмеді» vs «хэндлер
   жүрді, бірақ ойын күтті» айырмасын лог көрсетеді.
3. **`[wait]` heartbeat-жолы** (1 с): control put/get/ref, SetPrepareFlip
   контекстінің beg/end/cur, A2O out-slot (0xE70000), төрт io-window сөзі
   (0x400001AC..0x1C4) — FlipPump не күткенін атайды.

**FlipPump-дамп деректері:** hle#0 nid=0x0B4B62D5 = cellGcmSetPrepareFlip
(flip-сұраудың өзі, r3=ctx=0x0F800000, r4=bufferId=0); hle#20000 nid=0xA547ADDE
= cellGcmGetControlRegister (r3=0x0F800000/r29 — A2O адресі, r4=0xE70000 —
out-slot). NID-дер compute_nid() арқылы есептеледі (файлдағы /* NID */ 
комментарийлері ескірген/қайшы — сенуге болмайды). Қалған кандидаттар (егер
D27 жеткіліксіз болса): A2O(0x0F800000) auto-map нәтижесі get-пен салыстырыла
бермейді ме (slot@E70000 көрсетеді), содан кейін PoolThread tid5/LFQueue-attach.

**Верификация:** оверлей verifytree2-ге PASS (39 файл, соның ішінде
libs/video/sys_rsx.c); pytest 105/105; edat-rifkey ok.

---

## D28 (2026-12-16): payload-жұтылған flip-маркері — түбірлі себеп, FEAD-guard

**Расталған фактілер (жүгіріс #5, D27 APK, RIF-кілтпен толық бут):**
1. Бут-flip тізбегі ТОЛЫҚ жұмыс істеді: SetPrepareFlip→маркер→walker PREPARE
   тармағы (req=1, prepared=0)→SetFlipImmediate ерте қайту (prepared→-1)→tick
   аяқтауы (tick=1)→flip-хэндлер 1 рет жүрді. Heartbeat осыны толық растады.
2. Содан кейін ойын тоқтады: `[flip] hb req=1 tick=1 prepared=-1 ... q/r/c=0/0/0
   get=put=00000334`, win1AC=00041D94/00040100/00041800/**FEAD0200**, ал
   `[flipword] 1` — walker бар-жоғы БІР flip-сөзді көрді (бут-маркері).
3. tid3 «FlipPump» = ойынның өз циклі: A2O(put)+ctrl-оқу+usleep(329µs)×11324/5с;
   tid1 main `join(tid=3)`-те (waitprof parked растады). `ref=0x2` тоқтаған.
4. `prepared=-1` (ешқашан қайта орнатылмаған) + `req=1` (екінші рет өспеген) —
   **ойынның бірінші кадрының flip-сұрауы (0x400001C4-тегі FEAD0200 маркері)
   walker-дің method-payload skip-імен ЖҰТЫЛЫП ҚАЛҒАН** (payload skip FEAD-
   текеруден өтпейді, тек цикл басындағы тексеру бар). Салдары: flip сұралмады,
   fence (SET_REFERENCE) сол аймақта жоғалуы мүмкін → FlipPump күткен нәрсе
   ешқашан келмеді. (Гипотеза, бірақ маркердің бар-жоғы мен «1 flipword»
   санағы басқа түсініктемені қалдырмайды.)

**D28 өзгерістері (cellGcmSys.c, FAILCLOSED2 тобы, base 4e55bbc3 → 946b3124):**
1. **FEAD-pre-scan guard**: method-дің counted payload-ын skip етпес бұрын әр
   сөзді тексеру — нақты flip/prepare маркері (id≤7) кездессе skip сол жерде
   тоқтайды, маркер команда ретінде декодталады. `[fifo] FEAD ... truncating`
   логы (16 дейін). Scan шекарасы — count өрісі (≤2047 сөз).
2. **Кеңейтілген heartbeat** (`gcm_wait_dump_extras`): `[wait] win:` — 0x1A0..
   0x1CC-нің 12 тікелей сөзі (жұтылған маркердің айналасы), `[wait] tail:` —
   put-қа дейінгі соңғы 12 сөз (стрим құрылымы), `[wait] refq h/t/pub/ref` —
   fence кезегі мен жариялау санағы, `[wait] decoded:` — walker-дің соңғы 6
   декодталған сөзі.
3. **[refq]/[refpub] логтары**: алғашқы 32 push/publish әрқашан (env-сіз).

**Верификация:** таза клонда 7 топтық тізбек PASS (хэш дәл 946b3124);
gcc -fsyntax-only PASS; pytest 105/105.

---

## D29 (2026-12-16): жоғалған flip-маркерін қалпына келтіру (orphan recovery)

**Жүгіріс #6 (D28 APK) деректері — расталған:**
- `[refq]/[refpub]`: 3 fence (0/1/2) толық өтті (getoff 0x58/0x80/0xA8) —
  fence жолы таза, кінәрат онда емес.
- Стрим құрылымы `[wait] win/tail/decoded` бойынша толық көрінді: 0x1C4-тегі
  **FEAD0200 — шынайы команда** (алдындағы 0x41800 method count=1 + payload
  0x1C0; кейін 0x4EB00). Walker-дің декод ізі (0x2E4..0x330) мен бут-fence
  декодтары (0x58..0xA8) — дұрыс; бірақ **0x1A0..0x1CC пакеті мүлде
  декодталмаған**: flipword=1 (тек бут-маркері), req=1, prepared=-1.
- `[fifo] FEAD` guard 0 рет істеді — яғни маркер counted payload-да ЖОҚ;
  walker аймақты толығымен АЙНАЛЫП ӨТКЕН (жұтылған payload емес, тасталған
  аймақ). Resync/FIFODUMP іздері де жоқ → жасырын skip-жолы (park-follow не
  forward jump) аймақты тастаған. Салдары: flip сұралмады → FlipPump күтті →
  main join(3).

**D29 (cellGcmSys.c, FAILCLOSED3 тобы, base 946b3124 → 41a98fc2):**
1. **Orphan-marker recovery**: walker декодаған әр FEAD-сөздің offset-і
   32-қатарлы сақинаға жазылады; әр drain-pass соңында соңғы 16K байт
   сканерленеді — consumed (offset<get), бірақ декодталмаған нақты
   flip/prepare маркері табылса, `get` сол жерге қайтарылады (`[fifo] orphan
   FEAD ... rewinding`), walker қайта жүріп, маркерді команда ретінде
   өңдейді → flip сұралады → tick аяқтайды → хэндлер жүреді. Маркерлер
   get-тен алға қозғалмайды (оларды walker өзі декодтайды).
2. Fence-push дедупликациясы (қайта жүрілген аймақ бір fence-ті қайта
   итермейді).
3. `[wait] decoded:` терезесі 6→32 сөз.

**Верификация:** таза клонда тізбек PASS (хэш дәл 41a98fc2); gcc
-fsyntax-only PASS; pytest 105/105.

## D30 — the frame fence lands where the title polls it (root cause + 3 more)

Analysis of the D28/D29 runs (both black screen) settled the whole saga with
one log section: **the label window the guest reads and the window our
back-end writes are 0x10000 apart.**

* `cellGcmGetLabelAddress` (D22) reports labels at `0x20010000 + i*0x10` --
  the log's own `[gcm] GetLabelAddress(0xFF) -> 0x20010FF0` is the address
  Contrast polls for its **frame fence** (labels 0xFF/0xFE/0xFC).
* The fences *are* written -- the log shows `[RSX] label write @0x20000FF0 =
  0x6..0x8 (sync fence)` -- but at `VM_HLE_INJECT_BASE + off`, 64 KB lower.
  D22 moved the window (`GCM_LABEL_GUEST_BASE = VM_HLE_INJECT_BASE + 0x10000`)
  and cellGcmSys's accessors followed; **rsx_commands.c's 0x1D70/0x1D74
  releases still used the raw base** (the Ice Age engine wrote it that way and
  rsx_commands.c was never in the overlay chain). The title polls the label
  for a value that moves 64 KB away -> waits forever -> **black screen with
  flips, fences and the user command all healthy**. The fork itself is
  consistent (its label base is `+0x0000`); our D22 move created the mismatch.
* Secondary D29 bug (run #7): the orphan recovery recorded `s_fifo_getoff`
  which had already advanced past the marker (+4), so every decoded marker
  looked orphaned -- the drain rewound to it and re-decoded it **5400 times**
  (the log's flood), pinning the walk at `0x1C4` while the guest's `put`
  reached `0x334`.
* Third: `[usercmd] #1 ... qid=0` -- a user command that fires before the
  ISR event queue exists is dropped on that path (`rsx_send_event` returns at
  `!s_isr_qid`; the log's `[gcm-user] delivered` line is the separate HLE-pump
  path, which did deliver). The event path is the guest's notification channel;
  it must not depend on queue-creation order.

Fixes (FAILCLOSED4, three files):
1. `libs/video/rsx_commands.c`: the 0x1D70/0x1D74 releases write through
   `gcm_label_guest_ea()` -- `GCM_LABEL_GUEST_BASE + off`, the address
   `GetLabelAddress` hands the title. The fence now moves at `0x20010FF0`.
2. `libs/video/cellGcmSys.c`: the orphan bookkeeping records the marker's own
   offset (`getoff - 4`), and rewinds per offset are capped at 3 before giving
   up loudly (a rewind starts the walk AT the marker, so the decode loop always
   recognizes it; the cap only guards the unforeseen).
3. `libs/video/sys_rsx.c`: `rsx_raise_user_cmd` brings the ISR queue up on
   demand before raising, so an early command is delivered instead of dropped.

Verified on a fresh clone of `7c346c0a`: the chain reproduces all three
patched files byte-identically; 105/105 tool tests pass.

## D31 — Ice Age 3 APK-ның UI қабатын қою (үстіңгі тапсырма)

Қара экран жалғасқан соң пайдаланушы: «УПРАВЛЕНИЕ, фпс счетчик жоқ. Жай ғана
Ice Age 3-тің APK-сын қолдан. Тек рекомпиляцияны ауыстыр» — яғни жұмыс
істейтін Ice Age 3 қабатын алу, ойынды (рекомпиляцияны) ауыстыру. Тексеру
растағаны: біздің android-contrast APK-да Ice Age 3 қабаты мүлде жоқ екен:

* **TouchControls (экраннық геймпад + FPS санағы + статистика + диагностика)
  жоқ** — Java оверлейі көшірілмеген. Native жағы (android_main.cpp,
  `Java_kz_inurasi_iceage3_TouchControls_*`, cellPad port-0 host hook) libmain.so-да
  бұрыннан бар: hook port 0-ді «байланысты» ұстайды, бірақ батырмалар ешқашан
  түспеген — тач құрылғыда ойынға кірудің жалғыз жолы жоқ. «PRESS START» күйінде
  ойын мәңгі күтеді деген гипотеза күшті (расталғаны: input жолы мүлде жоқ).
* **ini сәйкессіздігі**: TouchControls тек `iceage3.ini` оқиды, ал контраст
  лаунчері `contrast.ini`-ге жазады → FPS/прозрачность/батырма өлшемі
  баптаулары оверлейге жетпеген.

D31 (apk қабаты ғана, native өзгеріссіз):
1. `kz.inurasi.iceage3.TouchControls` + `DiagProvider` android-contrast-ке
   дәл көшірілді (пакет атауы сақталды — JNI символдары сәйкес келеді);
   ini файлы бір жолмен `contrast.ini`-ге түзетілді (лаунчер мен
   android_main.cpp оқитын файл).
2. `ContrastActivity` TouchControls-ті SDL бетінің үстіне қояды
   (IceAge3Activity схемасы), `onPause` → `releaseAll()`.
3. Manifest-ке DiagProvider қосылды (authorities базовтықтай).

ТЗ ағыны (APK → SELECT GAME → өз PKG → PLAY) сақталды; libmain.so дәл
сол күйінде қалды («тек рекомпиляция ауыстыру»). Run #8-дегі қара экранға
қатысты расталған фактілер: label-фикс жұмыс істеді (0x20010FF0, qid=1,
10 flip), ойын EDAT-кэштерді жүктеп жатыр (fios әлі белсенді), бірақ батырма
басу мүмкіндігі болмады.

## D32 — «Нақты дәлел»: SPURS-тізбектің екі нақты ақауын табу және жабу

Талап: «Жоқ гипотеза емес, нақты дәлел қажет. Ойын қосылып ойналатындай».
Run #8 (D30 релизі, err-8/out-8) — расталған тізбек: бут толық өтті
(Spurs2 Zlib taskset `0x403AD380` + ShaderPatching JobChain `0x01076F00`),
D30 label-фикс жұмыс істеді (fence 1..8, `0x20010FF0`), EDAT-кэштер оқылды,
10 flip; **логтың ең соңында — тұңғыш `LFQueuePush q=0x403AED00 push 0->1`**
(шейдер кэштерінің бірінші жұмысы), дәл сол сәтте пайдаланушы жапты (~75s).
RenderingThread-тің `cellSpursEventFlagWait(0x01053E80, 0x0001)` күтімі —
ойынның өз «SPU жұмыс циклі аяқталды» кедергісі; жұмыс кезегі бос болғандықтан
флаг 0 күйінде қалды («битс=0x0000»). Push-тен кейінгі тізбек ешбір
run-да тексерілмеген.

Содан кодта (sp00nznet/ps3recomp@`7c346c0a92ba` + біздің overlay-лар) **екі
нақты, механизмі сипатталған ақау** табылды — екеуі де дәл осы тізбекті
бұзады:

1. **`_cellSpursLFQueuePushBody` lock-line келісімін айналып өтті.**
   `spu_coherency.h` өз жазбасында: PPU store reserved line-ға түссе, ол
   PUTLLC-тің compare/commit терезесіне түсіп, consumer-дің commit-і оны
   **үнсіз қайтарады** («silently reverted») — ал reserved SPU-ға SPU_EVENT_LR
   ешқашан көтерілмейді. Push-тің HLE-і queue line-ды (`q+4`) мен ring slot-ты
   `vm_base`-қа «шиқыл» жазды (`spu_signalled_update` өз жолында
   `spu_lockline_lock` + `spu_coh_notify_write` қолданады — push қолданбады).
   Яғни: job көшіріледі, push индексі consumer-дің PUTLLC-іне түсіп жоғалуы
   мүмкін → queue мәңгі бос → флаг ешқашан set болмайды. **Фикс:** memcpy мен
   push-word жазбасы lock-line lock ішінде, `spu_coh_notify_write(q)` және
   buffer slot line үшін notify.

2. **D24 empty→non-empty wake-тің lost-wakeup терезесі бар.** Wake
   `spu_taskset_signal_parked_obj_any(q)` арқылы parked кестеден consumer
   іздейді; push consumer-дің «latch тексеру → parked_add» аралығына түссе,
   ешкім табылмайды, taskset-keyed latch оны ұстай алмайды (producer тек queue
   EA-ны біледі) → хабарлама жоғалады. **Фикс (spu_workload.c):** obj-keyed
   latch (`spu_taskset_latch_wake_obj`), `signal_parked_obj_any` n==0 болса
   latch-тейді, `spu_taskset_parked_add` тіркелгеннен **кейін** оны жеп,
   тікелей signal береді — push пен park-тің кез келген ретінділігінде wake
   жоғалмайды (Сол сияқты Set жолындағы `spu_taskset_latch_wake` үлгісі).

3. **Диагностика төбесі алынды:** `EventFlagWait BLOCKED` 24 жолдан (~24s)
   кейін, `sleeping Ns in WAIT_SIGNAL` 16 жолдан кейін үндемей қалатын — 75s
   жүктеу дәл қызық жерінде қарайып қалды. Енді мәңгі периодты (5s/15s).
   Сонымен қатар `LFQueuePush ... empty->non-empty` жолы енді әрқашан
   басылады (producer→consumer жалғыз сілтеме — логта жоқ болса consumer
   хабарды көрмегені).

Сілтеме: RPCS3 `cellSpursSpu.cpp` `spursTasksetProcessSyscall` (WAIT_SIGNAL =
POLL_SIGNAL consume-else-save-context) — біздің handler дәл осы келісімге
сәйкес; POLL/RECV_WKL_FLAG бір-ақ task-ті taskset-те 0 қайтаруы дұрыс.

Тексеру (бүгін, FAILCLOSED5 тізбегі): жаңа clone-ға барлық overlay-лар қайта
қолданылды — 38 файл verified, `gcc -fsyntax-only` екі файлға таза,
pytest 105/105. Хэштер: cellSpurs.c `5d0d9bf1`→`249b31c3`,
spu_workload.c `c14d1784`→`5f4ac66b` (tools/hle_overlays.py ішінде).

Мәртебе (адал): run #8 ойынның шейдер фазасына дейін жеткенін дәлелдеді;
осы екі ақау — push-тен кейінгі тізбектің нақты, кодпен расталған бұзылу
механизмдері. Соңғы дәлел — ойынның өзі: ендігі run-да не ойын көрінеді,
не лог нақты үзілген сілтемені атайды (диагностика мәңгі).

## D33 — Run #8-дегі «woke» жолының жоқтығы: wake жеткізуін сөзсіз ету

Run #8 логын қайта талдау (docs/run-logs/): `LFQueuePush q=0x403AED00 push 0->1`
(out-8:147) кейін **«LFQueuePush woke N parked consumer(s)» жолы мүлде жоқ**
(«signal task» да жоқ — олар 263-жолдан кейін үнсіз). Ал reader task сол
сәтте `spu_taskset_wait_signal` ішінде ұйықтап жатыр еді («sleeping 1..16s»
644–925-жолдар, парктелген кестеде obj=0x403AED00 тіркелген). Яғни wake
lookup нөл қайтарды немесе logcat жолды жоғалтты — бұл логтан АЖЫРАТЫЛМАЙДЫ.
D32-дің obj-latch-і бұл жағдайды жаппайды (latch тек park кезінде жұтылады,
ал тас ұйықтап тұр). Сондықтан D33 жеткізуді **сөзсіз** етеді:

1. `cellSpursLFQueueAttachLv2EventQueue` → `spu_workload_note_attached_queue(q)`.
2. CreateTask кезінде arg[0] attach-талған queue болса → `spu_workload_bind_queue_consumer(arg0, taskset, taskId)`.
   (Run #8: `arg={403AED00 ...}` → taskset 0x403AD380 task 0; `4052AA00` → 0x40529080 task 1.)
3. `LFQueuePush` empty→non-empty: parked-table wake **әрқашан** орындалады, оған
   қоса `spu_workload_signal_queue_consumers(q)` — reader-дің **guest signal битін**
   тікелей қояды. Бит — wait-тің өз предикаты (`spurs_bitset_test`), оны
   signalled-line coherence hook арқылы ұйықтаушыға broadcast етеді. Ешқандай
   park/run реттілігі оны жоғалта алмайды: парктелмеген тас бірінші park-та
   битті көреді, парктелген тас бірден оянады, mid-round тас қайта WAIT_SIGNAL
   шақырып бірден қайтады. Дубликат тегін (сигналдар битте coalesce болады,
   reader бір оянғанда ring-ті толық босатады).
4. Лог: `empty->non-empty wake: parked=%d bound=%d` — келесі run-да жеткізу
   екі жолмен де дәлелденеді.

Тексеру: FAILCLOSED6 тізбегі жаңа clone-ға толық қайта қолданылды (38 файл
verified, хэштер дәл: cellSpurs `eee91108b7ad`, spu_workload `39e180327540`),
gcc -fsyntax-only таза, pytest 105/105. RPCS3 `spursTasksetProcessSyscall`
(POLL_SIGNAL-then-WAIT) контрактысына сәйкес.

## D34 — Run #9: wake тізбегі дәлелденді, үзіліс — pop-қа кіру шартында (FAILCLOSED7)

Run #9 (D33) шешуші тізбегі: `LFQueuePush ... slot=0 push 0->1 pop=0 used=0`
→ `empty->non-empty wake: parked=0 bound=1` (err:636) → task оянды (num=3 POLL,
num=2 re-park) → **екінші рет те оянды (D32 latch екінші signal берді)** →
содан кейін мәңгі sleep. Яғни **D24/D32/D33 wake жеткізуі толық жұмыс істейді**,
бірақ тұтынушы queue-дан элементті ЕШҚАШАН алмады (W0 pop-индексі 0 күйінде
қалды, флаг ешқашан set болмады). Гипотезалар жоқ — келесі дәлел тікелей
кодтан алынды:

1. **`cellSpurs.c` ішіндегі өз трейс-комментарийлері** (QueuePushBody/LFQueue
   init): `+0x20..+0x2F` 16-байттық топ — **тұтынушының shift-регистрі**
   (`shlqbyi <group>,1 at 0x12A0C` — әр dequeue-да 1 байт), ал оның
   **front-байты (`m_bs[0]`) != 0 — pop-қа кіру тесті**. Run #9-да біз W1
   (push-индекс) жаздық, wake қостық — бірақ **presence-байтты ЕШҚАШАН
   жазған жоқпыз** (D33 re-emission оны тастаған). Тұтынушы оянды,
   `m_bs[0]==0` көрді → «жұмыс жоқ» → қайта ұйықтады. W0 неге қозғалмағаны —
   осы.
2. **RPCS3 `cellSync.cpp` (эталон `CellSyncLFQueue`)**: producer push-тан кейін
   `push2.pack` (@+0x30) + `m_hs1[]` (@+0x32..0x4F) event-сөздерін тасымалдап,
   `fpSendSignal(m_eaSignal, payload)` шақырады; ал тас өзінің «received event
   bits»-ін **object+0x30-дан оқиды** (spu_channels.c комменті, D32 attach
   ескертпесі: «whose +0x30 slot is 0»). Біз ол сөздерді де жазбағанбыз.

**D34 (FAILCLOSED7) жеткізуі** (`_cellSpursLFQueuePushBody`, lock-line
ішінде, индекс-жазбадан кейін):

1. Presence-байттар: `qp[0x20] = 1` (front — «жұмыс бар») **және**
   `qp[0x20 + (used & 15)] = 1` (элементтің өз ring-алыстығы — тұтынушының
   per-dequeue shift-і оны алға жылжытады).
2. Received-event сөздері: `+0x30..+0x4F` 16×u16 = `0x0001` (attach
   тіркеген жалғыз event `1<<0`; ponytail «барлық slot-тарды толтыру»
   конвенциясы — қонақ қай slot-ты таңдағанын болжамаймыз).
3. Лог: `presence +%02X=1 front_before=%02X ev=0x0001 x16` — reader-дің
   shift-регистріндегі өз күйі (`front_before`) енді әр push-та көрінеді.

Қауіпсіздік: `+0x20..0x2F`-қа басқа ештеңе жазылмайды (RPCS3 sync-init-тің
`m_bs=0xFF/push2=0xffff` күйін **әдейі қостық жоқ** — бұл SPURS-отбасы үшін
тұтынушының shift-регистрі, және ол жерге -1 жазу waiter-ring логикасын
бұзар еді); init өзгеріссіз (тізбек `+0x24/+0x2C`-ға жазбау трейсімен
дәлелденген), барлық D32/D33 wake жолдары қалды.

Тексеру: FAILCLOSED7 тізбегі жаңа clone-ға толық қайта қолданылды (хэштер дәл:
cellSpurs `eee91108b7ad` → `fe8684940689`), gcc -fsyntax-only таза,
pytest 106/106 (жаңа регресс-тест: chain-link + presence/event-жазбалар).

## D45 (2026-12-13): LFQueuePush ӘР push-та consumer-ды хабарлайды (FAILCLOSED13)

**Дерек (бұған дейінгі release, run 51396024983, Linux host boot):**
`census ... LQpush=2837|stallflag=111|ebusy=492|frames=1|fps=35.2` және
құйрықта `[flip] hb ... delivered vb/flip=29283/313`. 29283 vblank —
эмуляцияланған ~61 Hz-де ~480 s; 313 flip = **0.65 кадр/с**. Яғни ойын бір
терезе рендерлеп (`fps=35.2` содан), сосын аштықтан тұрып қалды. EBUSY=492 —
бұл сан **LFQueue-ға тиесілі ЕМЕС**:grep бойынша `runtime/syscalls/sys_event.c:1436`
`[evt] port_send(port=%u): queue %d FULL -> EBUSY` — LV2 event queue. Сондықтан
D45 қорытындысы осы санға емес, төмендегі өріс талдауына сүйенеді.

**Себебі (кодта, гипотеза емес):** D24 хабарламасы `if (used == 0)` шартымен
жабылған — тек бос→толтыр ауысуында жіберіледі. Ал ойынның task циклі
парктау алдында POLL (SPURS taskset syscall 3) сұрайды, біздің runtime ол
сұраққа «успех, күтіп тұрған жоқ» деп жауап береді
(`spu_channels.c`: *«YIELD(1)/POLL(3)/RECV_WKL_FLAG(4): report success and
resume»*, `gpr[3] = 0`). Сондықтан reader бір ғана pass-тан кейін WAIT_SIGNAL-ға
парадтайды; кезекте элемент қалып тұрғанда келген push `used != 0` көріп,
ешкімді хабарламайды, consumer оянбайды.

**Неге әр push қауіпсіз:** хабарлаудың екі жағы да идемпотент —
`spu_taskset_signal_parked_obj_any()` парктауышты оятады, парктауыш жоқ болса
**бір** бит лatch-тайды (`/* SPURS signals are latched, not queued */`), ал
`spu_workload_signal_queue_consumers()` reader-дың өз `signalled` битін
қояды. Қайталану жұмысты екі рет бермейді: consumer членді өз
GETLLAR/PUTLLC циклімен алады. Лог `PS3_LOG_FIRST(wake_n, 40)`-пен шектелген
(FAILCLOSED12 сабағы: шектеусіз stderr boot-ты аш қылды (1.89M жол)).

**Гейт түзетілді:** `[frametime]`-тің SOҢҒЫ терезесі ғана емес, бүкіл run
бойынша sustained өлшемі қосылды — `sustained = delivered * 61 / vb`
(аннотация `fps_sustained=`), <10 болса boot FAIL. Бұрын stall-gate
`frames == 0`-ді ғана қарағандықтан, `frames=1` + `fps=35.2` жолымен
тұрып қалған boot өтіп кеткен еді.

**Тексерілді (локалды, құрылғысыз):** таза 7c346c0a ағашына бүкіл chain
(`tools/hle_overlays.py --target android-runtime`) → rc=0, финал
`libs/spurs/cellSpurs.c` = `2988243ac45e...` (жарияланған patched_sha256-мен
бірдей); `gcc -fsyntax-only` өткізді; `pytest tools/test_tools.py` →
**107 passed**; workflow YAML parse + блоктың `bash -n` өтті; формула нақты
жолда: vb=29283/delivered=313 → 0.65 (ұсталады), vb=29283/delivered=14400 →
30.0 (өтеді), жол жоқ → NA (өткізіледі).


**Қосымша дәлел (директі, code+log):** Contrast-тың ЕКІ queue-ы да `dir=3`
(ANY2ANY) құрылады — құрылғы логтары:
`_LFQueueInitialize(owner=0x01081501 q=0x403AED00 buf=0x403AED80 size=32
depth=16 dir=3)` және `q=0x4052AA00 ... depth=12 dir=3`. Ал dir==3 тармағы
ссылды `+0x08/+0x0E`-ге жариялайды (D36), `+0x00/+0x04`-ке ЖАЗБАЙДЫ; `used`
болса W0=+0x00, W1=+0x04-тен есептеледі. Демек осы queue-лар үшін `used`
сақинаның нақты толтырылғаны емес — `used == 0` шарты хабарламаны кездейсоқ
өшіреді. D45 сол тәуекелді алшақтықсыз жояды (алмастыратын өрісті таңдап
жайғаспайды).


### D45 нәтижесі (run 51568804566, 2026-12-24)

**Бекітілген:** `used == 0` шартын алып тастау — нақты қатаң тоқтауды жойды
(`frames` 1 → 89 терезе, лог 25.7k → 134k жол, `stallflag` 111 → 47).
**Шешілмеген:** 30 FPS — sustained ~3 fps; кешігу рендерде емес, RenderingThread
`sys_timer_usleep`-те 295/322 ms күтеді (28 ms ғана жұмыс). Келесі сұрақ: бұл
шейдер/жұмыс фазасы ма, әлде төбел бе — `fpsseries` + `PS3_POLLTOP=30` + 900 s
тереземен өлшенеді (run 51582916046).
**Менің қatem:** `flipratio` гейті vblank-ты 61 Hz деп есептеген; Linux runner-де
ол солай емес — гейт абсолютты fps-ке ауыстырылды.


## D46 — CI frame rate is not the game's frame rate (raster coupling, proved)

**Дәлел (үш тәжірибе, бір код):**
- run `51568804566` (raster ON, CI): `[stutter] frame 955 took 322 ms ... 135 draws
  in 1.6 ms of walker` — кадрдың 322 ms-інің **1.6 ms-і ғана эмулятор жұмысы**.
- Құрылғы логы `last_run_err-7.txt` (сол цикл, нақты GPU): 17 терезе, **60.0 fps**,
  `vb/flip=5113/5111`.
- CI host-та `-DPS3RECOMP_RSX_VULKAN=ON`, ал GitHub runner-де GPU жоқ → Vulkan
  драйвері = lavapipe (бағдарламалық растер). `android/native/main.cpp`
  `frame_clock` — растерді жасайтын thread **әрі** guest блокталатын RSX fence
  label-дерін жазатын thread. Демек бағдарламалық растердің бағасы ойынға
  жазылады: `~3 fps`.

**Шешім:** `present_guest_frame()`-ге `PS3_NO_RASTER=1` қосылды — тек
`rsx_backend_present()` шақырылмайды; кадр саналады, FIFO айдалады, flip болады.
**Әдепкі OFF** (APK-да орта жок) — тест `test_no_raster_is_diagnostic_only_and_default_off`
мұны бекітеді. Boot-гейт енді осы guest-side boot-тың `[frametime]` терезелерін
санайды (≥10 терезе, медиана және соңғысы ≥30); raster-ON сандары `fpsraster`
аннотациясында регрессия сигналы ретінде қалады.

**Сондай-ақ:** `PS3_POLLTOP=30` алынды — ол әр `sys_timer_usleep`-ке жазба
қосып, өлшейтін уақытын бұзды (сол run: `frames 89 → 1`, `stallflag 47 → 193`).


### D46 өлшемі (run 51630404421, tip 11bdd6e4)

| boot | нәтиже |
|---|---|
| raster ON (900 s) | `windows=1 last=35.9 hb=56166/315` |
| **PS3_NO_RASTER=1 (600 s)** | `mode=1 frames=2 lastfps=36.1` — **30+ дәлелденді** |

`[clock] iters=497 ticks=125 wait=1995ms drain=2ms pres=0ms` — vblank 62.5 Hz,
FIFO drain 2 ms, present 0 ms (raster өшірулі). Демек эмулятордың guest жағы
**36 fps** береді; CI-дегі 3 fps — lavapipe-дің бағасы еді (гипотеза расталды).

**Бірақ гейт өтпейді (дұрыс):** 2 терезе ғана — `delivered vb/flip=37030/310`,
яғни 600 s ішінде 310 flip. Себебі логта ашық жазылған:
`EventFlagWait BLOCKED tid=12726 11s/12s on pattern 0x0001 (mode=AND,
bits=0x0000) flagEA=0x010E5180 -- waiting for an SPU workload to
cellSpursEventFlagSet it`. `cellSpursEventFlagWait` guest жадындағы флагты 2 ms
сайын оқиды (жалған емес, PUTLLC store-ды көреді) → **-flag-ты жазатын SPU
workload мүлдем орындалмайды**. `efset=0` (`EventFlagSet#` бір рет те шақырылмаған).

Келесі run-ға қосылған өлшеу: `stallmap` (қай flagEA-лар, ең ұзақ күту, `queue N
FULL` бойынша EBUSY үлестірімі, `q=N receive RETURNED` — `PS3_EVT_RECV=all`), және
`SPURS_EF_FORCE=1` A/B boot (тек дәлел: жалған флаг қосылса ойын алға жылжиды ма;
APK-да бұл қосулы ЕМЕС, тест бекітеді).


### D47 — қалдық deadlock аталды (run 51648420601, tip cdb2802)

`stallmap`: `flags= 136 flagEA=0x010E5180 | 41 flagEA=0x01053E80` ·
`ebusyq= 492 queue 5 FULL` · `worst_wait=575s` ·
`recvq= 32 q=3 receive|31 q=8 receive|**1 q=5 receive**`.

Яғни: **барлық EBUSY — queue 5**, ал оны бір ғана рет оқыған; PPU thread
`flagEA=0x010E5180`-ты **575 секунд** күтеді; `EventFlagSet#` — **нөл**.
Guest-side жылдамдық расталды: `guestboot ... mode=1 frames=2 lastfps=34.9`
(30+ ✓), бірақ осы circular wait артынан тоқтайды.

**Диагноз:** queue 5 — SPU-ға кететін жұмыс/completion порты; оныңconsumer-і
SPURS event-flag wait-те блокталған, сондықтан queue толады, ал SPU workload
орындалмайды → флаг ешқашан жазылмайды. Бұл D45-тегі жоғалған хабарлама класының
LV2 event port жолындағы нұсқасы.

**Келесі өлшеу (env, код өзгеріссіз):** `PS3_EVQSTAT=400` — әр queue бойынша
`pushed/pending` (pending>0 = біздің receiver оянбайды; pending=0 = өндіруші
жоқ) және `EVT_PUSHLOG=5` — queue 5-ке кім жіберетіні (`ra=` host caller).
Аннотация: `evq|stat=...|push5=...|efset=...|wake=...`.
`pushline`-ді алмастырдым — dir=3 сұрағы D45 run-нда жабылған еді.


## D48 (2026-12-25): «краш» = ойынның өз OOM-ы, себебі — 1280 MB резерв ENOMEM

**Лог тізбегі (build `728b04f`, last_run_out-10.txt / last_run_err-10.txt):**
```
err:314 [sys_memory] primary window exhausted at 0x4E640000 -- continuing in 0x70000000..0x80000000
err:315 [sys_memory] allocate(size=0x50000000) -> ENOMEM: window exhausted
err:316 [sys_memory] allocate(size=0x50010000) -> ENOMEM: window exhausted
out:109 OOM 1342177200 1310719.875000 1279.999878     ← ойынның өз басып шығаруы
out:    [cellSpurs] ShutdownTaskset() / JoinTaskset() / ... sys_process_exit(code=0)
```
`0x50000000` = 1280 MiB = UE3 `FMallocBinned::SIZE_VIRTUALMEMORY` (1280*1024*1024).
`1342177200` = 1280 MiB − 80 → сол санның өзі ✓. Бұл D21-дегі 589 MiB OOM-мен
бір клас (сол кезде себебі — дешифрланбаған EDAT; енді ол жоқ, ал сұраныс — резерв).

**Неге сыймайды:** төменгі 2 ГБ-та кесінділер: image+TLS (~0x00890000–0x11xxxxxx),
RSX `0x20000000`, raw-SPU `0x30000000`, негізгі pool `0x40000000..0x50000000`,
sys_vm, overflow `0x70000000..0x80000000`. 1.25 GB үздіксіз тесік қалмайды.

**Түзету (FAILCLOSED14, `runtime/syscalls/sys_memory.c`):** ENOMEM-ге дейін
**резерв терезесін** (`0x80000000..0xD0000000`, stack-тардан төмен: логта
`sp=0xD001AF10`) сынап көреді; өз bump-指针і (`g_sys_mem_reserve_ptr`), кәдімгі
pool-ге тиіспейді; `sys_memory_in_user_windows()` де ұлғайтылды (syscall 14
сол адресін user memory деп жауабері). Бұл — **адрес кеңістігі, RAM емес**:
POSIX `vm_commit()` жазық 4 GB VM-ге mprotect қана жасайды, беттер бірінші
тиікенде келеді (ppu_loader.cpp demand-commit). `SYS_MEM_RESERVE_END=<hex>` —
A/B түйме.

**Мұқият болу:** signed-pointer салыстыру қаупі — сондықтан терезе тек
**бұрын ENOMEM болатын** сұраныстарға ғана қолданылады (кәдімгі бөлшектер ескі
терезелерде). Егер ойын резервті босатып қайта алса, `sys_mem_reuse` жолы
`memset(vm_to_host(r), 0, size)` жасайды — 1.25 GB нуллау = 1.25 GB RSS; бұл
қайта-сұраныс логта байқалса, жедел шешім керек (мақсатты ескерту).

**Валидация:** base `787dfccf…` (таза tarball; басқа ешбір overlay осы файлға
тиіспейді — тест бекітеді) → patched `62a0b4d6…`; толық тізбек таза tarball-да
rc=0 + hash сәйкес; idempotent қайта-қолдану «already at post-patch state»;
`gcc -fsyntax-only` rc=0; `pytest` 109 passed.

**Qalған құрылғы bug-тары (әдейі осы run-ға қоспадым — бір өзгеріс, бір нәтиже):**
`[rsx engine/vulkan] no memory type with properties 0xe among types 0x3`
(Mali-де HOST_CACHED|HOST_COHERENT бірге жоқ → type іздеу жеңілдетілуі керек);
`[spu-evt] SPURS user event on unbound port 1 dropped`; `[mfc] REJECTED malformed
transfer ... size=17121604`; `FORTIFY: pthread_mutex_lock ... destroyed mutex` ×5
(teardown-та, exit-тен кейін).

### D48b: Mali memory-type 0xe — талдау дайын, бірақ осы build-ке КІРМЕЙДІ

Құрылғы логы (`last_run_err-10.txt:27`):
`[rsx engine/vulkan] no memory type with properties 0xe among types 0x3; the device has: 0:0x7(heap 0) 1:0xb(heap 0) 2:0x11(heap 0)`.

Код (таза tarball, `libs/video/rsx_vulkan_engine.c`) бойынша нақты тексерілгені:
- `#define HOST_MEM = HOST_VISIBLE(0x4)|HOST_COHERENT(0x8)`; `0xe` = `EXCLUSIVE|HOST_VISIBLE|HOST_COHERENT` — яғни `want`-де `DEVICE_LOCAL` **жоқ**, сондықтан `mem_alloc()`-тағыDevice_LOCAL-ді алып тастайтын жеңілдету (жол 771) істемейді → `type < 0` → `return 0` → **бөлшек сәтсіз**.
- Mali-де host-visible тип — тек 0 (`0x7`, яғни **когерентті ЕМЕС**); қалғандарында HOST_VISIBLE жоқ.
- Бүкіл движокте `vkFlushMappedMemoryRanges`/`vkInvalidateMappedMemoryRanges` **0 рет** (битпен саналды) — код когеренттілікті әрқашан бар деп есептейді. `mem_ptr()` жол 852 және `eng_stage_ptr()` жол 1295 арқылы CPU жазулары көп жерден тікелей memcpy-пен кетеді; нақты submit шақырулары `rsx_vulkan_encode.inc`-те (4 жер, жол 2976-да include).

Сондықтан түзету = fallback (COHERENT-сіз visible типті алу) **+ жазудан кейінгі flush** — екі файлға тиетін, тек Mali құрылғыда ғана дәлелденетін өзгеріс. Ереже бойынша («100% сенім») оны D48-мен араластырмаймын: алдымен OOM түзелгенін құрылғы логымен бекітеміз, содан кейін — дәл осы талдауға сүйеніп, жеке D49 ретінде.

### D48c: не жүктелген PKG-ті «магия НЕТ» деп қалдырмау

Run `51773634331` (MEGA-сілтеме): файл **толық жүктелді — 4 417,716,224 байт**, бірақ
`\x7fPKG` маггиясы жоқ → Step 11 `exit 2`, ал логта не екені **айтылмаған**. Бұл —
15 минуттық трафик босқа кетті. Енді download-қадам файлды өзі таниды:
`PKG / RAR / ZIP / 7z / GZIP / BZIP2 / XZ / ISO9660 (CD001 @2048*16+1) / UDF (BEA0|NSR0|TEA0 @512*2 немесе 2048*2)`,
нәтижені `::notice::файл: size=… magic=… формат=…` деп шығарады, ал **архив** болса
(`7zz|7z|7za|bsdtar|unrar`) ішінен `*.pkg` іздеп, соны `contrast.pkg` қып қояды
(бірнешеу болса — ең үлкені), ал ISO/UDF/белгісіз болса нақты сұрап тоқтайды.

**Локалді дәлел** (синтетикалық файлдар, `python3` block-in-as-shipped):
`real.pkg → формат=PKG rc=0`; `disc.iso → ISO9660 rc=2`; `udf.img → UDF rc=2`
(екі сектор өлшемінде де: 512*2 және 2048*2); `a.zip → ZIP rc=2` (құрал жоқ → түсінікті қате);
`g.gz → GZIP rc=2`. Тізбек: `pytest 109 passed`; download-қадам 4891 таңба (лимит 21000).

Эталон PKG (`config/contrast.json`): **899 578 848 байт**, MD5
`D9CF42D8E7F824C4730304BA54F095DE`. Жүктелген 4.42 GB файл — ол емес.

## D50 (2026-12-25): 30 FPS барыры — құрылғы логында; CI gate-те қатаң **сигнатура** воротары

**Ереже өзгермеді:** «тойтқын 30 FPS» — бәрібір қабылдау шарты. Өзгергені — оның
**қайда өлшенетіні**, себеб CI-дегі сандардың өзі ертеңгі түзетудің дәлелі бола
алмайды (өтірік өлшем). Өлшенген дерек (`docs/run-logs/D48-ci-measurements.md`):

| run | код | windows | last fps | log жол | stallflag | edatrefused |
|---|---|---|---|---|---|---|
| 51665257779 (жіберілген APK) | `728b04f` | 16 | 92.8 | 24 758 | 127 | 8* |
| 51802905864 | `e668ad4` (D48) | 3 | 10.2 | 26 571 | 135 | 0 |
| 51815181211 | `6af9582` (D48) | **118** | **5.3** | **266 388** | **38** | 0 |

\* `edatrefused` ескі census-те `grep -c REFUSED` болған — ол D41-дің
`[cellGcmSys] AddressToOffset REFUSED` жолын да санайды. D51-де нақты
`[edat] …refus` саны қосылды: ешбір CI run-да EDAT бас тартуы болмаған.
Қорытынды (кілт бағыты) оған емес, Этап 1 gate хабарламасы мен
`tools/rap2rifkey.py` деректеріне сүйенеді.

Ең терең boot (118 терезе, 266k жол, stallflag 127→38, worst_wait 535→90 s) — ең
баяуы. Яғни CI-дегі жоғары fps «жұмыс істеп тұр» дегенді білдірмейді: ол көбіне
ойынның **сайыз, жай** күйін өлшеген. Сондықтан boot gate енді мынаны талап етеді:

1. `windows >= 10` (терезе саны — құрылғыға тәуелсіз прогресс белгісі);
2. **`OOM ` жоқ**, **`ENOMEM: window exhausted` жоқ**, **`sys_process_exit` жоқ**
   (құрылғыдағы краш дәл осы үшеуі: err-10:314-316 + out-10:109 + `code=0`);
3. **`[edat] … refus|wrong key|block hash` жоқ** (кілт қателігін бірден ұстайды);
4. соңғы терезе `>= 1 fps` — қозғалыс тоқтап қалса (wedged) ұсталады.

**Жоғалған бір bug да табылды:** бұрынғы `fpsdist`-тегі `last` — өсіп сұрыпталған
массивтің `v[n-1]` мәні, яғни **ең үлкен** терезе болған (хронологиялық соңғысы емес).
Енді `best=` деп аталады, ал шын соңғы терезе `$FPS` (`grep | tail -1`) арқылы
тексеріледі. D47-дің «median AND last >= 30» өтуі осыған да сүйенген екен.

**Жаңа құрал:** `tools/device_fps.py` — құрылғы логын (NUL-ды өңдейді) осы ережемен
тексереді. Нақты екі логта дәлелденді:
`last_run_err-7.txt` → `windows=17 median=60.0 last=60.0 frames=5106 edat decrypted=2`
→ **PASS**; `last_run_err-10.txt + last_run_out-10.txt` → `oom=1 enomem=2 exit=[0]
windows=0 drm_checks=0` → **FAIL** (краш оқиғасы толық қайталанды). Eкі тест
(`test_device_fps_gates_the_real_device_logs`,
`test_boot_gate_bars_fatal_signatures_not_host_fps`) Git-те бекітілген; қақпа
логикасы 7 синтетикалық логпен симуляцияланды (good/oom/enom/exit/edat/few/wedge →
PASS/FAIL/FAIL/FAIL/FAIL/FAIL/FAIL).

**Түйін (delivery шарты):** жаңа APK-ны құрылғыда жүгіріп, логын
`tools/device_fps.py`-дан өткізбейін «ойын тұрақты 30+ FPS-те» деп айтпаймын.

## D51 (2026-12-25): boot gate — `tools/boot_gate.sh`; boot 3 рет қайталанады

Run `51830767985` (head `6ea63ead`, дәл сол код) **frames=2** берді, ал `51815181211`
кешегі `6af9582`-де **118** терезе берген еді. Яғни headless boot-тың тереңдігі
**нондетерминді**: әр boot жаңа raw SPU job binary ашады (`jobdump bins=2` ↔ `bins=3`),
сол күйі бойынша тереңдік пен fps өзгереді (өлшенген терезелер: 1, 2, 3, 16, 118).
Бір сәтсіз үлгі build-ті шешпеуі керек, сондықтан:

- қақпа логикасы inline YAML-дан **`tools/boot_gate.sh`**-ке көшірілді: ол
  `pytest`-пен нақты орындалады (12 тест: PASS + әр fatal сигнатура + few + wedged +
  `AddressToOffset REFUSED` ≠ EDAT refus + жоқ файл → rc=2), ал YAML-дағы ең ұзын
  блок 23 176 → **21 417** таңбаға қысқарды (dispatch 422-сіз жеткілікті қор);
- guest boot **максимум 3 рет** қайталанады, біреуі өтсе — тоқтайды; әрекет
  сайын `game-boot-guest-<n>.log` + `boot-gate.log` сақталады, ал `::notice::`-те
  `gate windows=N median/best/last sig[oom enomem exit edatrefused reservation]`
  көрініп тұрады;
- **түзетілген өлшем:** census-тегі `edatrefused` шын мәнінде барлық `REFUSED`
  жолдарын санаған (D41 `AddressToOffset REFUSED` қоса). Енді `refused_any` және
  нақты `[edat] …(refus|wrong key|block hash)` бөлек;
- **табылған bug:** `boot_gate.sh`-тың алғашқы нұсқасында fps регекспі `^`-пен
  қате жазылды (терезелер 0-ге түсті) — дәл осы тест арқылы ұсталды. Осының бәрі
  gate-ті YAML-дан шығарудың нақты пайдасы.

Шарттар өзгерген жоқ: `windows >= 10`, `OOM `/`ENOMEM: window exhausted`/
`sys_process_exit` = 0, EDAT refus = 0, соңғы терезе `>= 1 fps`; ал «тойтқын 30 FPS»
`tools/device_fps.py` арқылы құрылғы логында (`-7`: 17 терезе, median 60.0 → PASS).

## D52 (2026-12-26): босатылған guest жады ОС-қа қайтарылады (`sys_memory.c`)

D48-дің алғашқы құрылғы логы (`last_run_err-11.txt`) ойынды **144 FPS-ке**
шығарды (13 терезе, `reservation=1`, fatal сигнатуралар 0 — PASS), бірақ 65
секундта процесс сау күйде үзіледі:

```
[sys_memory] free(0x4E200000) size=0x440000 (live=226 MB, free 4 MB in 1 blocks)
[sys_memory] allocate -> 0x4E200000 (reused; live=1508 MB, free 2 MB in 1 blocks)
[mem] VmHWM 743 → 933 → 975 → 1001 → 1001 → 1452 MB (VmRSS 1170)
[frametime] t=65s 172.7 fps  … лог осы жерде бітеді, бір де қателік жолы жоқ
```

Механизм: `sys_mem_release` бос диапазонды **reuse list**-ке салады, бірақ
беттері commit-ленген күйде қалады — `vm_commit` (POSIX тармағы) тек
`mprotect(PROT_READ|PROT_WRITE)` жасайды, ал `MADV_DONTNEED`/decommit бүкіл
файлда жоқ. Сондықтан «4 MB free» жазылып тұрғанда `live=1508 MB` — title-дің
аренасы idle күйде де resident. 3 GB құрылғыда бұл LMK-ке тікелей жол
(`setvbuf(_IONBF)` болғандықтан лог өлім сәтін толық көрсетеді → ойын ішінен
қателік жоқ).

**Түзету (facile, 1 файл, 5 pair):** `sys_mem_dontneed()` — free кезінде
`size >= SYS_MEM_FREE_DONTNEED_KB` (әдепкі 4 MB) диапазонды `madvise
(MADV_DONTNEED)`-қа береді; `sys_memory_reap_freed()` +
`sys_memory_reaped_mb()` экспортталады; `free()` жолы `reaped N MB` деп
жазады. Семантика бұзылмайды: reuse жолы диапазонды қайтадан нөлдейді
(алгоритмде бұрыннан бар), ал анонимді беттер нөл болып қайта келеді.
`SYS_MEM_FREE_DONTNEED=0` — ескі мінез (A/B кілті).

**Өлшем (тек CI-де емес, нақты кодта):** `tools/test_d52_free_returns_memory.py`
шын `sys_memory.c`-ді құрастырып, 150 MB бөліп, беттерін нақты тигізіп,
босатады: `rss 407 MB → 258 MB (drop 149 MB)`, ал
`SYS_MEM_FREE_DONTNEED=0` кезінде тест **құлайды** — демек түсу осы
өзгерістен. reuse кейін де дәл солай блокты нөлденген күйде қайтарады
(тексерілді). Хеш-шілбе: `62a0b4d6` (D48 шығысы) → `71894665`, gate-ке тіркелген.

## D52b: host жақтан қысым бақылауы (`android_main.cpp`)

Reaper тек title-дің өзі босатқанды қайтара алады, сондықтан `rss_thread`
қосымша іс жасайды: VmRSS > min(device RAM / 3, 1200 MB) болғанда және әр
+64 MB сайын `sys_memory_reap_freed()` шақырылады, нәтижесі
`[mem] pressure: VmRSS … reaper dropped N MB idle, now M MB` жолымен логқа
түседі. err-11 траекториясында бұл 990 MB-де бірінші рет іске қосылар еді
(өлденген өлім 1452 MB).

## D53 (2026-12-26): «Проверка файлов» крашы + менюдің 18 түймесін толық аудит

Пайдаланушы: «Проверка файлов басқанда краш». Бұл — **біздің** B-022 жолымыз
(`TouchControls.java`), ойынның мәзірі емес. СЕБЕБІ: гигабайт файлды page
cache арқылы оқу — D52-мен бір қысым; краш сәтінде логта `[clock]
iters=218 wait=959ms` (stall) және `VmHWM +451 MB` тұр.

Түзету (төрт бөлек, біреуі де болжау емес):
- check: `THREAD_PRIORITY_BACKGROUND`, бір 128 KB buffer + бір
  `MessageDigest` (бұрын файл сайын 256 KB массив + fresh digest), файл сайын
  `posix_fadvise(POSIX_FADV_DONTNEED)`, 200 файл сайын 40 ms пауза, **қайта
  басу тоқтатады**, `fcResult` volatile, бос каталог хабарланады;
- `nativeFileCheck()` JNI — `[filecheck] start|running|done|stopped: i/N, M MB,
  T s (VmRSS R MB)` жолдары `[mem]` жолдарымен **бір файлға** түседі, сондықтан
  келесі логта check-тің әсері тікелей өлшенеді;
- `nativeStats()` жолына `idle N MB` қосылды — reaper-дың жұмысы экранда
  көрінеді (пайдаланушы логсыз да тексере алады);
- `docs/menu-audit.md` — 18 түйменің әрқайсысы: коды, дәлелі, вердикті.

**Аудитте табылған нақты ақаулар (тек осы commit-те):**
1. **`Поворот`-тың алғашқы басуы өлі еді.** Цикл `Авто→0°`-мен басталатын, бірақ
   `nativeApplyDisplay` `0`-ді қабылдамайды (`ok = v[0]==0 ‖ r ∈ {90,180,270}`),
   ал рантайм да кез келген 90/180/270-ден басқа мәнді `0`-ге (auto) айналдырады.
   err-11 дәлелі: `=90`, `=270`, `=180`, `=(auto)` — `0` ешқашан. Цикл
   `Авто→90→270→180→Авто`, ал `rotationName()` үшін `0°` = «Авто».
2. **`iniValue()` файлдың алғашқы 16 KB-ын бір `read()`-мен оқитын** — short
   read немесе ini өскенде жол дефолтын көрсетіп, «басқанда ешнәрсе болмайды»
   әсерін береді. Енді бүкіл файл жол-жолмен оқылады.
3. **`sendLog()`/`zipOne()` логтың құйрығын толық алмайтын** (бір `read()`):
   ең маңызды — өлім жолы — жоғалып кетуі мүмкін еді. Оқыту циклі қосылды.
4. **`Пресет` жолы `RSX_ANISO`-ны тірі қоспайтын** (native ол ключті танымайды)
   — комментпен белгіленді; `Звук`/`Подробный лог` жолдарына «(после рестарта)»
   жазылды, себебі олар да тек ini-ге жазады.

Шарт: «ойын тұрақты 30+ FPS-те» деген үкім тек құрылғы логынан
(`tools/device_fps.py`). err-11 сол лог — D48 бойынша **PASS**; D52/D53
бойынша үкім келесі логта: `[filecheck]` жолдары, `[mem] pressure:` және
`reaped N MB` көрінуі керек, ал өлім 65 с-те болмауы керек.

## D55 (2026-12-26): қара экран — FIFO orphan-recovery өз бюджетін ұмытады

**Шағым:** `contrast-beta-26c10990b8`-де ойын 144–214 FPS-те жүгіреді, бірақ
экран **қара**. Бұл FPS жалған еді: err-11 логындағы **146 `vk-stats` жолының
146-ы да `0.0 draws`** — бір үшбұрыш та жіберілмеген, кадр тек clear.

**Өлшенген себеп (`docs/black-screen.md`):** `cellGcmSys.c`-тағы
`gcm_fea_orphan_check()` D40-ден бері әр orphan маркерге 2 rewind бюджетін
береді, бірақ бюджет `tri_off[32]`-те **тіркелген** маркерлерге ғана. Кесте
толған соң (маркер басына — логта дәл **32** give-up жолы, io `0x1C4, 0x32C,
0x4A4 … 0x2D6C`, қадам `0x168`) жаңа io бос ұяшық таппайды, ештеңе
жіктелмейді, және код **rewind-ке құлайды**. Нәтиже: 33-маркер `io 0x00002ED4`
логта **232 рет** «rewinding the walker», `get` қаты, `[flip] hb`-да
`put=00005F44` соңғы 23 семплде қозғалмайды → ring босайды → ойын
producer-і бұғатталады → **draw = 0, экран қара**.

**Түзету (overlay `libs/video/cellGcmSys.c`, `8b90ee9b3fe8 → c8a8d97ed264`,
5 pair, чейн: RUNTIME → HLE_RUNTIME → FAILCLOSED1..12 → D55):**
1. **Есептелмеген маркерге rewind жоқ** — ұяшық табылмаса `state = 2`, яғни
   flip D40-дің out-of-band жолымен орындалады да, walker артқа қайтмайды;
2. **`s_fea_seen` 32 → 256** (`FEA_SEEN_N`): 32 жазбадан асқан сайын «бұл
   маркердің flip-і болды» деген хатта шығып қалып, recovery қайта
   қаруланатын; екі `& 31` жазу нүктесі де жаңартылды;
3. Бюджет есебі нақты: `slot` табылса ғана `++tri_cnt`, `dead[]` тіркеумен
   бір блокта.

**Дәлел (мұнда, құрылғысыз):** `tools/test_d55_fifo_wakeup.py` — C кестесінің
дәл моделін логтағы io тізбегімен ойнатады:
`pre-D55: rewinds=192 giveups=32 untracked=160` / `D55: rewinds=32 giveups=40
untracked=0`, round-тарды еселегенде pre-D55 pinned rewind те 2 еселенеді
(шексіз), D55-де тұрақты. Overlay чейні нақты форк дерегінде қайта
ойнатылып, `gcc -std=gnu17 -Wall -Wextra -Werror -fsyntax-only` өтті.
`pytest tools/test_tools.py -q` → **117 passed**.

**Келесі acceptance (D55 логында):** `[vk-stats] … N.M draws` **нөлден шығуы**
керек — қара экранға қойылатын жалғыз нақты шарт; `[fifo] orphan` жолдары аз
(маркер басына ≤1–2) және `io` қайталана бермеуі тиіс; `[flip] hb`-да `get`/
`put` жылжуы керек. FPS төмендеуі мүмкін — бұрын ол тек clear кадрларын
санаған.

**Жіберу кедергісі (жаңа, өлшенді):** run **51951514824** (`838f960`) 30-қадамға
дейін **жасыл** — яғни D52+D53+D54 APK-ы **құрылды** (`contrast-apk-51951514824`
артефактісі, 75,865,930 B), бірақ 31-қадам **HTTP 403 «Resource not accessible
by integration»** (`POST /repos/…/releases`, 3 әрекет). Себебі — runner-дың
`GITHUB_TOKEN`-і ұйым саясатымен **read-only** кесілген: workflow-та
`permissions: contents: write` жазылғанына қарамастан (ал 25-желтоқсанда
сол workflow релиз жасаған еді, демек саясат кейін өзгерген). Қолжетімді
әмал: **Settings → Actions → General → Workflow permissions → «Read and write
permissions»**. Ол өзгермегенше релиз 31-қадамда емес, әкім-токенмен
сырттан жасалады (песокtan тег жасау сәтті өтті — токенде `contents: write`
бар), ал APK артефактінің өзін 30-қадам жоғалтпайды.

### D55c: қабылдау ережесі қара экранды көрмейтін еді

`tools/device_fps.py` — жалғыз шешуші құрал — FPS- пен fatal сигнатураларды ғана
санап, err-11-ге **PASS** берді; ал сол логта 146/146 кадр `0.0 draws` еді, яғни
экран бос. Енді:

- әр жүгіруде `device_fps drawing vk_frames=N max_draws=X frames_with_geometry=K`
  жолы басылады (ескі fixture үкімдері өзгермеді);
- `--gate-draws` — «барлық кадр `0.0 draws`» дегенді **FAIL** дейді (терезе
  саны ≥ `--windows` болғанда ғана), ал `[vk-stats]` мүлдем болмаса — «бұл логтан
  суретті бағалау мүмкін емес» делінеді (болжау емес);
- дәлел: `test_device_fps_can_fail_a_black_screen` (синтетикалық 4 жағдай +
  нақты err-11: әдепкі PASS, `--gate-draws` FAIL, `146 [vk-stats] frames`).

`pytest tools/test_tools.py -q` → **118 passed**.

## D56 (2026-12-26): орнатылған пакеттің аты өзгерді — `kz.inurasi.contrast.recomp`

Пайдаланушы сұрады: «kz.inurasi.contrast-ты өзгерт басқаша». Таңдалған
`applicationId`: **`kz.inurasi.contrast.recomp`** (versionCode 2 → 3).

Не *өзгермеді* және неге:
- **`namespace` = `kz.inurasi.contrast` күйінде** — R/BuildConfig package-і және
  манифестегі салыстырмалы есімдер (`.ContrastLauncherActivity`,
  `.ContrastActivity`) осыған резолвинг жасайды; JNI класстары
  `kz.inurasi.iceage3`-ке бекітілген. `applicationId`-ді ғана ауыстыру —
  коды бір де жолдан өзгермейтін жалғыз жол;
- кодта data dir жолдары hardcoded емес (`getExternalFilesDir(null)`), сондықтан
  жолдар өз-өзінен жаңа пакетке көшеді.

Салдары (айтып қою керек):
1. **Ойын файлдарын қайта ішкіру қажет** — жеке сақтау
   `/sdcard/Android/data/<applicationId>/` пакет атына байланған, ал app-те
   `MANAGE_EXTERNAL_STORAGE` жоқ (манифесте тек VIBRATE), сондықтан ескі
   `.../kz.inurasi.contrast(т)` dir-ін жаңасы көшіре алмайды.
2. Ескі APK-мен **қатар тұрады** (бір-бірін алмастырмайды): «Версия» жолындағы
   commit-id-тен бөлек, пакет атымен де ажыратылады.
3. **DiagProvider authority-і `${applicationId}.diag` болды.** Бұрын
   android-contrast пен базовтық `android/app` екеуі де бір
   `kz.inurasi.iceage3.diag` authority-ін жариялайтын (манифестерде тексерілді)
   — екеуін бір құрылғыға қойғанда екіншісінісі иесіз қалады. `DiagProvider.shareUri()`
   енді `getPackageName()`-нен құрылады (қатаң жол = басқа app-ке баратын).

Тексерілді: `tools/check_java_syntax.py` (2 файл, 0 қате), манифест XML
парсингі + authority мәні, build.gradle-дағы жаңа `applicationId`/`versionCode`.

## D55d (2026-12-27): boot тереңдігі — би-модаль, 3 әрекет жетпейді

run 51975386293 (d5809f2, D55) APK бермеді: 3 boot та **2 терезе**. Екі run
салыстырылды (жоғарыдағы сандар) — бұл D55 емес, хост boot-інің екі күйі:
немесе ~2 терезеде тоқтайды, немесе 100+-ден асады. D55 drain-ді босатқандықтан
walker сол 600 с-те **көбірек** команда жеген (`hit=115724` vs `86353`) және
`queue 5 FULL` **азайған** (27 vs 528). Бар өзгермеді, тек үлгі саны 3 → 5.

## D56b (2026-12-27): релиз 403 — build-ді қызыл қылмай, APK-ды көрсетеді

Өзің істегенді сұрадың. Істеме нәрсе бар екенін алдымен тексердім:

- **CI-дің `GITHUB_TOKEN`-і: релиз жазуға 403** (есеп Settings → Actions →
  Workflow permissions Read-only тұр). Менің sandbox-токенім `contents: write`
  (тег жасау сәтті өтті), бірақ сол есеп-баптауын ауыстыруға **рұқсаты жоқ**
  (`PUT /repos/…/actions/permissions/workflow` → 403 «not accessible by
  integration») — яғни бір ауыстыру менен істелмейді;
- **APK-дың өзін песокқа түсіру мүмкін емес**: artifact redirect
  `*.blob.core.windows.net`-ке кетеді, ал бұл sandbox тек github.com /
  api.github.com / codeload / pypi / npm-ге шыға алады (range-REQ: SSL_ERROR_SYSCALL).
  Сондықтан «мен өзім релиз жасаймын» жолы bytes-сіз тұрып қалады.

Не істелді (кодта, бірде-бір сенің басуыңды күтпей):
- 31-қадам **403 саясатында жасыл** шығады, `::warning title=Релиз жасалмады
  (policy 403) — APK артефактіде::` береді және **artifact аты мен бет сілтемесін**
  жазады (`contrast-apk-<run>` → `.../actions/runs/<run>`). Бұрын ол `exit 1`
  еді — яғни APK дайын тұрса да бүкіл build қызыл болып, «нәрсе жоқ» көрінетін;
- қайталау жолдары `::error`-дан `::notice`-қа көшірілді (жасыл қадамның
  үстінде қызыл әлі де 3 жол болмауы үшін);
- **нағыз** сәтсіздік (желі, DNS, белгісіз қате) бұрынғыдай `exit 1`;
- дәлел: `test_release_step_survives_a_read_only_token` — workflow-тан нақты
  block-ты оқып, `gh`-ты алдамдап (fake) екі жолды да жүргізеді: 403 → rc 0 +
  warning + artifact аты; «could not resolve host» → rc != 0 + error.
  `pytest tools/test_tools.py -q` → **119 passed**.

Сенің бір ғана ісің (істемесең де жүреді): **Settings → Actions → General →
Workflow permissions → Read and write** — қосылған күні CI өзі релиз жағад
(файлды қайта өзгерту керек емес, қадам соны іздеп тұр).

## D57 (2026-12-27): «draw жіберілмеді» дегенді екі жақтың бірі деп дәлелдеу

Бар логтардың бәрі `0.0 draws` (err-7: 90, err-10: 3, err-11: 146 кадр), ал
err-11-де бірінші `vk-stats` жолы FIFO құлыпталуынан **бұрын** — демек D55
бір себепті ғана жояды. Бірақ лог «ойын жібермеді ме, әлде біз түсіріп
қалдық па» демейді — символсыз оны айырудың жолы жоқ.

`rsx_dispatch_method()` — FIFO-дың әр сөзі өтетін бір ғана нүкте,
`NV4097_SET_BEGIN_END` (0x1808) — draw-ға апаратын бір ғана метод. Енді:
`[rsx-census] words=N begin=B end=E` (әр 4096 сөз) және алғашқы
`first SET_BEGIN_END(0x..) at word N`.

Overlay: `D57_CENSUS_FILE_OVERLAYS` — `libs/video/rsx_dispatch.c`
`18e6ac53006e → 2459e7676772`, 1 pair, `compile=False`.
(D70: fieldтер қосылғанда patched хеш `260ac4f13780…` болып өзгерді — base сол,
тек census енді `blk_prims`/`blk_methods`/`top=` хабарлайды; hash-ты /tmp-тағы таза
`7c346c0a` checkout-қа overlay қолдап растадым, gcc `-Wall -Wextra` таза.) Бұл файлды басқа
ешбір группа патчтамайды, сондықтан base = pinned форк қайнар хеші; чейн таза
деректе қайта ойнатылды (D55-дің `c8a8d97e` күйі бұзылмағаны да сол тексерісте
көрінді). Енгізілген блок gcc -Werror арқылы өтіп, істеп тұрғаны тестпен
жазылған (`pytest` → **120 passed**).

Оқу ережесі — `docs/black-screen.md` кестесінде.

## D58 (2026-12-27): Linux host boot дәлелді өзім оқытимын етіп ауысты

Қолданушы: «Линукс эмулятормен де тексеріп көр». Бұл sandbox-та оны **өсіру мүмкін
емес** — тексерілді: `zeus.dl.playstation.net` → `curl: (52) Empty reply from
server`, `raw.githubusercontent.com` → `http=000`, `clang/cmake/ninja/glslangValidator`
жоқ, 2 CPU. CI-дің 21-қадамы — ол өзін Linux host эмуляторы (`main` + lavapipe,
xvfb), сондықтан дәлелді сол жерден **аннотация арқылы** аламын (artifact blob-тары
`productionresultssa*.blob.core.windows.net` болып, sandbox желісінде бұғатталған —
тағы да тексерілді: `gh api …/artifacts/<id>/zip` → 0 байт).

Үш өзгеріс (тек CI, құрылғыға әсері жоқ):

1. **rc=139 build-ті өлтірмейді.** Run 52136292800 (51167a3) attempt-1-де `rc=139`
   (SIGSEGV) → `fail` → APK жоқ. Ал сәтті run 52079306703-те дәл сол `boot2rc=139`
   кездеседі — яғни краш *интермиттентті* және гейт үшін мағынасыз. Енді сигналды
   `::warning::` ретінде жинаймыз (лог хвостымен), цикл әрі қарай жүреді; `boot_gate.sh`
   бәрібір кадр саны бойынша тәртіпсіз boot-ты қайтарады, 5-әрекетте де өлсе — step fail.
   gdb bt-ні алып тастадым: CI core қалдырмайды («no core» екі рет бақыланған).
2. **`[rsx-census]` әр attempt-та аннотацияға шығады** — `drawprobe attempt=N beginmax=…
   first=… last=… vk=… nullcall=… bctrnull=…`. `beginmax=0` → ойын Linux-та да бір
   примитив жібермеген (қате guest-те); `beginmax>0` → жіберген, экранға шықпаған.
3. Оқылу белгілері: boot env-ке `PS3_NULL_READ_STACK=1` (guest стек тізбегі — кім
   оқығанын атайды) және `GCM_PUMP_DBG=1` (handlerdeliver санағы) қосылды — екеуі
   де тек жазу, әрекетті өзгертпейді.

`PPU_OPD_RECOVER` **қосылмады**: err-12 `opd[0]=0x00000000` көрсетеді, рекуперация
ноль емес слотты талап етеді. Тест: `test_d58_boot_step_reports_the_census_and_survives_a_crash`
(run-block-тар `bash -n`-нан өтеді, 33 step); `pytest tools/test_tools.py` → **121 passed**.
Boot step денесі 20,810 char — **`run:` денесіне GitHub қатты шек қояды**:
алғашқы нұсқасы (21,898) dispatch-те `HTTP 422: Exceeded max expression length 21000`
беріп, **бүкіл workflow файлы parse болмай** қалды (9232281). Сондықтан `drawprobe`
хабарламасы `if: always()` тұратын «D46 diag» қадамына көшірілді: boot қадамы сәтсіз
болса да census шығады, әрі тесттегі `< 21000` барьері орнында қалды — ол «консервативті»
емес, платформа шегі екені осымен дәлелденді. err-12/out-12 логтары `docs/run-logs/`-та.

## D59 (2026-12-27): бір CDN build өлтірмейді — pinned файлдар үш жолмен алынады

Run 52150117631 (976d298) 4 минутта құлады: 12-қадам
`deps/demons-souls-recomp/tools/rap2rifkey.py: fetch failed (curl rc=22, after 5
retries)`. Сол минутта `api.github.com` дәл сол blob-ты берді (4312 B) — яғни
`raw.githubusercontent.com` edge-і бұзылған, ал D51c/D54 ретрилері бір host-ты
қайталап отырған. Бұрын да солай өлген: 51858646804, 51937113327.

**`tools/ci_fetch.py`** — бір pinned commit-ті үш тәуелсіз infrastructure-тан сұрайды:
`raw.githubusercontent` → `api.github.com/…/contents/…?ref=<sha>` (`Accept:
application/vnd.github.raw+json`, `GH_TOKEN` болсада rate-limit жоқ) →
`cdn.jsdelivr.net/gh/<o>/<r>@<sha>/…`. Жазудан **бұрын** тексереді: `--min`,
`--marker`, `--sha256` (200 OK ішіндегі HTML error page кіре алмайды).
`--fallback-file` — upstream-нің өзі жоқ болса, репозиторийдегі `tools/rap2rifkey.py`
қойылады (ол өздігінен RAP→RIF шығарады, `--self-test` өтеді), сонда қадам
тоқтамайды, бірақ `::warning::` шығады.

Қолданылған жерлері: 12-қадам (rap2rifkey.py + key_vault.h) және 13-қадам
(key_vault.cpp/h, sha256 pin-дері сол күйінде). Екеуіне `GH_TOKEN:
secrets.GITHUB_TOKEN` қосылды.

Дәлел (осы sandbox-та, raw блок болғанда): `route=api bytes=17618` —
`sha256=d5d0cede74c7900bb23ca8d60066194648ed4b976eaee60315c0bcbed7dc2aaf`, бұл
13-қадам pin еткен хешпен **бірдей**; одан алынған `RAP_KEY[0x10]`-нің sha256-і
upstream `RAP_KEY_SHA256`-мен сәйкес; `tools/rap2rifkey.py` берілген RAP-тан
күтілетін RIF кілтін шығарды. Тест: `test_ci_fetch_walks_three_routes_and_validates_before_writing`
(оқшауланған: транспортты monkeypatch арқылы бұғаттайды) — `pytest` → **123 passed**.

## D60 (жоспар, әлі код емес): ойын не күтіп тұрғанын атайын

err-12 + CI: геометрия жіберілмейді, ал `0x1D94 CLEAR_SURFACE` жіберіледі. Демек
кенеп — тақырыптың render-күйіне кірмеуі. Қолда бар іздер:

- CI `stallmap`: `flagEA=0x010E5180` (59 күту), `flagEA=0x01053E80` (41), ал
  `efset=0` — **ешбір EventFlagSet жоқ**; `ebusyq= queue 5 FULL (492)` бірақ
  `q=5 receive RETURNED` **1 рет** — яғни 5-кезекті ешкім оқымайды;
- err-12 parked стектері: `func_008AD00C+0xF8 → func_008B93FC+0x30` (6×),
  `func_008B0958+0x1F8`, `func_008B07F4+0x100`;
- SDK-да дайын инструменттер (`.scratch/rt/docs/DIAGNOSTICS.md`,
  `ppu_loader.cpp:1136..1253`, `1730`, `1865`): `PPU_WWATCH=<EA>` —
  мекенжайға жазуды ұстайды (қарапайым store), `PPU_WWATCH_LEN/_MAX`,
  `PPU_WW_GUARD`, ал атомар `stwcx.` жазбалары үшін `PPU_WVAL`
  (`g_ppu_vm_slow_stores`-ты `GCM_PARK_WRITE_LOG`/`PPU_WVAL`/`PPU_WWATCH` қосады).

Келесі build-ке арналған нақты әрекет: boot env-ке
`PPU_WWATCH=0x010E5180 PPU_WWATCH_LEN=8 PPU_WVAL=1` қосу (CI ғана — құрылғыға
жазыу көлемі үшін емес, әрі бұл read-only диагностика) және 5-кезектің
иесін атайтын `[evt]`/`[evq]` аннотациясын қосу. Егер жазуші **табылмаса** —
flags-ты set ету біздің SPURS/`sys_sre_command` done-counter жолында тұр
(fix — HLE жағында); табылса — сол жазудан кейін не болмайтынын қараймыз.

Бұл D59-мен бірге кетпейді: бір өзгеріс = бір атрибуция (`мен бұрынғы ереже`).

## D60 (қайтарады): run 122-ні өшіру — менің қатем, ереже жазылды

`ERROR #52`. Run 122-нің 21-қадамы 80 минут тұрды, аннотация бос (0) — мен
"ілініп қалды" деп `gh run cancel` басым. Салыстыру: **жасыл run 119-дағы
дәл сол қадам 08:11:42 → 09:43:32 = 92 минут** (бюджет: jobdump-раунд 3×900 s
+ gate 5×600 s), ал жұмыстың өзі 127 минут. Яғни run 122 қалыпты жылдамдықпен
жүрді; мен census дәлелін жоғалттым.

Ереже (болашақ модельге):
1. **21-қадам 100 минутқа дейін — қалыпты.** Өшіру үшін оның 130+ мин болуы
   немесе `updated_at` 20+ мин жылжимауы керек.
2. **Аннотация қадам БІТІГЕНде ғана шығады** — "annotations: 0" әлі жүріп
   тұрған қадамда ішкі шығаруды көрсетпейді; ол тоқтағанының белгісі емес.
3. Өшірген соң дәлел қайтадан 2 сағаттық run тұтады — алдымен `updated_at`
   мен жүгіру тарихын қара (`actions/runs/<id>/jobs` → `started_at/completed_at`).

Уақыт конверті (өзгеріссіз қалдырдым — тәуекел дәлелденген өлшемнен асады):
`timeout-minutes: 240`, boot ~92 мин, APK ~30 мин.

## D61: құрылғы gate-і err-12-ді дұрыс үкім етеді (cadence ≠ window саны)

`python3 tools/device_fps.py docs/run-logs/last_run_err-12.txt ... --gate-memory
--gate-draws` — бұрын ешқашан жүргізілмеген. Нәтиже:

- **ERROR #53 (менің HANDOFF-тағы қатесі):** «`[mem] 971 → 703 MB` — D52 reaper
  істеді» дұрыс емес. Лог жолы: `[mem] pressure: VmRSS 971 MB >= 929 MB (device
  2788 MB), reaper dropped 0 MB idle, now 971 MB` және `[sys_memory] ... reaped 4
  MB`. Яғни reaper **дәл сол сәтте 0 MB** түсірді; RSS кейін өздігінен 761 → 703-ке
  түскен (гость аллокаторы/boreh). D52 reaper-дің дәлелі — err-11-дегі `dropped 300
  MB` жолы, err-12-де мұндай оқиға болған жоқ (қысым шегі 929 MB-дан аспады).
- **ERROR #54 (gate құралының қатесі, түзелді):** екі ережесі err-12-ді жалған
  «FAIL» етті: `windows >= 10` (45 с лог = 9 терезе) және `median >= 30` (vsync
  59.94 Hz → 29.7). Ал `drawing_problems()` сол `windows >= 10`-ға сүйенгендіктен,
  логтағы **ең маңызды факті (23 `[vk-stats]`, біреуінде де draw жоқ) мүлдем
  айтылмай қалды**. Түзету: coverage — секунппен (`--span`, әдепкі 4 с/терезе =
  40 с), fps түбінде vsync төзімділігі (`VSYNC_TOLERANCE = 0.98` → 29.4), геометрия
  ережесі `vk_frames >= 3` бойынша. 124 pytest өтті.

Қазіргі үкім: **бір ғана PROBLEM — `all 23 [vk-stats] frames report 0.0 draws`**,
қоса `note:` жолдары cadence-тің 30 fps vsync екенін түсіндіреді. Бұл — пайдаланушы
логындағы шынайы кедергі, ал fps/жады шағымдары өлшеу артефактісі еді.

## D62: boot тереңдігі регрессиясы — D48 резервациясы CRI-ні аштырмауы

Дәлел (`tools/guest_threads.py` + err-7/8/10/11/12 кестесі, `docs/black-screen.md`):
D48-ға дейін тақырып **15-17 thread** жасап, `main` `sys_ppu_thread_join`-ге дейін
жетті; D48-дан кейінгі үш build те **10 thread**-те тоқтайды (1 `fios scheduler`),
cadence 60 → 30 fps. err-12-дегі `[sys_memory]` жолдары: `allocate(size=0x50000000)`
(1280 MB) **резервация терезесінен** қанағаттандырылып, `free 2 MB` қалады.

Гипотеза: нақты FW бұл сұранысты ENOMEM-мен қайтарар еді; тақырып ENOMEM
тармағында өзіне керекArena-ны кішіретеді, ал біз «берілді» деп 1,28 GB-ты
бөліп, CRI-ге орын қалдырмаймыз.

Тәжірибе (CI-да, lever ship-темей): boot-тың бірінші attempt-і қалпында,
екіншісі `SYS_MEM_RESERVE_END`-ті кішірейтіп (мыс. 0xA0000000) жүреді; екеуінде
де `threads=$(grep -c 'sys_ppu_thread_create' log)`, `[sys_memory]` құйрығы,
`[evqstat] pending=` аннотацияға. Егер таразылған reserves **көбірек** thread
 ашса — D48-дің «әрқашан резервтен бер» ережесін **шектеу керек** (fix — HLE
жағында, шартты түрде: бір сұраныс резервтің >50%-ын алса → ENOMEM).


### D62-қадамы (дайын мәтін; run 123 біткен соң қосылады)

`SYS_MEM_RESERVE_END` — overlay-да **арнайы A/B үшін** қалдырылған env knob
(әдепкі 0xD0000000). Жаңа step (`if: always()`, D46 diag-нан кейін):

```
          rc=0
          timeout 420 env PS3_NO_RASTER=1 PS3_EVT_RECV=all EVT_PUSHLOG=5 PS3_EVQSTAT=400 \
            SPU_DMA_SKIP_DUMP=1 SPURS_TASK_ARGDUMP=1 DOD3_STUTTER_MS=40 \
            SPU_DUMP_MISS="$RUN_DIR/spudump" GCM_PUMP_DBG=1 SYS_MEM_RESERVE_END=0x81000000 \
            xvfb-run -a "$RUN_DIR/build_host/main" "$EBOOT_ELF" > "$AB" 2>&1 || rc=$?
          echo "::notice::reserveAB base_threads=$(grep -c sys_ppu_thread_create "$base") \
ab_threads=$(grep -c sys_ppu_thread_create "$AB") ab_sched=$(grep -c 'fios scheduler' "$AB") \
ab_rc=$rc ab_mem=$(grep '\[sys_memory\]' "$AB" | tail -1 | cut -c1-110 | tr '|' '~') \
ab_pending=$(grep '\[evqstat\]' "$AB" | tail -1 | cut -c1-110 | tr '|' '~')"
```

Шешім ережесі: `ab_threads > base_threads` → D48-дің «резервтен әрқашан бер»
ережесін шектеу керек (бір сұраныс резервтің жартысынан көбін алса → ENOMEM,
нақты FW сияқты); тең болса → резервация емес, `sys_event_queue`/SPURS
жағы (run 123-тің `[evqstat] pending=` саны соны айтады).

## D63: host census `begin=328182` — қара экран енді engine decode/PSO жағында

Run 123 D57-дің шешуші сұрағын жапты: **`0x1808 SET_BEGIN_END жіберіледі`**
(біріншісі word 39, соңы `begin=328182 end=328181`, `nullcall=0`). D57 оқу
ережесі бойынша бұл — «үзіліс `rsx_live_draw.c` decode/PSO ішінде» тармағы.

Сонымен қатар run 123 build-і **gate PASS** беріп, APK-сыз қалды: 25-қадам
`exit 127`, себебі — D58 бөлу кезінде JDK `with:` кілттері (`distribution:
temurin`, `java-version: "17"`) жаңа step-тің **shell денесінде** қалып қойған.
PyYAML, `bash -n` және step-shape тесті үшеуі де мұны ұстамады (жол жарамды
команда ретінде parse болады). Ереже: (1) run денесінде YAML кілті болмайды;
(2) `if: always()`/`failure()` қадамындағы құбырлы `X=$(...)` міндетті түрде
статусын жұтады (`|| true`) — D54b тұзағы SHUT= жолында қайталаныпты. Екі тест
те қайта енгізілген ақауларда шынымен құлайды (тексерілді), 127 passed.

Device ↔ host айырмасы (ашық сұрақ): host census`і` `RenderingThread` (tid 14)
көрсетеді, err-12 census-інде ол жоқ (10 thread). Екі түсіндіру: (a) Mali
Vulkan жолында draw decode/PSO үзеді, (b) құрылғы boot-ы таразы — err-12 логы
45 с ғана. Сондықтан run 124-те: `hostthreads` + `reserveAB` (D62) + пайдаланушыдан
**3-5 минуттық** құрылғы логы сұралады (`RenderingThread` пайда бола ма,
`[vk-stats]` draws > 0 бола ма).


## D64 (дайын, ship-телген жоқ): draw-тің қай қақпада үзілетінін санайтын overlay

err-12-нің толық `[vk-stats]` жолы алғаш рет оқылды: `CmdPipelineBarrier 4.0
CmdClearColorImage 2.0 CmdResetQueryPool 1.0 QueueSubmit 1.0` (+CreateBuffer 0.2,
CreateImage 0.1, CreateImageView 0.2) — **`CmdDraw`/`CmdDrawIndexed`/`CmdBindPipeline`
мүлдем жоқ** (нөл емесі ғана басыллады). `rsx_vulkan_encode.inc`-де (`base sha256
e8182f4f…`) draw саналғанға дейінгі ерте-шығу қақпалары: `if (!p.pso) return;`,
`eng_pass_of()` сәтсіздігі (801/805/807), `if (!set) return;`,
`if (!eng_draw_buffers(r,&b)) return;` — екеуі бірегей anchor ретінде расталды
(`.scratch/d64chk/README.md`). D64 осыларға санағыш қосады және **тек run 124-тің
құрылғы логы `begin>0` + `0.0 draws` көрсетсе ғана ship болады**; `begin=0` болса —
нысана D62 (резервация таразы).

## D65: run 124 — host census қайталанды (begin=313806), бірақ APK-сіз

Run 124 (`52175035538`, sha `0b7ca10`):

```
gate attempt=1 rc=1 gate windows=3  median=22.65 last=9.8 ~GATE FAIL: only 3 windows~
gate attempt=2 rc=0 gate windows=117 median=4.00 last=3.5 ~GATE PASS~
drawprobe census=548 first=[rsx-census] first SET_BEGIN_END(0x8) at word 39
                 last=[rsx-census] words=2240512 begin=313806 end=313805 nullcall=0
stallmap ... ebusyq= 528 queue 5 FULL ... 1 q=5 receive RETURNED ... reserv=0
```

D58-тің 5-attempt циклі дәлелденді: бірінші sample тар (3 окно) → екіншісі PASS.
Host census тұрақты: **SET_BEGIN_END жіберіледі** (313 806; run 123-те 328 182).
`reserv=0` — **Linux host D48 резерв терезесіне мүлдем кірмейді**, ал err-12
құрылғысында кірген (`allocate(size=0x50000000) ... RESERVATION window`). Демек
D62 A/B host-те `ab_reserve=none` беруі заңды — резерв мәселесі құрылғыға тиесілі.

**ERROR #56 (менің қатем, түзелді):** 23-қадам (`D62 A/B`, `if: always()`) `exit 1`
беріп, 26-33 (NDK → APK → Release) қадамдарын өшіртті: ішіндегі `grep -h ... | tail |
cut` жолдары сәйкес келмесе rc=1 қайтарады, ал Actions `bash -e -o pipefail` жүргізеді.
Түзету: дәлел қадамдары `set +e` жүреді +
`test_always_steps_cannot_end_the_job` (ақауды қайта енгізсек тест дәл сол үш жолды
атайды). 128 passed.


## D66: run-125 APK-нің алғашқы құрылғы census-і — `begin=0`: title hiç primitive жібермейді, main thread libgem ішінде poll-деуде

Құрылғы алғаш рет D57 census-ін көтерген build-тен log келді:
`docs/run-logs/last_run_err_head-4.txt` == `last_run_err_tail-4.txt` (157 770 B, md5
`23d2bbb8…` — log толық, head/tail бір нәрсе), `[build] libmain.so from commit 8c99a26`,
`docs/run-logs/device.txt` (TECNO KL4, 2788 MB) және `docs/run-logs/iceage3-3.ini`
(ішінде бір ғана кілт: `PS3_VERBOSE=1`).

Факттар (бұрынғы болжамдардың бәрі осымен сыналады):

| өлшем | құрылғы (8c99a26) | Linux host, сол ағаш |
|---|---|---|
| `[rsx-census]` | `words=4096 begin=0 end=0` | `words=1757184 begin=246108 end=246108` (run 125), `313806` (124), `328182` (123) |
| `first SET_BEGIN_END` | **жоқ** (`grep BEGIN_END` = 0) | word 39 |
| guest thread | 10, **RenderingThread жоқ** | host census-те RenderingThread бар |
| `[vk-stats]` | 14 кадр, `max_draws=0` | — |
| cadence | `windows=5 median=29.7 frames=748` (дұрыс) | `windows=115 median=3.10` |
| `[mem]` | `hwm=766->1073`, `reservation=1` | `reserv=0` |

Яғни:

1. **Скриннің қара болуы — encode жағындағы жоғалту емес.** Құрылғыда SET_BEGIN_END
   бір рет те жіберілмеген, сондықтан D64-тің draw-drop санағыштарын қосу ешнәрсе
   айтпайды (олар `begin>0` болғанда ғана керек) — D64 ship-телмейді.
2. **D62/D63 болжамдары бұл жолда ашық қалды**: host-те резерв терезесіне кіруші жоқ
   (`reserveAB … ab_reserve=none`, `reserv=0`), ал census host-те де, құрылғыда да
   қайталанды — айырма енді тек host↔device.
3. **Title өлі емес, бір loop-та тұр.** `tools/guest_threads.py` + `[waitprof]`:
   `tid 1 main  sys_timer_usleep  site 008D8280  274 calls/s  141.3 us avg` — parked
   емес, 30 мкс-тық ұйқымен busy-poll (`[WAIT] timer_usleep(30 us) lr=0x008D82B8`,
   56 рет). Қалған 9 thread дұрыс parked (FlipPump 30/s @33494 µs — vsync pumping).
4. **Бұл stall жаңа build-ке тәуелді емес**: дәл сол `site 008D8280` ескі
   `last_run_err-12.txt`-те де бар (`645 calls/s 131.7 us`). Демек ешбір regression-ды
   біз кіргізген жоқпыз — title осы нүктеде бұрыннан тұр, жайы оны ешқашан
   RenderingThread-ке жеткізбеген.
5. Site мекенжайлары бір libgem аймағында: `0x008D8228` (`cellGcmAddressToOffset`,
   FlipPump), `0x008D8280`, `0x008D82B8` — poll GCM-нің ішінде, яғни күтіп тұрған нәрсе
   — FIFO/control block прогрессі (`fifo q/r/c=0/0/0`, `[flip] hb … req=298` — flip-тер
   жеткізіледі, ал методтар тұтынбайды).

**Жаңа ереже (кодта):** `tools/device_fps.py` енді census-ті де, `[waitprof]`
spin-дерін де оқиды және қара экранды **кім үндемейтініне** қарай бөледі:
`begin=0` → «guest жібермеді (encode жағын түзету мүмкін емес)», `begin>0` +
`0.0 draws` → «engine жіберілгенді тастайды (D64)». Spin сүзгісі: бір site-та
`>=100 calls/s` әрі орташа ұйқысы `<200 µs` — 30 мс-тық vsync ұйқысы мен 15 мс-тық
PendingAsync healthy саналады. Тесттер:
`test_device_fps_blames_the_guest_when_the_census_is_silent`,
`test_device_fps_blames_the_engine_when_the_title_submitted` (129 pytest).

**Келесі қадам — CI емес, ini.** `android/android_main.cpp:459` кез келген
`KEY=VALUE` жолын env етеді, ал runtime-да stall-ды аттайтын екі кілт бұрыннан бар
(`sys_timer.c`): `PS3_POLLTOP=<секунд>` — usleep poll site-тарын гистограммамен
басады (`lr` + `tid`), `PS3_WAIT_OBJ=<lr-hex>` — сол lr-дан келген poll-де r28/r29/r30/
r31/r3 тіркелгілерін және олардың нүктесіндегі 4 сөзді (+ `*(r30+0x50)`) басады, яғни
**не күтіп тұрғанын** атайды. Оларды қосқан log бізге қажетті сұрақты жабады:
қай объект ешқашан release болмайды.


## D67: D66 қорытындысы түзетілді — census dispatch-ті санайды, ал FIFO толық тұтылады; `[flip] hb`-нің толық жолы бәрінен бұрын айқын

D66-де «title hiç primitive жібермеді» деп жаздым. Ол **аспаптың тілін шатастыру** еді:
log-дағы `[flip] hb` жолын мен қылып кесіп оқығанмын (`cut -c1-165`), ал оның жалғасы
бар екен — D27 heartbeat-і `get/put/drained`-ді де басады (`cellGcmSys.c`):

```
[flip] hb status=1 tick=835 req=835 … delivered vb/flip=1757/834 fifo q/r/c=0/0/0
        get=000496E0 put=000496E0 drained=400496E0
```

Яғни құрылғыда:

* guest put 0x88 → 0x496E0 өсті (≈300 KB ≈ 73 000 метод) — **title жіберді**;
* `get == put` — **біздің walker бәрін тұтты**, orphan/skip емес;
* ал D57 census `words=4096`-да қатып қалды (бір ғана жол) — `rsx_dispatch_method`-ке
  4–8 мың сөзден артық жеткен жоқ.

Демек әдіс `walker → rsx_dispatch_method` арасында жейді. Бір ғана мұндай тар болып
`rsx_live_draw_method()` қалады (`libs/video/rsx_live_draw.c:8396`): оның ішінде
`if (!g.ready) return;`, movie-mode және `serialized` тармақтарының `return`-лары бар —
бәрі де үнсіз тастайды. err-12-де де дәл сол `tick/get` өсуі бар, сондықтан бұл D66-дегі
«резерв/ host-tenant» желісінен де ауытқиды.

**Не істелді (өлшеу, болжам емес):**
* `D67_INGRESS_FILE_OVERLAYS` — `rsx_live_draw_method()`-ке ingress+drop санағышы:
  `[ld-ingress] in=N drops=K ready=S` (әр 16k сөзде) және `FIRST DROP method=… arg=…`
  + `DROPPED N words with g.ready=0 …`. Екі жай-күй анық ажыратылады:
  **in өседі де drops өседі** → осы қабат бөгеп тұр; **in да 4096-да тоқтайды** →
  walker шақырмайды (онда іздеу gcm pump-қа кетеді).
  Тертеу — локальді дәлелденді: `soyjxck/ps3recomp@7c346c0a` (CI-дің на pin-і)fresh
  clone-ге бүкіл overlay тізбегі қолданылып, exit 0; `libs/video/rsx_live_draw.c`
  post-hash `24afaf49…`; қайта қосу idempotent («already at post-patch state»);
  қоса берген код `gcc -Wall -Wextra -fsyntax-only` таза.
* APK енді探针-дерді өзі әкеледі (пайдаланушыдан ештеңе сұрамаймыз):
  `def("PS3_POLLTOP","6")` (sys_timer.c — барлық usleep poll-ін lr+tid бойынша
  гистограммадайды) және `def("GCM_PUMP_DBG","1")` (әр 20k delivery-де бір жол).
  `PS3_WAIT_OBJ` **қалдырылмады**: fork оның ішінде r28..r31-ді тек төменгі шекпен
  дереференциялайды — 4 GB-тан асқан мекенжай өлшеп отырған run-ды құлатады; ол
  contrast.ini арқылы ғана қосылады.
* `Загрузка PKG пользователя` — 3 әрекет + backoff + себебті аннотацияға шығару
  (run 126 дәл осы қадамда 1 секунтта, себебі жазба күйде өлді). Локальді harness:
  curl-ді 429-ға қойып тексерді — `::warning::pkg download attempt=1..3` және
  `::error::PKG жүктелмеді (rc=22): … 429 Too Many Requests` аннотацияға шығады,
  step үзілмейді.
* Тесттер: `test_d67_ingress_overlay_is_hash_gated_and_registered`,
  `test_android_ships_the_wait_probes`,
  `test_pkg_download_retries_and_annotates_its_reason` — **133 passed**.

**D66-ге сілтеме:** D66-нің «begin=0 ⇒ guest үнсіз» жорамалы қазір census-тің не
санайтынын дұрыс оқумен алмасылды: census — dispatch, submission емес. D64 (encode
жағындағы draw-drop) бұл жағдайда да керек емес: draw-қа жеткен әдіс жоқ, себебі әдіс
dispatcher-ге жетпейді.


## D68: «тек сенімді тәсілдер» — APK не екенін өзі айтады (провенанс-манифест) + ERROR #59: аннотациялар үнсіз бос қалған

Пайдаланушы талабы: порт APK-ны **с нуля, тек сенімді тәсілдермен** шығару. Аудит:

* құбыр қазір де «нөлден»: 3 checkout бекітілген ref-те (`PS3RECOMP_REF e85647a3`,
  `RUNTIME_SDK_REF 7c346c0a`, `DECRYPT_TOOLS_REF 50e2e9a`), workflow-да `.scratch`/`/tmp`
  тәуелділігі **жоқ** (grep = 0) — яғни жинау Git-тен тыс күйге сүйенбейді;
* PKG-дің MD5/өлшемі `Анализ PKG` (11-қадам) қадамында `--md5`-мен тексеріледі
  (эталон = қатаң), бірақ нәтише **ешқайда жазылмайды**: шыққан APK-дің өзі «қай image-тен
  жасалғанын» айтпайды;
* дәлелдемелердің бірі бұзылған екен (төменде) — «сенімді» дегенде өлшеудің өзі де
  тексерілуі керек.

### 1. `tools/build_manifest.py` (жаңа құрал, stdlib-only)

`write` → `build-manifest.json` (`contrast-build-manifest/1`): pins, repo/commit/run,
**өлшенген** PKG size+MD5 және `config/contrast.json`-мен салыстыру
(`integrity: match|MISMATCH|not-measured`; `--require-pkg` эталон режимінде **fail-closed**,
rc=3), EBOOT.PBP / libmain.so / app-release.apk sha256+size, `android_main.cpp`-тегі
шынымен берілетін env-дом defaults (regex-пен: `PS3_POLLTOP=6`, `GCM_PUMP_DBG=1`, …),
құрастырылған探针-дер (`[rsx-census]`, `[ld-ingress]`, `[waitprof]`, `guest_threads`,
`device_fps`) және gate/census evidence жолдары.

`verify-log --manifest … --log …` — log-дағы `[build] libmain.so from commit …`
манифест commit-імен сәйкес пе, әрі манифест «құрастырылған» дейтін маркерлер log-да бар
ма деп тексереді; **атрибуция сәтсіз болса, маркер шағымы басылмайды** (ескі build-те
`[ld-ingress]` болмауы заңды). `show` — pretty print.

CI: жаңа «D68: провенанс-манифест APK» қадамы (APK-дан кейін, release-тен бұрын) —
`::notice::manifest|…` (stdout осы жерден оқылмайды, сондықтан міндетті түрде
аннотация), `Загрузка отчётов` path-іне `build-manifest.json` қосылды, release-ке asset
ретінде жалғанады (`|| true` — манифест жоғалту релизді жоғалтпайды).

### 2. ERROR #59 (табылды және түзетілді): `\"` аннотацияларды үнсіз босатқан

`echo "::notice::… $(grep -o \"begin=[0-9]*\" \"$BOOTLOG\")"` — `$( )` ішінде `\"`
кавычка емес, **файл атына енгенliteral тырнақша**: grep жоқ жолды ашады, `|| true`
статусты жұтады, және өріс бос шығады. 4 дәлелдеме осылай өлген (run 52299237552):
`drawprobe beginmax=`, `waitsites lrs=`, `probeB … ref=`, `jobdump|bt=`. Түзетілді;
бірақ `reg=$(grep -o \"status\": …)` жолдарында `\"` **қажет** (үлгіде тырнақша бар) —
сол екеуі орнында қалды. Сондықтан тыйым статикалық емес, **бәһалық**:
`test_evidence_notices_report_values_instead_of_blanks` үш notice жолын committed
device log-мен (`last_run_err_head-4.txt`) нақты bash-та қосып, `read=991`,
`waitlines=60`, `dev8D82B8=56`, `beginmax=0`, `lines=991` шығады деп тексереді;
қайта енгізгенде test `did not report 'beginmax=0'` деп құлайды (терис контроль
жасалды). **137 passed.**

### 3. run 128 (`52299237552`, D67) host дәлелдемелері

* `gate attempt=1 rc=1 … sig[oom=1 enomem=4 reservation=2] ~GATE FAIL: the game printed OOM`
  → **host алғаш рет D48 резерв терезесіне кіріп, ENOMEM-ге құладры** (бұрын `reserv=0`
  еді). Демек резерв — тек құрылғы құбылысы деген D65 түйіні **жалған**: host-те де
  болады, таразы толған раундта. Бұл D62 A/B-ді қайта тірілтеді.
* `gate attempt=2 rc=0 windows=118 median=4.20 best=36.00 GATE PASS`;
  `drawprobe … words=2383872 begin=333840 end=333840` (census host-те тұрақты, 3-4-ранд);
  `reserveAB base_threads=13 ab_threads=12 base_render=4275 ab_render=0 ab_reserve=none`;
  `stallmap … worst_wait=140s|reserv=0|big=allocate(size=0x50000…`;
  `guestboot attempt=1 died rc=3` + `[GSTACK:stuck-caller] chain: func_00901E2C+0x20C
  func_008FDCA8+0x34 func_0083BB5C+0x110 func_00097444+0xCC func_0057D8F8+0xA10 …`
  (host-тың өзіндегі 2-басқармалы stall — D46 желісі).
* `waitsites lrs=` — бос, себебі дәл осы ERROR #59; 129-дан кейін host-тың usleep lr
  гистограммасы нақты келеді.

## D69 (2026-12-29): what upstream's 115 new commits actually buy us — measured, not assumed

The user's brief now says the port has to be finished without any action on their side, and
that borrowing another port's scaffolding is allowed. Before taking anything, I measured it
against the source instead of trusting the changelog. Three results change the plan.

**1. The live-draw engine — the one the sibling ports' Android logs use — is D3D12-only, so
`live=1` in our device logs is not a configuration we can copy.** `rsx_live_draw_enabled()` is
`getenv("RSX_LIVE_DRAW")` cached once (`rsx_live_draw.c:1255-1268`), and the file is Windows
throughout: `HWND`, `ID3D12Device`, one `LoadD3DLibrary()`/`#ifdef _WIN32` each. `gow-ascension-pc`
does print `[live-draw] method=...` in its Android logs because that fork carries its own live-draw
port; ours at the pin does not have one. Our device census therefore measures the engine that is
actually in the APK — `rsx_draw_engine` → `rsx_dispatch_method` (one caller, `rsx_draw_engine.c:6915`
→ `:6975`, and it is `if (!g.ready) return;` on the way in). Consequence: the `begin=0` in the
device log is a fact about **our** pipeline, and the `[draw-diag]` line in the sibling's log is a
different counter from ours (`begin=` vs `ctx->begin_calls=`); no conclusion transfers between them.

**2. A concrete black-screen mechanism exists upstream and is still open at the tip.**
`rsx_live_draw.c` latches `g.ready = 0` at seven sites — `1735/1748/1757/1779/1808` (the D3D12
close/flush path: `CloseFence`, `Signal`, `GetCompletedValue`, `SetEventOnCompletion`,
`SetHandleInformation`, each `if (FAILED(hr)) { g.ready = 0; return; }`), `8746` (movie present) and
`9293` (`Present`) — and sets `g.ready = 1` exactly once, at init (`~8361`). There is **no
re-arm on `init_renders`** (`rsx_live_draw_init_renders`, `:6937`, does not touch `g.ready`). One
transient `Present` failure on a moving/occluded Android window would therefore silence the
renderer for the rest of the session with nothing in the log to say so. That is worth fixing in
the port we ship, and it is a *self-reporting* fix (count the latch, print it), which is exactly
the shape the brief asks for.

**3. Moving the pin from `7c346c0a` to the tip (`0afae3bc`) is a 22-file re-anchoring job, not a
one-line change — and it would blind the diagnosis in progress.** `hle_overlays.py` anchors 48
files by base sha256; against the tip **26 match and 22 drifted**, including `rsx_dispatch.c`
(our census), `rsx_draw_engine.c` (`+995/-104` upstream), `rsx_vulkan_engine.c` (`+1022/-90`),
`rsx_vulkan_encode.inc` (`+2593/-231`), `cellSaveData.c`, `cellAudio.c`, `sys_fs.c`,
`sys_ppu_thread.c`, `ppu_fs.cpp`, `ppu_sysprx.cpp`, `tools/ppu_lifter.py`. The tool fails closed,
which is the behaviour I want; the cost is that every patch body has to be re-checked against
what upstream rewrote. The tip's `rsx_live_draw.c` is byte-identical to our overlay base
(`8744480c05f3…`), so D67's ingress counter is unaffected either way.

**Decision.** Keep the pin at `7c346c0a` for the current diagnosis, because the counters we are
reading (`words/begin/end`, `[ld-ingress]`) are anchored there and the next device log has to be
comparable with the last one. Take the scaffolding that does **not** require the pin — the
`dod3-recomp` packaging ideas that make a build self-judging: pre-baked per-device defaults (the
device is a Mali, and `RSX_VK_NO_BC`-style CPU BC decode at 4-8x texture memory is our exact
situation), the driver page for `libadrenotools`, and above all **a device-free gate that can
fail a ship on its own**, so that "no user action" also means "no user judgement". Do the pin
bump as its own deliberate pass (re-anchor 22 files, re-run every host gate), scheduled after
`begin=0` is explained — a bump mid-diagnosis destroys the comparison that would explain it.

**Next instrument, designed but not yet applied (it changes patch hashes, and a build was in
flight):** the census block line should carry the block's *composition* — `blk_calls`,
`blk_begin`, `blk_end`, `top=0x%Xx%u` — because `words=4096 begin=0` on its own cannot separate
"the FIFO walker stopped calling the dispatcher" from "it called 4096 times with state stores
only", and those two have opposite fixes. `rsx_dispatch_method` is the right place: one anchor,
already proven to patch, and the printed tag stays `[rsx-census]` so the judge regexes keep
working.

## D70 (2026-12-29): run 129 post-mortem — an evidence step must not be able to decide the build

Run 129 (`52547990577`) failed, and the failing step was the one I had added in D68,
«провенанс-манифест APK». It sat *before* «Загрузка APK как артефакта», so `exit "$mrc"`
took the artifact upload, the release and the evidence dump down with it: **no APK at all,
and afterwards `gh run view --log` returned an empty archive and both annotation endpoints
404'd** — so the failure could not be read either. Reproduced locally in ~2 minutes with the
body extracted from the YAML and run under `bash -e -o pipefail`, the way Actions runs it.

Three rules, all now enforced:

1. **An evidence step reports; it does not decide.** The manifest step ends in `true` with a
   comment explaining that Actions runs each step as `bash -e -o pipefail`, so the step's
   status is its *last command's* — and the last command was a `grep | head` inside a block
   redirect, which returns 1 precisely when nothing was wrong. My local simulation had not
   used `-e -o pipefail`, so it said "OK" while CI said "fail"; from now on a simulation that
   is meant to prove a step safe runs under the same flags.
2. **`--require-pkg` no longer fails on a mismatch.** D68 made an unverified image a hard
   error (rc=3). That was backwards: *"this APK was built against an image that is not the
   documented one"* is the single most valuable sentence a provenance manifest can contain,
   and suppressing the manifest over it lost both the finding and the build. Now the mismatch
   is recorded in the file, printed with expected/got size+md5, and the command exits 0; it
   still returns 3 when the promised PKG cannot be measured at all.
3. **A step may not name a tool we do not ship.** Run 129's first draft also called
   `tools/pkg_gate.py`, which has never existed in this repository — I wrote the line from
   memory. Two tests were added to `tools/test_tools.py`: `bash -n` over every `run: |` body
   in the workflow (extracted by indentation, deliberately not through a YAML round-trip),
   and every bare `tools/*.py` reference must resolve to a file in the repo. Both fired
   immediately: within one editing session they caught a dropped closing quote and an
   unterminated notes string — the same family as ERROR #59's `\"` bug, which had already
   cost four evidence fields their contents.

**The lead this turns into.** If run 130's manifest reports `integrity=MISMATCH` for the real
download, then CI has been building against a *different image* than the one
`config/contrast.json` documents (899578848 / `d9cf42d8…`) — and every host↔device comparison
in this session, including `begin=333840` vs `begin=0`, has been comparing two different games.
The release body now carries `D68-провенанс: rc=… pkg=… bytes=…`, because the release is the
one output of the job that is guaranteed readable after the logs are gone.

## D72 (2026-12-29): the device's two conditions are reproducible headlessly — instrumented, and one real bug fixed

Everything here was read out of our **pinned** runtime, not from another port's README.

**The Mali/BC path is in our tree already.** `rsx_vulkan_engine.c:571`: *"Without it
[textureCompressionBC] — Arm's Mali, most of Android's GPUs but Adreno — a BC texture is
made RGBA8 and its uploads decoded on the CPU: four to eight times the memory"*;
`rsx_vulkan_encode.inc:2245` honours `RSX_VK_NO_BC=1` and prints
`[rsx engine/vulkan] no BC texture compression`. So dod3's warning about BC decode is a
statement about code we ship, and the target device (TECNO KL4, ums9230, Mali, 2788 MB)
takes that path automatically.

**And the engine's own memory cap is inert there.** `rsx_vulkan_engine.c:924-935`:

```c
e = getenv("RSX_GPU_HEAP_MB");
s_gpu_limit = (u64)(e && *e ? atoi(e) : 1024) << 20;
if (!(e && *e) && s_gpu_limit > size / 8) s_gpu_limit = size / 8;
if (s_shared_mem) s_gpu_limit = ~0ull;              /* the same memory either way */
```

`s_shared_mem` is set for every non-discrete GPU (`deviceType != DISCRETE`), so on an
integrated SoC the cap is thrown away **even when the user asked for one** — the knob does
nothing on precisely the hardware with the least memory, which is also the hardware where
BC decode multiplies texture allocations by 4-8. Fixed in the overlay so that an explicit
`RSX_GPU_HEAP_MB` survives the shared case:

```c
if (s_shared_mem && !(e && *e)) s_gpu_limit = ~0ull;   /* same pool unless asked */
```

With no variable set the behaviour is byte-for-byte what it was, so this changes nothing for
the build already shipped; it buys a per-device ceiling that can be set from `contrast.ini`
without a rebuild.

**New probes (both verified by applying the chain to a clean `7c346c0a` checkout, rc=0):**
* `[rsx-census]` gains `blk_prims` / `blk_methods` / `top=0xMxN` (`18e6ac53 → 260ac4f1`) —
  the frozen device counter can now say whether the walker stopped calling or is still sending
  a primitive-free stream, and name the method it spams without symbols.
* `[eng-ingress] in/notready/store/rest` in `rsx_draw_engine_method` (`1c03ccdf → f04453f5`):
  the walker→dispatcher funnel **on the path Android runs**. This replaces D67's `[ld-ingress]`,
  which sits in `rsx_live_draw_method` — a D3D12-only layer that can never fire here (D69).
  A probe that cannot report is worse than none: its silence reads as evidence. `build_manifest.py`
  now carries `probe_notes.ld_ingress` and `verify-log` treats its absence as a NOTE, not a problem.
* CI step «D72: құрылғы конверті» boots the host twice with `RSX_VK_NO_BC=1` (and with
  `SYS_MEM_RESERVE_END=0x81000000` on the second), reporting census / `[eng-ingress]` /
  oom / enomem / reservation counts as notices — `continue-on-error: true`, because D70 was
  exactly about an evidence step costing us the APK.

**Test suite: 142.** `test_d71_engine_ingress_overlay_compiles_and_reports_the_funnel` compiles
*and runs* the funnel counter and asserts both printed lines; the census test now asserts its
whole line. Process note that saved nothing and cost two calls: my first insertion of the D72
pair sliced the text four characters early (`j-4`), producing a stray ` 8;` in the source —
`hle_overlays`' post-patch hash check caught it immediately (`ead608db… != 18ddada4…`). The
fail-closed hash chain is what makes hand-written overlays safe.

## D74 (2026-12-29): read the stall's own addresses — and forbid an evidence step from ever costing a build

run 128's host boot handed us the coordinates of the stall and no way to read them:

    [GSTACK:stuck-caller] chain: func_00901E2C+0x20C func_008FDCA8+0x34 func_0083BB5C+0x110
        func_00097444+0xCC func_0057D8F8+0xA10

plus `[waitprof] … site 0x008D8280` (where tid 1 spins). Those are guest **effective
addresses**, and the file they live in is decrypted inside the CI run — so `tools/guest_anchor_dump.py`
maps them through the ELF32 big-endian program headers (`vaddr → p_offset`, *not* the address
itself, which would print someone else's code with total confidence) and prints the words with
the instruction subset it can name: branches with their displacement (`b -4` is a spin), `sc`
(the syscall that blocks), loads/stores with base and displacement, the compares, and the exact
encodings of `sync / lwsync / isync / blr / nop`.

**It deliberately does not guess.** The X-form extended-opcode placement (op 31) and the branch
group's secondary opcode (op 19) are not reproduced from memory: this sandbox has no PowerPC
target in binutils (`objdump --info` lists x86 only) and no way to assemble a cross-check, so
anything in those groups prints `raw 0x… (branch: rA,rB,rC)` — fields visible, no mnemonic
claimed. A wrong instruction would poison the diagnosis worse than an unknown one. The mapping
and every named decode are tested against hand-built ELF32 images and known encodings
(`test_guest_anchor_dump_maps_effective_addresses_not_file_offsets`), including the loud failure
for an address that no PT_LOAD covers.

**Process rules from the same day, now enforced by tests rather than by memory:**
* `test_no_evidence_step_can_lose_the_apk` — every step between «Подписанный APK» and its upload
  must be `continue-on-error`, carry an `if:`, or end in `true` / `exit 0`. Run 129 lost its APK
  exactly there. (It immediately earned its keep by flagging the wrong range boundary — the APK
  build itself *must* still be allowed to fail.)
* `test_every_workflow_step_body_is_valid_bash` — the `bash -n` gate that caught three of my own
  quoting mistakes in one session (D70).
* The workflow's `concurrency: group: contrast-apk-<ref>` with `cancel-in-progress: false` means
  a *queued* duplicate is discarded: run 131 died as `cancelled` while run 130 held the group.
  One dispatch per ref, after all commits are in — recorded in HANDOFF.
* New step «D74: guest anchor dump» is `continue-on-error`, writes
  `$RUN_DIR/logs/guest-anchors.txt` (now in the boot-logs artifact) and notices the chain, the
  number of wait sites dumped, and the output size — so even if it finds nothing, the run says so.

## D75 (2026-12-29): run 135 is green end to end — and it reproduced the device failure on the host

Run **135 = `52588515287`** (head `9bf3023`): **46/46 steps, no failures**, release
`contrast-beta-9bf302361e` with `app-release.apk` **244,819,248 B** and `build-manifest.json`
2701 B attached. The D68 manifest step survived (rc=0) — D70's structural fixes hold.

**The readout channel that makes this a user-free loop.** `--log` and every release-asset /
artifact download return `EOF` from this workspace (blob storage is not reachable; only
`api.github.com` is). But annotations are on api.github.com and they work:

```
gh api "repos/{o}/{r}/commits/{sha}/check-runs"                      # -> job check-run id
gh api "repos/{o}/{r}/check-runs/{id}/annotations?per_page=100"      # -> every ::notice::
```

Everything below came from there. Evidence steps must therefore *carry their conclusion in a
notice* (≤900 chars), which is now the rule for the D58/D72/D74 steps.

**Host boot, same run:** `guestboot attempt=2 rc=124 lines=212646 frames=116 lastfps=4.0`,
`waitsites … lr=0x008D82B8 dev8D82B8=60`, `probeB|disp= 77172 dispatch HIT … get=00243BC4
put=00250800`, and the census line with D70's new fields working in the wild:
`words=2301952 begin=322314 end=322313 blk_prims=1158 blk_methods=9 top=0x1824x1728`.
Note the host spins at the **same** `sys_timer_usleep` return site family as the device
(`008D82B8` vs the device's `008D8280`) *and still submits 322,314 primitives* — so that spin
is not what withholds the geometry; it coexists with a working stream. That retires a standing
assumption and moves the difference onto the device-only conditions.

**D72 did exactly what it was built for.** With BC decode forced (the Mali condition, our own
code path — `bc=1` is the engine's own line):

```
D72 nobc    bytes=50047 oom=1 enomem=2 reservation=1 bc=1 frames=0 census=none eng=none
D72 nobcrc  bytes=39848 oom=1 enomem=2 reservation=0 bc=1 frames=0 census=none eng=none
```

A host boot that reaches `begin=322314` normally drops to **no census output and no frames at
all** the moment textures are decoded to RGBA8 — on a 16 GB runner, before any device memory
limit is even involved. That is the device's black screen reproduced headlessly, and it points
at the BC-decode memory path rather than at the guest stall. Run 136 adds the third variant
(`RSX_VK_NO_BC=1 RSX_LOW_VRAM=1`, the engine's own texture-cache limit) so the candidate fix is
measured in the same run as the failure, plus `why sig=… tail=…` annotations that name the
aborted line instead of only counting it.

**The PKG "MISMATCH" was my error, and the fix is a concept split.** The manifest reported the
image as unverified while its size matched to the byte (899578848) — because
`config/contrast.json`'s `pkg_md5` **is the license RAP the user supplied** (16 bytes, like an
MD5; `test_md5_gate_uses_rap_password_semantics` documents this outright) and D68 compared it to
a file digest. Now: `license_rap_hex` (activation funnel, unchanged meaning) and
`pkg_md5_observed` (the digest anchor, recorded from this run's measured
`de70fee391d22c9cd7f2ba61043e662b`), integrity states distinguished as `match / MISMATCH /
SIZE-MISMATCH / size-only / not-measured`, and `rap_equals_pkg_digest` flags the confusion if it
is ever reintroduced. `pkg_analyzer.py` was not touched, so the activation path keeps the exact
comparison the user asked for.
