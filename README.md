# PS3 → нативные Android ARM64-порты (Ice Age 3 · Contrast)

Полноценные нативные порты PS3-игр на Android через статическую рекомпиляцию
PPU/SPU в C/C++ и собственный Runtime с Vulkan. Это **не** эмулятор PS3,
не Winlator/Wine и не запуск оригинального ELF в эмуляторе.

## Contrast (PS3, NPUB31364) — в работе

Вторая игра на общей базе: `android-contrast/` + `tools/pkg_analyzer.py`.
Пользователь ставит готовый APK и выбирает СВОЙ PS3 PKG через SELECT GAME →
автоматическая проверка (NPUB31364/Content ID/размер/MD5) → PLAY. Игровые
данные в APK/Git/Releases не входят. **Статус и честные блокеры —**
`CONTRAST_STATUS.md`; архитектура — `CONTRAST_ARCHITECTURE.md`;
совместимость — `CONTRAST_COMPATIBILITY.md`; тесты — `CONTRAST_TESTS.md`.

## Ice Age 3 (PS3) — базовый проект

> Статус: **Этап 2 завершён — строгий Stage 2 гейт PASSED** (Recomp run `48472986586`
> на commit `c6bd6e0`, 2026-12-10): PPU `functions=34537/26860, missing=0,
> failed_modules=0, TODO=0`, все PPU-импорты сопоставлены зарегистрированным HLE
> handlers (unresolved=0), SPU inventory `2/2 registered, complete=True`. CI run
> `48472986571` успешен. **Этап 3 (Android) завершён** (run `48510711091` @ `4ef3e04`,
> 2026-12-10): гейт-трансфер → lift → SDL2+glslang arm64 → NDK `libmain.so` → подписанный
> APK → Release `beta-4ef3e04d87` (`app-release.apk`, 95.8 MB). Bionic-фиксы рантайма
> оформлены verified content-hash оверлеями (cellFiber без ucontext, sched_setaffinity);
> символьный sweep vs bionic export set подтвердил полноту. Запуск на устройстве
> (TECNO Spark Go 1) — следующий проверяемый шаг. **Этапы 6–8 реализованы**
> (2026-12-10, релизы `beta-534c690eaf` / `beta-b243342738`): сенсорное управление
> (TouchControls → cellPad порт 0, редактор раскладки, opacity), бэкап/восстановление
> сохранений (Saves), launcher со статусом файлов, настройками iceage3.ini и
> диагностикой лога. Этап 4 (RSX→Vulkan) интегрирован в сборку
> (`PS3RECOMP_RSX_VULKAN=ON`, релиз `beta-fe7cd58113`) и Этап 5 — Android-опыт
> звука в фоне (cellAudio drop-оверлей, релиз `beta-af4c5bb737`). Итого 5 verified
> SDK-оверлеев (fiber, affinity, pad-touch, audio-bg) + 36 HLE-оверлей Stage 2.
> Всё собрано в подписанных APK; проверка на устройстве впереди.
>
> Путь от baseline `48350480632` (TODO=15556, 35 unresolved): verified HLE overlays
> (cellPamf, cellL10n, mcrfs, cellSail 24 NID, cellResc/cellGcmSys/cellSaveData,
> sysPrxForUser + 6 audited ctx handlers, cellMsgDialog, sceNpTrophy) — 36 overlay
> NID, 1280 generated handlers + 6 audited runtime context handlers, 93 модуля;
> лифтер-фикс «потерянных продолжений»; gcc-14 fixture-фикс. Детали — `PROGRESS.md`
> (2026-12-10). Статический лифтинг и компиляция не доказывают запуск, проходимость
> или корректность графики/звука; beta APK — для реального тестирования на
> TECNO Spark Go 1.
>
> ISO, SELF, PRX и generated C/C++ не хранятся в Git. MEGA link/key остаются только
> в GitHub Secret `MEGA_LINK`.

## Быстрый старт (для будущих AI-агентов и разработчиков)

1. Прочитайте `AGENTS.md`, затем `mid.md`, `PROGRESS.md`, `NEXT_STEPS.md`.
2. Workflow **Recompilation (PPU/SPU)** запускается при изменениях инструментов в
   рабочей ветке; после появления workflow в `main` его можно запускать вручную.
   Для запуска требуется GitHub Actions secret `MEGA_LINK`; ссылка и ключ не хранятся
   в публичном репозитории или в открытых workflow inputs.
3. В Actions публикуются только отчёты и статистика. ISO, SELF, PRX и сгенерированный
   игровой C/C++ не сохраняются как артефакты и удаляются с runner.

## Структура

| Путь | Назначение |
|---|---|
| `AGENTS.md` | Постоянные инструкции для AI-агентов |
| `mid.md` | Подробная техническая память |
| `PROGRESS.md` / `NEXT_STEPS.md` / `DECISIONS.md` | История, задачи, решения |
| `BUGS.md` / `TEST_RESULTS.md` / `BUILD_HISTORY.md` | Баги, тесты, сборки |
| `docs/AUDIT.md` | Аудит ps3recomp / Demon's Souls Recomp / Resistance 2 Port |
| `docs/TECH_PLAN.md` | Технический план по этапам 1–8 |
| `docs/ISO_ANALYSIS.md` | Шаблон; фактические metadata доступны только в Actions artifact |
| `docs/MEGA_DOWNLOAD.md` | Как работает загрузчик MEGA |
| `tools/mega_download.py` | MEGAcmd/`mega.py`: декодирование MEGA, MAC + SHA-256 |
| `tools/iso_analyzer.py` | Потоковый ISO-анализ: PARAM.SFO, модули, хеши, выборочное извлечение |
| `tools/recompile_game.py` | PPU/SPU-лифтинг, SELF/PRX, журнал проверок (Этап 2) |
| `tools/recomp_stats.py` | Строгий гейт: PPU/SPU, PRX dependencies, ноль TODO/unlinked imports/неизвестных HLE NID |
| `config/game.json` | Метаданные игры; MEGA link/key задаётся только через GitHub Secret |
| `compat/` | Профили совместимости по версиям диска |
| `android/` | Android-часть (открывается после гейта рекомпиляции) |
| `.github/workflows/` | Unit-тесты инструментов и workflow анализа/лифтинга |

## Целевое устройство

TECNO Spark Go 1: ARM64, Android 14 Go Edition, 3 GB RAM, 64 GB storage.
Оптимизация под слабые устройства — приоритет, а не «мощные флагманы».

## Лицензии

- `ps3recomp` — MIT (Ned Heller / sp00nznet).
- `demons-souls-recomp` — MIT (см. его LICENSE).
- `Resistance2Port` — MIT для собственного кода; RPCS3-патч внутри — GPL-2.0.
- Игровые файлы Ice Age 3 **не** входят в репозиторий и не публикуются в Releases.
