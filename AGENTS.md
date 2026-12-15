# AGENTS.md — постоянные инструкции для AI-агентов

> Читать ПЕРВЫМ в каждой сессии, затем `mid.md`, `PROGRESS.md`, `NEXT_STEPS.md`.
> Общение с пользователем — **только на русском языке**. Технические идентификаторы — как есть.

## 1. Цель проекта

Создать полноценный нативный Android-порт **Ice Age 3 (PS3)** через статическую
рекомпиляцию PPU/SPU в C/C++ (основа — `ps3recomp`, MIT) с собственным Android
Runtime (ARM64, NDK, Vulkan). Не эмулятор, не Wine/Winlator.

## 2. Порядок разработки (строго поэтапно, гейты обязательны)

1. **Этап 1 — Исследование игры**: ISO → Title ID, регион, EBOOT.BIN, PRX, SPU ELF, хеши.
2. **Этап 2 — Полная PPU/SPU-рекомпиляция** через `ps3recomp` + статистика полноты.
   Гейт: без подтверждённой полноты рекомпиляции Android-интеграцию не начинать.
3. **Этап 3 — Android ARM64 Runtime** (NDK, arm64-v8a, потоки, ФС, таймеры, аудио, ввод).
4. **Этап 4 — RSX → Vulkan** (команды, состояния, текстуры, шейдеры, кэш).
5. **Этап 5 — Аудиосистема** (музыка, SFX, 3D-звук, стриминг, низкая задержка).
6. **Этап 6 — Управление** (сенсорный оверлей, стик, настраиваемая раскладка; позже геймпады).
7. **Этап 7 — Сохранения** (оригинальная система + слоты/автсейвы/бэкапы).
8. **Этап 8 — Android Launcher** (обложка, выбор ISO через SAF, настройки, FPS-монитор, диагностика).

## 3. Правила работы

- Не копировать чужие проекты целиком без анализа и проверки лицензий.
- Не выдавать частичную рекомпиляцию за полную; не создавать фиктивные PASS.
- Не заменять отсутствующие функции пустыми заглушками без пометки в `BUGS.md`.
- Не публиковать игровые файлы (ISO, EBOOT, ресурсы) в репозитории и Releases.
- Не хранить пароли/ключи MEGA в публичном репозитории (только GitHub Secrets).
- После каждого крупного этапа: обновить `PROGRESS.md`, `NEXT_STEPS.md`, `TEST_RESULTS.md`,
  при необходимости `DECISIONS.md`/`BUGS.md`/`BUILD_HISTORY.md`, затем commit + push.
- Если файлы памяти противоречат друг другу — сверяться с Git-историей и тестами.
- Не задавать пользователю вопросы, на которые уже есть ответы в памяти.

## 4. Запреты

- Не запускать бесконечные циклы «исправь → тест → исправь» без лимита и отчёта.
- Не обещать 60 FPS / полную совместимость без измерений на реальном устройстве.
- Не ориентироваться только на мощные смартфоны: целевое устройство — TECNO Spark Go 1 (3 GB RAM).
- Не включать игровые ресурсы в APK; ISO остаётся внешним (SAF, Direct ISO Access).

## 5. Команды сборки и проверки

```bash
# Тесты инструментов (локально, без игры)
python3 -m pytest tools/test_tools.py -v
python3 tools/iso_analyzer.py --help
python3 tools/mega_download.py --help
python3 tools/recomp_stats.py --help

# Рекомпиляция — через GitHub Actions; workflow удаляет бинарники с runner:
# Actions → "Recompilation (PPU/SPU)" (или push правок инструментов в рабочую ветку).
# Требуется GitHub Secret MEGA_LINK; не записывайте ссылку/ключ в config, Git или открытый input.
# Локально: сохраняйте игровые файлы только вне Git/APK; задайте MEGA_LINK в приватной shell-сессии:
python3 -m pip install "mega.py==1.0.8"
python3 tools/mega_download.py --url "$MEGA_LINK" --out /tmp/ice-age3/game --filename "Lednikovyj period 3 - E'ra dinozavrov (Russia).iso"
python3 tools/iso_analyzer.py /tmp/ice-age3/game/*.iso --out docs/ISO_ANALYSIS.md --json-out /tmp/ice-age3/iso-report.json --extract-dir /tmp/ice-age3/extracted
```

## 6. Требования к тестированию

- Каждый этап закрывается фактическими результатами в `TEST_RESULTS.md` (не предположениями).
- Эмулятор Android ≠ производительность на TECNO Spark Go 1: нужны тесты на реальном ARM64.
- Собирать logcat, crash-логи, FPS/Frame Time, CPU/RAM, скриншоты.

## 7. Ссылки на память

`mid.md` (архитектура) · `PROGRESS.md` (история) · `NEXT_STEPS.md` (задачи) ·
`DECISIONS.md` (решения) · `BUGS.md` (баги) · `TEST_RESULTS.md` (тесты) ·
`BUILD_HISTORY.md` (сборки) · `docs/AUDIT.md` (аудит) · `docs/TECH_PLAN.md` (план)

## 8. Вторая игра: Contrast (PS3 NPUB31364)

Обязательные файлы Contrast: `CONTRAST_STATUS.md` (статус, блокеры),
`CONTRAST_ARCHITECTURE.md` (план, переиспользование базы),
`CONTRAST_COMPATIBILITY.md` (версии/устройства), `CONTRAST_TESTS.md` (тесты).
Решения D11–D15 (отдельное приложение `android-contrast/`, PKG пользователя
через SAF, граница D14 без RAP/RIF). Не объявлять играбельность до гейта
рекомпиляции; синтетические PKG-тесты ≠ проверка реальным файлом.
