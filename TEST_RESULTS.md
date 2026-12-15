# TEST_RESULTS.md — результаты проверок

## 2026-12-13 — Contrast (сессия 1): PKG-конвейер + каркас лаунчера

| Проверка | Результат |
|---|---|
| Unit suite (tools/test_tools.py) | ✅ 89/89 (76 Ice Age 3 + 13 Contrast; регрессии базы нет) |
| pkg_analyzer (синтетические PKG) | ✅ finalized/debug roundtrip, блокеры, traversal, CLI — **синтетика ≠ реальный PKG** |
| AES keystream | ✅ FIPS-197 KAT + кросс-проверка pycryptodome |
| Java-синтаксис android-contrast (tree-sitter) | ✅ 4/4 файла |
| contrast-ci.yml YAML | ✅ валиден |
| Полная таблица Contrast | → `CONTRAST_TESTS.md` (обязательный контрастный файл) |

## 2026-12-13 — раунд 18 («Проверка файлов» + простая раскладка)

| Проверка | Результат |
|---|---|
| g19 дайджесты | ✅ 4 бут-файла (FILELIST/FILE_COM/FILE_RUS .BIN + ICON0) — close-дайджест работает; пробел «.000-архивы не закрываются» найден и закрыт прямым хэшированием на устройстве |
| «Проверка файлов игры» | ✅ Java-only: обход USRDIR, SHA-256 по 256 КБ, сортировка по пути, формат как у ISO-списка; прогресс в ряде; «Отправить отчёт разработчику» несёт filelist-sha256.txt |
| fs_digest_compare --device-list | ✅ +2 теста; OK/CORRUPT по каждому файлу; без источника — SystemExit |
| Раскладка: простая | ✅ hidden[] персистится в touch_layout.json; скрытые контролы не рисуются/hit/захват; letGo+send() при переключении; «полная» возвращает |
| Переименования | ✅ «Сохранить копию», «Отправить отчёт разработчику», «Лог текстом», plain-примечание восстановления |
| Java syntax | ✅ tree-sitter: TouchControls OK, LauncherActivity OK |
| Unit suite | ✅ 76/76 |
| Overlay verify | ✅ 21/21 (без изменений в r18) |
| recomp.yml | ✅ +tools/fs_digest_compare.py в paths (свежий iso-bank-sha256.txt на каждый пуш) |

## 2026-12-13 — раунд 17 (`cf344aa`, релиз beta-cf344aa33a): дайджесты чтений — данные-vs-код

| Проверка | Результат |
|---|---|
| g18 дамп (ia3-diag.zip) | ✅ 2812/2812 записей port 0 (8ch), block_idx +1 без пропусков; форматы декодированы (host-endian f32 после ld_be_f32) |
| Тракт микшера | ✅ mix = ch0+0.707*ch2 поблочно (2789/2793 < 1e-5 RMS; масштаб 1.000); 4 блока — гонки записи (lead=0), щелчки, не зззз |
| Кольцо порта | ✅ ~98% ненулевых сэмплов переписывается за цикл; 0% застывших; zeros только ch3–7 |
| Форма зззз | ✅ кепстр: высота 130–400 Гц плавает; АМ ~7–8 Гц; PCM-луп отсутствует (max r=0.31); гребёнка 187.5 Гц = 1.5% энергии |
| SPU-активность | ✅ spu_workload: 64 dispatch'а на старте, в геймплее 0 → FMOD миксует на PPU |
| SYS_FS_DIGEST оверлей | ✅ ppu_fs.cpp dd16e7da→46a20b9f; g++ -fsyntax-only чист; SHA-256 сверена с hashlib; harness: повторный close/never-read/fd999 корректны |
| Overlay verify | ✅ 21 файл (было 20) |
| Unit suite | ✅ 74/74 (+5 fs_digest_compare) |
| recomp.yml | ✅ YAML валиден; шаг «SHA-256 банков ISO» + артефакт iso-bank-sha256.txt (run 49083301839 success) |
| Release | ✅ beta-cf344aa33a (APK 105 303 664 B), CI 4/4 |

## 2026-12-12 — раунд 16 (`118ff6a`, релиз beta-118ff6a944): захват звука из меню (B-022)

| Проверка | Результат |
|---|---|
| cellAudio runtime-capture | ✅ AUDIO_WAV/PORT_RAW перечитываются каждые ~2 с (d8f785bc); порт 0 включается AUDIO_PORT_RAW0=1 — голосовой вывод игры в дампе |
| Панель | ✅ «Захват звука: 15 с» с обратным отсчётом; файлы в files/, ZIP несёт их целиком (zipFull) |
| SPURS LS[0x2FD0] | ✅ дефолт-on на Android (997858f9) |
| Compile | ✅ cellAudio Android OK; spu_channels OK; android_main syntax OK; Java tree-sitter OK |
| Unit suite | ✅ 69/69 |
| Самотест | ✅ обе ветки (queue+clock) PASS |
| Device-подтверждение | ⏳ ОЖИДАЕТСЯ: пользователь нажимает «Захват звука» во время зззз → «Экспорт диагностики» — дамп даст форму (луп/шум/клиппинг) и SPURS-аргумент |

## 2026-12-12 — раунд 15 (`38a7e71` устройство на beta-c6ea3ac3a0): clock-фикс доказан; B-022 «зззз» открыт

| Проверка | Результат |
|---|---|
| g17 [audio-rate] gaps | ✅ 0 (0 blk) в большинстве окон; всего 23 gap-блока/сеанс (13×1 + 5×2), кластеры на входах в зоны (кадр 2905: 12 пайплайнов 1161 мс — новые варианты вне prewarm) |
| Пользователь | ✅ «Істелінген сияқты» — гарбл исчез, речь разборчива (B-021 закрыт) |
| Остаток «зззз» (слоны) | ⚠️ B-022 OBSERVED: непрерывный, гэпами не объясняется; гипотеза — SPU-голос/семпл-лупинг или SPURS-сисколл num=0 (24 строки); следующий шаг AUDIO_PORT_RAW + SPURS-диагностика |
| FPS | ✅ 44–58 @0.75 (без хичей в устойчивом состоянии; worst только на входах в зоны — компиляции) |
| ≥60 fps | ❌ по-прежнему требует лифт-работы (гост-CPU ~21–24 мс @0.5–0.75) |
| CI | ✅ все релизы r14 зелёные (49028154724/31/28/32) |

## 2026-12-12 — раунд 14 (release beta-r14): гарбл = burst-пейcинг; clock-pacing + gap-метрика

| Проверка | Результат |
|---|---|
| g16 [audio-peak] | ✅ инструмент сработал: пик 0.2–0.52 весь игровой сеанс (тишина только в меню до 32 с) → контент производится, гарбл = поряхдок сэмплов |
| Корневая причина | ✅ код + документация fork'а: queue-pacing + AAudio 960-кадровые bursts → notify-бурсты → одноглубокая очередь FMOD теряет события → writes < consumption → протухшее кольцо («a regular crackle» — та же болезнь Windows, уже лечённая часами) |
| Фикс | ✅ cellAudio f1a3c073→c915d628: AUDIO_PACE=clock дефолт Android; watchdog SDL-paused в clock-ветке (resume/rebuild); AUDIO_GAPS дефолт + gaps в [audio-rate] |
| Самотест | ✅ ОБЕ ветки PASS локально (queue + clock); ci_audio_selftest.sh гоняет обе; Unit 69/69; compile OK |
| CI | ⏳ пуш (r14) — linux-runtime + Android release |
| Device-подтверждение | ⏳ ОЖИДАЕТСЯ: речь разборчива; [audio-rate] gaps ≈ 0; [audio-gap]-строки — только на редких гост-хичах |
| FPS | ❌ не изменился (36–41 @0.75, гост-CPU ~24 мс — предел без лифт-работы) |

## 2026-12-12 — раунд 13 (`cd8605b`): CI-самотест аудио — звук доказан без устройства

| Проверка | Результат |
|---|---|
| g15-лог (beta-adba4f8ca7, устройство) | ✅ звук-счётчики здоровы весь сеанс: 187.5/187.5, dry 0, queued ~7104, **dev 21 paused 0**, ноль [audio-dev]-столлов; гост-микшер tid7 жив (~135 вызовов/с) |
| Хост-самотест (локально, SDL3 dummy) | ✅ PASS: RMS 0.212 каждую секунду (синус 0.3); 187.5 blocks/s; пауза логического девайса → `[audio-dev] stalled 1.5 s (paused 1) -- resume` → `recovered after 1502 ms` → звук продолжился (exit 0) |
| CI-самотест (раннер без аудио-устройств) | ✅ 49018683575 SUCCESS, шаг «Аудио-самотест: звук доказан без устройства» success — теперь КАЖДЫЙ ран доказывает звук |
| [audio-peak] на Android | ✅ дефолт-on (оверлей f1a3c073); следующий ZIP назовёт, производит ли игра звук в момент тишины |
| Unit suite | ✅ 69/69 |
| Android release (beta-cd8605b…) | ⏳ a1876cc-сборка: APK построен+подписан, но `gh release create` упал 3× (GitHub storage-flake); ретриггер push cd8605b → 49022256804 |
| ≥60 fps | ❌ по-прежнему не достигнуто (g14: 43 fps GPU-bound @0.75; гост-CPU ~23 мс @0.5) — лифт-работа |

## 2026-12-12 — раунд 12 (release beta-r12): SDL-стрим самовосстановление; g14-evidence

| Проверка | Результат |
|---|---|
| g14-лог (beta-74ebf2529e, устройство) | ✅ прогрев: «73 of 73 listed pipelines built ahead, 0.1 s» — компиляционные стопы устранены (worst хич 126 мс vs 1052 в g13) |
| g14-звук | ✅ хвост здоров до конца (187.5/187.5 blocks/s, dry 0, queued ~28 блоков) при полном слуховом молчании у пользователя → смерть ниже гост-очереди: SDL-стрим/AAudio |
| Корневая причина | ✅ SDL-стрим без самовосстановления: пауза при потере фокуса / отвал AAudio → очередь стоит полной навсегда |
| Фикс | ✅ cellAudio overlay 58b02630→24078aad: stall-детектор (1.5 с → resume, 5 с → rebuild), retry каждые 5 с, [audio-rate] `dev N paused P` |
| Мигания экрана | ⚠️ B-020 OBSERVED — не чинились вслепую; [audio-dev]-лог следующего ZIP даст корреляцию |
| Unit suite | ✅ 69/69 |
| Compile | ✅ cellAudio desktop + Android (`-D__ANDROID__`); overlay verify 19 файлов |
| Device-подтверждение | ⏳ ОЖИДАЕТСЯ: звук не умирает после длительной игры/миганий; в логе при этом нет `[audio-dev] stalled` (или есть, но каждый раз с «recovered») |
| ≥60 fps | ❌ НЕ достигнуто: g14 mean 22.9 мс (43 fps) @ RSX_SCALE=0.75 GPU-bound 22 мс; 0.5 → предел гост-CPU ~23 мс. Требуется lift-работа |

## 2026-12-12 — раунд 11 (`74ebf25`, релиз `beta-74ebf2529e`): локальные гейты + g13-evidence

| Проверка | Результат |
|---|---|
| g13-лог (beta-1ca54d77f3, устройство) | ✅ `[audio-rate] 187.5/187.5 blocks/s, queue ran dry 0 times` весь хвост; **[WAIT]=0** при VERBOSE=1 (троттлинг r10 работает); SUBOPTIMAL chain kept (буфер свопчейна мёртв) |
| g13-стопы | ✅ идентифицированы: кадр 4119 = **1052 мс** (6 пайплайнов, 942 мс; opaque-draws 310–350 мс ожиданий), кластер 4118–4122; 17 медленных сборок = 6120 мс/сессия; `[LWM-BLOCK]` = гост-lwmutex pileup за волкером — механизм слышимого «қату» |
| g13-скриншот | ✅ корень «меню дұрыс көрінбейді» — CENTER-align на левом якоре (B-017); вертикальный r10-фит подтверждён скриншотом (18 рядов в панели) |
| Фикс меню (B-017) | ✅ drawPanel LEFT-align (шеврон CENTER) — локальный синтакс-чек Java (tree-sitter, hasError: false) |
| Фикс дыбыса (B-018) | ✅ `PS3RECOMP_GUEST_DIR`+`RSX_GUEST_PREWARM` в android_main (`files/cache/guest`, mkdirs); форковый ahead-механизм подтверждён чтением кода (eng_guest_rebuild(dir,1), 6 воркеров RSX_ASYNC_THREADS по умолчанию); android_main syntax-check OK |
| Unit suite | ✅ 69/69 `tools/test_tools.py` |
| CI run 49001142412 (Linux runtime) | ✅ SUCCESS |
| CI run 49001142359 (Android beta build) | ✅ SUCCESS → релиз `beta-74ebf2529e` (APK 105 296 520 B) |
| Device-подтверждение | ⏳ ОЖИДАЕТСЯ: метки меню целиком; `[rsx engine] N of M listed pipelines built ahead` в бут-логе со 2-й сессии; нет стоп-кластеров компиляций в [hitch]-логе; звук без «қату» на переходах уровней |
| Не подтверждено на устройстве | ⚠️ ≥60 fps в игре НЕ достигнуто (g13: 29–40 fps при RSX_SCALE=1.5 — выбор пользователя; GPU 27 мс @1280x720; при 0.5 — 30–35 fps, CPU/guest-bound ~25 мс) — финальный APK отложен по правилу раундов |

## 2026-12-10 — строгий Stage 2 гейт PASSED (`c6bd6e0`, run `48472986586`)

| Проверка | Результат |
|---|---|
| Recomp run `48472986586` (commit `c6bd6e0`) | ✅ SUCCESS за 9m57s; check-run `148901582337` conclusion=success |
| PPU лифтинг | ✅ `functions=34537/26860`, `missing=0`, `failed_modules=0`, `TODO=0`, `unsupported=0`, потерянных continuations=0, внешних целей=0 |
| PPU imports/HLE | ✅ 0 unresolved dependencies; все найденные NID сопоставлены зарегистрированным handlers (1280 generated + 6 audited ctx) |
| SPU inventory | ✅ `candidates=2, registered=2, unsupported=0, complete=True` |
| Verified HLE overlays (36 NID) | ✅ CLI-верификатор на pinned `e85647a`: 9 спек компилируются/линкуются/проходят guest-behavior фикстуры |
| Локальный suite | ✅ 69/69 (`tools/test_tools.py`), `py_compile`, YAML/shell валидация workflow |
| Лифтер-фикс (`544267c`) | ✅ Синтетические PPC-пробы: pristine даёт "missing continuation" marker, overlaid — нет (регистрация+repair+emit-guard); полная композиция pinned→overlays→TODO→data-words fail-closed гард PASS |
| Корневая причина CI-падений (`c6bd6e0`) | ✅ Воспроизведена локально: implicit declaration `ppu_hle_register_all` в 3 фикстурах (gcc 14 = error); после фикса все 9 спек проходят на новых флагах харнесса |

## 2026-12-09 — verified `cellPamf` HLE overlay и real Recomp (`48350480632`)

| Проверка | Результат |
|---|---|
| Overlay helper на pinned `sp00nznet/ps3recomp` `e85647a` | ✅ Overlay применился (content-hash guarded, fail-closed); `cellPamf.c` patched SHA-256 `2d4f19fb…`, `cellPamf.h` — `11c9d634…` |
| Native guest-ABI fixture `tools/fixtures/test_cell_pamf_type_index.c` | ✅ Type-relative selection (AVC idx0→abs1, idx1→abs3), M2V→abs0, ошибки SDK (`0x80610501/02/03/07/08`), uninit/null reader, границы; вызов через eight-GPR generic adapter |
| Generated HLE table | ✅ Ровно одна регистрация `28B4E2C1=cellPamfReaderSetStreamWithTypeAndIndex` в `--all` и `cellPamf` tables; all-module table компилируется как C++ TU |
| Runtime wiring | ✅ Fixture перехватывает `ps3_hle_register`, вызывает generated `ppu_hle_register_all()`, вызывает handler через registered pointer; CMake glob, `${HLE_NID_TABLE}`, `ppu_hle.cpp` в project, `ppu_hle_init()` в `main.cpp` — все проверки helper прошли |
| Локальный suite | ✅ **64/64** в `/tmp/ia3-pytest-venv` и **64/64** в `/tmp/ia3-capstone-venv`; `py_compile`, `git diff --check`, workflow YAML + 20 shell steps; pinned `test_pamf_uninit_reader.py` PASS; `mktemp -p` проверен |
| GitHub CI run `48350480522` на commit `d329172` | ✅ tools tests, workflow validation и CLI прошли |
| Real Recomp run `48350480632` на commit `d329172` | ⚠️ ISO download, Stage 1 и SELF setup прошли; strict Stage 2 FAIL: `TODO=15556`, один failed PPU module, **35** unresolved PPU dependencies/HLE imports (было 36) |
| Unresolved pairs (check-run `148469319629`) | ✅ `cellPamf:28B4E2C1` больше нет в annotation; остальные 35 пар без изменений; изменение счётчика объясняется только verified overlay |
| PPU/SPU evidence | ⚠️ `functions=34537/26860`, `missing=0`; SPU `candidates=2`, `registered=2`, `unsupported=0`, `complete=True` |
| Run log/artifact ZIP | ℹ️ `gh run view --log` и снова вернул `EOF` (signed storage host); published evidence — check-run annotations |
| Реальный PPU/SPU Stage 2 / Android / игровой запуск | ❌ Stage 2 FAIL; Runtime/APK и игровой PASS не подтверждены |

Реальный Recomp впервые подтверждает verified HLE overlay: unresolved imports снизились с 36 до 35
исключительно за счёт проверенного `cellPamf` handler. Strict Stage 2 gate не ослаблялся: `TODO=15556`
и один failed PPU module остаются блокерами; Android Runtime остаётся закрыт за gate.

## 2026-12-09 — runtime HLE integration and fresh real Recomp (`48338786385`)

| Проверка | Результат |
|---|---|
| Полный local test suite с Capstone / без Capstone | ✅ 60/60 в обоих окружениях; включая runtime HLE parser, fail-closed и placeholder tests |
| Pinned `ppu_sysprx_register` source audit | ✅ 45/45 direct context-registration calls parsed; 6 source-audited handlers are template-wired; generic `crt_ok` registrations excluded |
| HLE inventory counts in pinned source | ✅ 1,244 generated NIDs + 6 audited runtime NIDs, no overlap; union 1,250 unique handlers (local source count) |
| Synthetic join against the 42 curated imports | ✅ 6 classified `hle-handler`; 36 remain `unresolved`; synthetic only |
| GitHub CI run `48338786136` on commit `795a5d0` | ✅ tools tests, workflow validation and CLI passed |
| Real Recomp run `48338786385` on commit `795a5d0` | ⚠️ ISO download, Stage 1 and SELF setup passed; strict Stage 2 FAIL: EBOOT `TODO=15556`, one failed PPU module, 36 unresolved PPU dependencies/HLE imports |
| PPU/SPU evidence from check-run `148427113473` | ⚠️ `functions=34537/26860`, `missing=0`; SPU `candidates=2`, `registered=2`, `unsupported=0`, `complete=True` |
| Full family/annotation evidence | ✅ 584/584 buckets, `grouped-TODO=15556`, `module-TODO=15556`, `ungrouped-TODO=0`; 18 annotations, max length 3487; 36 remaining candidate pairs in a 1,722-character annotation |
| Workflow/Python validation | ✅ `py_compile`, YAML, 20 shell blocks, embedded workflow Python, `git diff --check`; action-validator passed with known glob-path warning |
| Artifact metadata | ℹ️ `ice-age3-analysis-48338786385`, 26 120 bytes, ID `16303451322`; ZIP/log download returned `EOF` on signed storage host, so manifest source counters were not independently read |

The real Recomp confirms six previously uncounted wired runtime handlers by reducing unresolved imports from 42 to 36. PPU TODO, instruction semantics and strict Stage 2 gate did not change; Stage 2 remains FAIL and Android Runtime remains gated.

## 2026-12-09 — HLE symbol candidates and real Recomp run (`48334334330`)

| Проверка | Результат |
|---|---|
| GitHub CI run `48334334159` на commit `b7ce99f` | ✅ success; unit tests, workflow validation и CLI прошли |
| Реальный Recomp run `48334334330` на commit `b7ce99f` | ⚠️ ISO download, Stage 1 и SELF setup прошли; строгий Stage 2 FAIL: EBOOT `TODO=15556`, один failed PPU module, 42 unresolved PPU dependencies и 42 unresolved HLE handlers |
| PPU/SPU evidence | ⚠️ `functions=34537/26860`, `missing=0`; SPU `candidates=2`, `registered=2`, `unsupported=0`, `complete=True` |
| Полный family inventory | ✅ check-run `148411067680`: 584/584 buckets; 32 detailed, 552 compact; `grouped-TODO=15556`, `module-TODO=15556`, `ungrouped-TODO=0` |
| HLE symbol-candidate annotation | ✅ all 42 library/NID pairs named in one 1 982-character message; names remain diagnostic candidates, all 42 imports remain unresolved |
| Annotation safety/limits | ✅ 18 annotations total; maximum 3487 characters; API scan found 0 address-like tokens and 0 raw-word fields |
| HLE symbol map | ✅ 42/42 candidate hashes пересчитаны и совпали с NID; mismatch test отклоняет ошибочную запись |
| Локальные tests | ✅ 56/56 с Capstone и 56/56 без него; synthetic/unit tests only |
| Python/workflow validation | ✅ `py_compile`, YAML, 20 shell blocks, embedded strict-gate Python и `git diff --check` прошли; action-validator прошёл с известным предупреждением о glob paths |
| Artifact metadata | ℹ️ `ice-age3-analysis-48334334330`, 26 092 bytes, ID `16301955362`; ZIP не скачивался |
| Реальный PPU/SPU Stage 2 / Android / игровой запуск | ❌ Stage 2 FAIL; Runtime/APK и игровой PASS не подтверждены |

Symbol candidates улучшают только идентификационные подсказки: candidate name не доказывает HLE behavior. Run `48334334330` (предыдущий commit) повторно подтвердил 15 556 PPU TODO и 42 HLE blockers; следующий run после inventory integration снизил unresolved count до 36, но строгий gate всё ещё FAIL.

## 2026-12-09 — previous real Stage 1/2 run and full family coverage (`48326840846`)

| Проверка | Результат |
|---|---|
| GitHub CI run `48326840975` на commit `c571164` | ✅ success; unit tests, workflow validation и CLI прошли |
| Реальный Recomp run `48326840846` на commit `c571164` | ⚠️ ISO download, Stage 1 и SELF setup прошли; строгий Stage 2 FAIL: EBOOT `TODO=15556`, один failed PPU module, 42 unresolved PPU dependencies и 42 unresolved HLE handlers |
| PPU/SPU evidence | ⚠️ `functions=34537/26860`, `missing=0`; SPU `candidates=2`, `registered=2`, `unsupported=0`, `complete=True` |
| Полный family inventory | ✅ check-run `148384169048`: 584/584 уникальные buckets; 32 с подробными метриками, 552 compact counts; `grouped-TODO=15556`, `module-TODO=15556`, `ungrouped-TODO=0` |
| Family annotation limits | ✅ 6 family-related annotations; maximum message length 3487 (<4096), check-run всего содержит 19 annotations |
| Prefix-level distribution | ℹ️ `op00=10531`, `op3F=1810`, `op11=634`, `op09=444`, `op01=401`, `op16=351`, `op05=349`, `op13=321`, `op06=278`, `op04=178`, `op1F=102`; прочие prefixes — 157 TODO |
| Reference decode | ⚠️ Capstone 5.0.7 recognized `108/15556`; reference decoder output is not PS3 PPU semantic proof |
| Address redaction | ✅ metrics no longer serialize missing-function/continuation address samples; annotation API scan found 0 address-like tokens |
| Artifact metadata | ℹ️ `ice-age3-analysis-48326840846`, 25 456 bytes, ID `16296214241`; ZIP в этом цикле не скачивался |
| Локальные tests | ✅ 52/52 без Capstone и 52/52 с Capstone; synthetic tests only |
| Реальный PPU/SPU Stage 2 / Android / игровой запуск | ❌ Stage 2 FAIL; Runtime/APK и игровой PASS не подтверждены |

Commit `c571164` снял cap в manifest-family collection и убрал sample addresses из диагностических metrics/error summary; group-level counts остаются, строгий gate неизменён. Полная family coverage подтверждена real ISO, но это не устраняет PPU TODO или HLE blockers и не доказывает игровых семантик. Синтетические тесты не являются подтверждением для игры.

## 2026-12-09 — предыдущий реальный Stage 1/2 run и opcode diagnostics (`48303427064`)

| Проверка | Результат |
|---|---|
| GitHub CI run `48303427104` на commit `995f06d` | ✅ success; CI unit tests, workflow validation и CLI jobs прошли |
| Реальный Recomp run `48303427064` на commit `995f06d` | ⚠️ ISO download, Stage 1 и SELF setup прошли; strict Stage 2 FAIL: EBOOT 15 556 TODO, continuation blocker, 42 unresolved HLE/dependency records |
| PPU/SPU evidence | ⚠️ `functions=34537/26860`, `missing=0`, `failed_modules=1`, `TODO=15556`; SPU `candidates=2`, `registered=2`, `unsupported=0`, `complete=True` |
| PPU TODO aggregate / Capstone 5.0.7 | ⚠️ `encoded=15556/15556`, `distinct=4018`, `zero=2665`, `max-repeat=2665`; recognized 108, unrecognized 15 448. Unrecognized не доказывает reserved/invalid |
| Доступные per-family annotations | ⚠️ API check-run `148301461646` показывает первые шесть деталей: `op00` recognized 23 / unrecognized 10 508 (`attn:23`), `op11/op09/op01/op16/op05` — по 0 recognized. Подробная таблица в `BUGS.md`; остальные 85 recognized не распределены доступными annotations |
| Annotation publication | ⚠️ Видно ровно 10 notices: четыре сводки + шесть family details; workflow просил до 12. Поздние reference/HLE/dependency notices также не видны; вероятно, достигнут лимит notices одного шага |
| Artifact `ice-age3-analysis-48303427064` | ⚠️ 18 793 bytes, ID `16284873696`; `gh run download` завершился `EOF`. Полный JSON/Markdown локально не прочитан |
| Capstone `attn` / QEMU research | ⚠️ Подтверждено только aggregate `attn:23` в `op00`. Generic QEMU exact pattern и Capstone reference classification не подтверждают PS3 PPU semantics. Сырые слова игры не доступны и не сохраняются в report |
| `pytest tools/test_tools.py -q` (без/с Capstone) | ✅ 48/48 + 48/48 PASS на synthetic fixtures, без ISO/игровых данных |
| Реальный PPU/SPU Stage 2 / Android / игровой запуск | ❌ Stage 2 FAIL; Runtime/APK и игровой PASS не подтверждены |

`scan_lift_output()` сериализует агрегаты family/mnemonic/shape, а не raw instruction words;
workflow artifact allow-list не содержит generated C/C++. Поэтому точные слова из этого artifact
невозможно извлечь даже после скачивания ZIP. Capstone — reference decoder, не семантическое
доказательство; строгий gate не менялся.

## 2026-12-09 — историческая synthetic validation до последующих real ISO runs

| Проверка | Результат |
|---|---|
| `pytest tools/test_tools.py -q` без/с Capstone | ✅ 50/50 + 50/50 PASS; synthetic fixtures только |
| Exact generic-QEMU ATTN pattern counter | ✅ synthetic exact-pattern fixture counted; near-match fixture excluded; raw word not returned in metrics |
| Inline workflow annotation | ✅ synthetic manifest: одна family-detail annotation содержит все 12 групп; synthetic gate по-прежнему завершает шаг ошибкой |
| `py_compile`, `git diff --check`, YAML, embedded shell/Python, action-validator | ✅ PASS; action-validator повторил предупреждение о неподдерживаемой glob validation |
| Реальный ISO run на тот момент | ℹ️ ещё ожидался; последующие реальные прогоны и итог top-32 проверки указаны выше |

Эти unit/inline-workflow результаты синтетические и не подтверждают encoding distribution в игре.
Диагностический счётчик и формат annotation не меняют строгий Stage 2 gate.

## 2026-12-09 — предыдущий реальный run (`48301655900`)

- Stage 1 и SELF setup прошли; strict Stage 2 завершился FAIL с теми же ключевыми blockers.
- Capstone 5.0.7 распознал 108/15 556, включая 23 words в `op00` (mnemonic по family тогда ещё не был доступен); остальные 15 448 не распознаны.
- Artifact `ice-age3-analysis-48301655900` (17 668 bytes) был создан, но скачивание завершилось `EOF`; per-family refinement был добавлен после этого прогона.

В report/annotation raw PPU instruction words, addresses и generated C/C++ не публикуются. Временные
markers с address/raw существуют только на runner; artifact содержит только aggregate counts. Не
трактовать synthetic tests как подтверждение для игры.

## 2026-12-09 — предыдущий реальный Stage 1/2 run

| Проверка | Результат |
|---|---|
| GitHub CI run `48286866024` на commit `d84bceb` | ✅ success; предшествовал первым real diagnostics |
| Реальный Recomp run `48286866030` | ⚠️ Stage 1/SELF setup прошли; строгий Stage 2 завершился FAIL на PPU TODO/continuation и 42 unresolved HLE/dependency records |
| SPU inventory run `48286866030` | ✅ candidates=2, registered=2, unsupported=0, `complete=True` |
| Metadata-only artifact `48286866030` | ⚠️ 16 KB создан; скачивание в sandbox завершилось `EOF`; игровых файлов не запрашивалось |
| `python -m pytest tools/test_tools.py -q` | ✅ 46/46 PASS, только synthetic fixtures |

## 2026-12-09 — исторические локальные проверки и GitHub Actions (до real ISO runs)

| Проверка | Результат |
|---|---|
| `python3 -m pytest tools/test_tools.py -v` | ✅ 36/36 PASS; только синтетические данные/mock, без ISO игры и сети |
| `python3 -m py_compile tools/*.py` | ✅ PASS |
| Публичные config/compat/workflow/test-файлы | ✅ исходный MEGA link/key удалён; config JSON валиден, workflow ждёт Secret `MEGA_LINK` |
| Dependency inventory на синтетических PPU imports/EBOOT/PRX exports | ✅ проверяет table ranges, NID/library links, EBOOT zero-count imports; cross-module links без статической линковки блокируют gate |
| Upstream `elf_parser.py` integration на синтетических EBOOT/PRX ELF | ✅ прямой запуск pinned parser, EBOOT OPD mapping и PRX import/export cross-check |
| `--help` для `mega_download.py`, `iso_analyzer.py`, `recompile_game.py`, `recomp_stats.py` | ✅ PASS |
| MEGA `--dry-run` | ✅ ссылка распознана; сетевой запрос не выполнялся |
| ISO CLI на синтетическом ISO с корректными PARAM.SFO/EBOOT | ✅ exit 0; отчёт Stage 1 полный |
| ISO CLI на синтетическом ISO с неизвестным регионом | ✅ exit 1; Markdown/JSON сохранены с blocker |
| YAML-разбор всех workflow (`yaml` 2.8.1) | ✅ PASS |
| Проверка схемы GitHub Actions (`action-validator` 0.6.0) | ✅ PASS; glob-проверка путей не поддерживается этим валидатором |
| `bash -n` для 19 встроенных shell-шагов всех workflow | ✅ PASS |
| CI trigger/schema validator coverage | ✅ path filter covers all `.github/workflows/**`; local action-validator + YAML and shell checks pass |
| Android build/QA scaffolds | ✅ статически проверены; Build требует успешный Stage 2 run/artifact и повторный gate, затем явно FAIL до реализации Runtime/APK; QA явно FAIL без harness |
| GitHub CI run `48262383549` на commit `3de3e83` | ✅ success: unit-тесты, schema/YAML и shell validation всех workflow, CLI; Node 20 deprecation warning для checkout@v4/setup-python@v5 |
| GitHub Actions CI run `48253083466` на commit `8c3de71` | ✅ success, unit tests и CLI прошли; Node 20 deprecation warning для checkout@v4/setup-python@v5 |
| GitHub Actions Recomp run `48253083315` | ⚠️ preflight получил пустой `MEGA_LINK`; остальные игровые шаги пропущены |
| Artifact run `48253083315` | ✅ 1.8 KB metadata-only; ISO/SELF/PRX/code не скачивались и не загружались |
| MEGA API на настоящем ISO | ⏳ не запускался; ранее sandbox-проба API завершилась TLS EOF |
| ISO Ice Age 3 / Title ID / регион / версия | ⏳ не подтверждены |
| SELF decrypt / PPU+SPU lift на бинарниках игры | ⏳ не запускались |
| Сборка Runtime/APK/эмулятор/TECNO Spark Go 1 | ⏳ не выполнялись; за гейтом Stage 2 |

**Ограничение:** положительный fixture статистического гейта — искусственный JSON для
проверки логики. Он не является данными/результатом Ice Age 3 и не закрывает Stage 1/2.
Полный `actionlint` локально не запускался; `action-validator` не проверяет glob-пути.
Строка про `48253083315` ниже — исторический preflight-only run; поздний реальный run
`48303427064` действительно загрузил/проанализировал ISO и выполнил Stage 2, который
завершился FAIL. Не подменять результаты synthetic tests этим реальным прогоном или наоборот.

## 2026-12-09 — исходный CI до усиления

GitHub Actions run `48238380060`, workflow `CI (инструменты)` — success, 13s, commit
`aca4b4e`; это исторический прогон предыдущей версии инструментов.

## Шаблон будущих игровых тестов

| Дата | Этап | Что проверялось | Результат | FPS / Frame Time / CPU / RAM | Ссылка на лог/артефакт |
|---|---|---|---|---|---|
| | | | | | |

> Не объявлять этап/функцию пройденными без фактического лога/артефакта и фиксировать
> ограничения отдельно в `BUGS.md`.
