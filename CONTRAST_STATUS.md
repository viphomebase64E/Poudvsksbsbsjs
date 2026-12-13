# CONTRAST_STATUS.md — статус порта Contrast (PS3 NPUB31364) → Android

> Источник истины по прогрессу Contrast. Обновлять после каждого фактического
> этапа. Ничего не объявлять работающим без проверки. Общий контекст проекта —
> `PROGRESS.md` (Ice Age 3), план — `CONTRAST_ARCHITECTURE.md`.

## Текущее состояние (2026-12-13, сессии 1–2)

**Цель:** готовый APK, куда пользователь ставит СВОЙ Contrast PS3 PKG
(NPUB31364) через SELECT GAME, и запускает игру кнопкой PLAY. Без компьютера,
Termux, ADB и ручной компиляции.

**Главный честный факт:** APK с работающей игрой ЕЩЁ НЕ СОБРАН. Конвейер
рекомпиляции (`recomp-contrast.yml`) доведён до конца и проверен на реальном
PKG (см. ниже), но лифтинг игрового кода остановлен на расшифровке NPDRM:
EBOOT защищён личной лицензией (licence 2), а пользователь отказался передавать
свой .rap. Варианты без передачи файла мне — в «Блокерах».

## Фазы (промпт, раздел 13)

| Фаза | Статус | Что сделано / что блокирует |
|---|---|---|
| 1. Repository Audit | ✅ ВЫПОЛНЕНА | Все memory-файлы прочитаны (AGENTS/mid/PROGRESS/NEXT_STEPS/DECISIONS/BUGS/TEST_RESULTS/BUILD_HISTORY/docs). База Ice Age 3 импортирована из `INurasI/Mancjosgagah` @`f5e12ab`. Замечания: см. ниже. |
| 2. Technical Prototype | 🔶 ЧАСТИЧНО | PKG-инструмент `tools/pkg_analyzer.py` + 13 тестов (синтетические PKG, реального контейнера нет). Проверки на реальном PKG — блокируются отсутствием файла пользователя. PPU/SPU-рекомпиляция Contrast — блокируется тем же (конвейер Ice Age 3 готов и game-agnostic по архитектуре). |
| 3. Native Runtime | ⏳ НЕ НАЧАТА (гейт Этапа 2) | Общий рантайм (soyjxck fork, SDL3, Vulkan, cellAudio, cellPad) переиспользуется без изменений; game-специфичный lift — после Этапа 2. |
| 4. Android Application | 🔶 КАРКАС ГОТОВ | `android-contrast/`: лаунчер SELECT GAME/PLAY со своим дизайном, PkgInstaller (полный PKG-путь), настройки, диагностика. Touch Controls и Gamepad Settings — не перенесены (следующий раунд). |
| 5. Optimization | ⏳ НЕ НАЧАТА | После запуска игры. |
| 6. Final APK | ⏳ НЕ НАЧАТА | После фаз 2–5. |

## Что проверено фактически (сессия 1)

- `pytest tools/test_tools.py` — **89/89** (76 базовых Ice Age 3 + 13 Contrast).
- `tools/pkg_analyzer.py`: разбор finalized/debug PKG, PARAM.SFO, блокеры
  ожиданий, traversal-защита, CLI end-to-end — всё на синтетических фикстурах.
- AES-128 keystream — FIPS-197 KAT + кросс-проверка с pycryptodome.
- Java-исходники `android-contrast/` — tree-sitter синтаксис 4/4 (без javac:
  компиляция против android.jar — в будущем APK-workflow).
- YAML контраст-workflow — валиден.

## Что НЕ проверено (честный список)

- Разбор/установка **реального** NPUB31364 PKG (899 578 848 байт, MD5
  D9CF42D8…) — ни на устройстве, ни в CI. Синтетика ≠ реальный контейнер.
- Ключи/keystream реального retail NPUB-пакета — ожидается «finalized», но не
  подтверждено (первый же SELECT GAME на устройстве покажет; авто-detect
  пробует и debug).
- Расшифровка EBOOT.BIN → EBOOT.elf для NPDRM-версии (нужен key revision
  реального файла; путь D8) — НЕ реализована и НЕ имитируется.
- Рекомпиляция PPU/SPU Contrast, Vulkan-рендер Shadow World, звук, тач,
  геймпад, FPS — всё за гейтом Этапа 2/3.
- Скорость «1–2 минуты до запуска» — НЕ измерена (нет устройства с файлом).

## Блокеры

1. **Лицензия NPDRM для EBOOT (единственный блокер лифтинга).** Реальный PKG
   (URL из задания, только CI, D2) прошёл идентичность: Title ID/Content ID/
   размер 899578848 ровно/PARAM.SFO/EBOOT — подтверждены; MD5 `DE70FEE3…` —
   «файл-вариант» к эталону `D9CF42D8…` (B-017). EBOOT — NPDRM licence 2
   (local): расшифровка требует личный .rap владельца (16 байт). Пользователь
   файл не передаёт («не доверяю»). **Каналы без доверия ко мне:**
   (а) GitHub-secret `CONTRAST_PKG_URL`/`CONTRAST_RAP_URL` — пользователь
   заводит их в Settings→Secrets сам; мой токен читать секреты не может (403,
   проверено); конвейер использует их серверно, маскирует, в артефакты не
   пишет; (б) положить файл в свой Google Drive (коннектор подключён) — я
   возьму его оттуда; (в) если файл пользователя — free-сборка (NPDRM type 3),
   .rap не нужен вообще (достаточно PKG). Обход DRM и поиск чужих ключей
   запрещены условиями проекта и НЕ выполняются.
2. Game-специфичные HLE NID Contrast — таблица уже генерируется (1280
   обработчиков; wired-оверлеи cellMsgDialog/sceNpTrophy прошли self-test);
   добить unresolved-список после успешного лифтинга PPU.

## Следующий раунд (кратко)

1. Дождаться входа от пользователя (секрет/Drive/free-сборка) → прогнать
   `recomp-contrast.yml` до полного гейта Stage 2 → собрать APK
   (`build-contrast-apk.yml`): контрастный лаунчер + PkgInstaller готовы.
2. Параллельно (не блокируется): Touch Controls + Gamepad в `android-contrast/`
   (перенос логики TouchControls из Ice Age 3).
3. После лифтинга: заполнить `compat/contrast_profiles.json` хешами EBOOT/ELF
   и замерить подготовку 1–2 мин на TECNO Spark Go 1.
