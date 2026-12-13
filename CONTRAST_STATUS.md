# CONTRAST_STATUS.md — статус порта Contrast (PS3 NPUB31364) → Android

> Источник истины по прогрессу Contrast. Обновлять после каждого фактического
> этапа. Ничего не объявлять работающим без проверки. Общий контекст проекта —
> `PROGRESS.md` (Ice Age 3), план — `CONTRAST_ARCHITECTURE.md`.

## Текущее состояние (2026-12-13, сессия 1)

**Цель:** готовый APK, куда пользователь ставит СВОЙ Contrast PS3 PKG
(NPUB31364) через SELECT GAME, и запускает игру кнопкой PLAY. Без компьютера,
Termux, ADB и ручной компиляции.

**Главный честный факт:** APK с работающей игрой ЕЩЁ НЕ СОБРАН. Игра Contrast
не рекомпилирована: это требует реального PKG пользователя в CI (Этап 2,
как у Ice Age 3). Ниже — что реально сделано и проверено в этой сессии.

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

1. **Нужен реальный PKG пользователя** (его собственный) для Этапа 1/2:
   либо on-device SELECT GAME + экспорт метаданных, либо CI-секрет с
   PKG-ссылкой (по модели MEGA_LINK; сам PKG никогда не публикуется).
2. **Расшифровка SELF NPUB31364** — определить key revision по реальному
   EBOOT и подключить закреплённый инструмент D8.
3. Game-специфичные HLE NID Contrast — после первого Recomp-прогона (список
   unresolved придёт из гейта, как у Ice Age 3).

## Следующий раунд (кратко)

1. Touch Controls + Gamepad в `android-contrast/` (перенос логики TouchControls).
2. Подготовить `recomp-contrast.yml` (адаптация recomp.yml: PKG вместо ISO).
3. Первый реальный прогон Stage 1 на файле пользователя → заполнить
   `CONTRAST_COMPATIBILITY.md` фактическими EBOOT/модульными хешами.
