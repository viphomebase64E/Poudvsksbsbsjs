# NEXT_STEPS.md — ближайшие задачи

## Contrast (NPUB31364): Stage 3 ЗАВЕРШЁН (2026-12-13)

Подписанный APK доставлен: ран `build-contrast-apk.yml` 49286863960 (success),
Release `contrast-beta-55364d3b28`. Статус и границы — `CONTRAST_STATUS.md`.
Дальше (по приоритету пользователя, НЕ в текущем контуре):
запуск на устройстве (smoke: SELECT GAME → PKG → PLAY), Touch Controls +
Gamepad в `android-contrast/`, заполнение `CONTRAST_COMPATIBILITY.md` по
фактам запуска. Ниже — архивный список задач сессии 2 (исходный план).

1. **Touch Controls + Gamepad в `android-contrast/`**: перенос техники
   `TouchControls.java` (стик/кнопки/JNI-мерж в port 0) в новый UI-стиль;
   настройки размера/прозрачности/раскладки уже пишутся в `contrast.ini`.
2. **`recomp-contrast.yml`**: адаптация `recomp.yml` под вход PKG (вместо
   ISO+MEGA); секрет с файлом — по модели `MEGA_LINK`; в artifacts только
   отчёты. Первый прогон даст инвентарь модулей/PRX/SPU и список unresolved
   HLE NID Contrast.
3. **Этап 1 на реальном файле пользователя**: `pkg_analyzer.py` (CI) или
   SELECT GAME (on-device) → заполнить `CONTRAST_COMPATIBILITY.md` и
   `compat/contrast_profiles.json` фактическими EBOOT/модульными хешами;
   определить key revision NPDRM для D8-расшифровки EBOOT.
4. **Этап 2 (гейт)**: PPU/SPU-рекомпиляция Contrast через существующий
   конвейер; строгий `recomp_stats.py` НЕ ослаблять. Только после PASS —
   Этап 3 (libmain.so для контраста) и полная сборка APK.
   **Статус (2026-12-16): Этап 2 ЗАКРЫТ (ран 49230031490: TODO=0, unresolved=0,
   SPU complete); Этап 3 — workflow `build-contrast-apk.yml` создан и запущен.**
5. **Замеры**: время подготовки «1–2 минуты», RAM/FPS на TECNO Spark Go 1 —
   реальные цифры в `CONTRAST_TESTS.md`, без обещаний.

## Задача 3. Этап 3 (Android Runtime) — ВЫПОЛНЕНО (2026-12-10)
- **Статус:** первый зелёный Stage 3 CI-прогон `48510711091` на `4ef3e04`: гейт-трансфер,
  SDL2+glslang arm64, NDK `libmain.so`, подписанный APK, Release `beta-4ef3e04d87`
  (`app-release.apk`, 95.8 MB). Цепочка блокеров и verified фиксы — `PROGRESS.md`
  (2026-12-10, Этап 3): slug-дискавери EBOOT, bionic-оверлеи cellFiber/affinity,
  SDL2-линк `main`-цели, `fopen`/`SDL_system.h`, liblog.
- **Ограничение:** APK не запускался на устройстве; сборка не доказывает запуск,
  проходимость или корректность графики/звука.

## Задача 4. Этапы 6–8 (управление, сохранения, launcher) — ВЫПОЛНЕНО (2026-12-10)
- **Статус:** реализованы и попали в зелёные Stage 3 прогоны: TouchControls + cellPad
  touch-оверлей + редактор раскладки (Этап 6), Saves backup/restore (Этап 7),
  LauncherActivity с настройками iceage3.ini и диагностикой (Этап 8). Детали —
  `PROGRESS.md` (2026-12-10, Этапы 6–8). Релизы `beta-534c690eaf`, `beta-b243342738`.
- **Ограничение:** функциональность не проверена на устройстве; каждый пункт —
  кандидат на правку по результатам реального запуска (раскладка,comfort, FPS).
- **Далее (QA, вне CI):** установка APK на TECNO Spark Go 1, раскладка файлов game/,
  запуск через launcher, logcat+files/logs при сбоях, правки по факту.

## Задача 1. Зафиксировать реальные metadata ISO (Этап 1)
- **Статус:** последний реальный Recomp run `48338786385` прошёл загрузку ISO, `Анализ ISO (Этап 1)` и SELF setup; Stage 2 запускался и завершился FAIL.
- **Ограничение:** для latest run создан metadata-only artifact `ice-age3-analysis-48338786385` (26 120 bytes, ID `16303451322`), но ZIP download завершился `EOF` на signed storage host. Title ID, регион, версия и SHA-256 полного `iso-report.json` не перенесены в `compat/`/репозиторий.
- **Raw words/addresses:** diagnostics сохраняют агрегаты и counts, без raw PPU instruction words и sample address arrays; check-run annotations последнего прогона не содержат address-like tokens. Artifact ZIP не скачивался, поэтому его содержимое напрямую не проверялось.
- **Действие:** при восстановлении artifact storage прочитать только JSON/Markdown metadata. Не скачивать/публиковать ISO, SELF, PRX или generated C/C++ игры.

## Задача 2. Закрыть реальные Stage 2 PPU/HLE блокеры — ВЫПОЛНЕНО (2026-12-10)
- **Статус:** строгий Stage 2 гейт PASSED: Recomp run `48472986586` на commit `c6bd6e0` —
  SUCCESS: `functions=34537/26860`, `missing=0`, `failed_modules=0`, `TODO=0`, unresolved
  imports=0, SPU `2/2 registered, complete=True`. История фиксов — `PROGRESS.md` (2026-12-10).
- Статический лифтинг не доказывает запуск или проходимость игры.

- **Статус:** последний real run `48350480632` (commit `d329172`) завершился FAIL: EBOOT `TODO=15556`, один failed PPU module, `functions=34537/26860`, `missing=0`, `35` unresolved PPU dependencies и `35` unresolved HLE handlers. SPU inventory `2/2 registered`, `unsupported=0`, `complete=True`.
- **Полный family coverage:** check-run `148469319629` подтвердил 584 buckets, `grouped-TODO=15556`, `module-TODO=15556`, `ungrouped-TODO=0`. 32 крупнейшие семьи имеют подробные агрегаты, ещё 552 отражены compact group/count списком; 6 family annotations длиной не более 3487 символов. Unresolved annotation перечислила 35 оставшихся symbol candidates; candidates не являются handlers. Основные major-prefix суммы остаются `op00=10531`, `op3F=1810`, `op11=634`, `op09=444`, `op01=401`, `op16=351`, `op05=349`, `op13=321`, `op06=278`, `op04=178`, `op1F=102`; вместе с остальными prefix buckets дают все TODO.
- **Reference decode:** Capstone 5.0.7 распознал `108/15556`, не распознал `15448`; global shape `distinct=4018`, `zero=2665`, `max-repeat=2665`. В `op00` aggregate `attn:23`, generic-QEMU exact-pattern count — 15. Ни Capstone recognition, ни QEMU match не доказывают поддержку/семантику PS3 PPU; PPU semantics не менялись.
- **Без адресов:** metrics больше не сериализуют sample addresses для missing functions/continuations, а pipeline error сообщает только counts. Synthetic tests проверяют отсутствие raw address-like значений; API-проверка последнего real run нашла 0 address-like tokens в annotations. Strict gate продолжает проверять counts и не ослаблялся.
- **Текущие блокеры последнего реального run:** `48350480632` подтвердил 35 unresolved dependencies/HLE imports (42 → 36 после учёта шести wired context handlers, 36 → 35 после verified `cellPamf` overlay). Источник pinned `ppu_sysprx.cpp` содержит 45 прямых registrations; scanner локально завершился `complete=True`, allowlist включает только шесть handlers с definition и boot/CMake wiring. Verified `cellPamf` overlay (`tools/hle_overlays.py` + native fixture) добавляет `28B4E2C1` с проверкой generated registration. Два `_sys_process_*spawn` registrations на `crt_ok` намеренно остаются unresolved; generic placeholders и symbol candidates не засчитываются. Run всё ещё FAIL из-за 35 imports и `TODO=15556`.
- **Следующие проверяемые HLE шаги:** исправить/протестировать ABI `cellL10n` только после сверки RPCS3/PS3 API contract; отдельно изучить остальные 35 NIDs. `tools/hle_nid_symbols.json` и `docs/HLE_NID_RESEARCH.md` содержат имена-кандидаты, не доказательство поведения. Не использовать пустые placeholders/фиктивный `CELL_OK` и не менять семантику без подтверждения.
- **Проверки:** CI run `48350480522` успешен; локально полный suite — 64/64 с Capstone и 64/64 без него, включая четыре overlay-теста. YAML, 20 shell blocks, embedded workflow Python, `py_compile`, `git diff --check` также прошли. Recomp run `48350480632` — первый real run после overlay; log/artifact ZIP недоступен (`EOF`), поэтому точные manifest counters не прочитаны. Run не является игровым/ABI-correctness доказательством.
- **Действие по HLE:** исследовать оставшиеся 35 unresolved imports и PPU TODO из evidence-backed источников; реализовывать только проверенное ABI/поведение. Строгий Stage 2 не пройден, поэтому Android Runtime не начинать. Пустые заглушки и фиктивный `CELL_OK` запрещены.
- **Критерии:** строгий gate остаётся без изменений: 100% найденных PPU-функций, ноль TODO/unsupported SPR/потерянных continuations/external targets, полный EBOOT/PRX export/import inventory, полный library/NID dependency graph без неизвестных/неоднозначных/unlinked imports, подтверждённые релокации и полный SPU inventory. Если SPU-кода нет, автоматический PASS запрещён без отдельного подтверждения.
- **При FAIL:** сохранить причины/metadata и обновить `BUGS.md`; не подменять семантику заглушками и не ослаблять gate.
- **Ограничение:** статический кодогенератор не доказывает запуск или проходимость игры.

## Задача 3. Android ARM64 Runtime (Этап 3) — только после подтверждённого Stage 2
Build workflow принимает ID успешного Recomp run с тем же commit и повторно проверяет
manifest строгим гейтом; после этой проверки он пока намеренно FAIL, потому что Runtime,
Gradle-проект и APK ещё не реализованы. QA workflow также не является тестом до появления
APK и реального harness. Не считать статическую проверку Stage 2 играбельностью.

Далее: NDK/arm64-v8a, память, PPU/SPU Runtime, syscalls/HLE, файловая система, таймеры,
аудио, ввод. Реальная сборка `libmain.so` и тестирование на Android.

## Задача 4. RSX → Vulkan (Этап 4)
Команды/состояния, текстуры, шейдеры и кэш; фиксировать корректность изображения и
известные ограничения, не считать компиляцию шейдера доказательством рендера игры.

## Задача 5. Аудио, управление, сохранения, Launcher (Этапы 5–8)
Только рабочие настройки и реальные интеграции. SAF/Direct ISO Access, persistent URI,
64-bit offsets, поддержка ISO ≥7 GB; ISO не копируется в APK.

## Задача 6. QA и замеры
Actions CI/эмулятор + реальное TECNO Spark Go 1: logcat, FPS, Frame Time, CPU/RAM,
скриншоты/логи. APK build или эмулятор не заменяет проверку на целевом устройстве.

## Сохранять память
После каждого фактического этапа обновить `PROGRESS.md`, `TEST_RESULTS.md`, `BUGS.md`,
`BUILD_HISTORY.md` и при необходимости `compat/`; затем commit + push только в текущую ветку.
