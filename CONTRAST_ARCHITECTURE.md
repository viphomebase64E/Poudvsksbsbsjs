# CONTRAST_ARCHITECTURE.md — архитектура порта Contrast (PS3 NPUB31364) → Android

> Технический план и карта переиспользования инфраструктуры Ice Age 3.
> Статусы — в `CONTRAST_STATUS.md`; совместимость — в `CONTRAST_COMPATIBILITY.md`.

## 1. Целевой APK (Definition of Done, промпт разделы 2 и 15)

Внутри одного APK (arm64-v8a):

1. **Предрекомпилированный ARM64 код Contrast** (PPU/SPU → C/C++ → libmain.so)
   — готовится разработчиком в CI; на телефоне компиляции НЕТ.
2. **Runtime** (общий: soyjxck/ps3recomp fork @7c346c0a — память, потоки,
   syscalls/HLE, ФС, таймеры).
3. **Vulkan-бэкенд RSX** (rsx_vulkan_engine, glslang) — включая механику
   света/теней и Shadow World Contrast.
4. **Аудио** (cellAudio → SDL3/AAudio, низкая задержка, clock-pacing —
   наработки раундов 12–18 Ice Age 3 переиспользуются).
5. **Touch Controls** + **Bluetooth Gamepad** (cellPad host input).
6. **Система запуска**: SAF PKG → проверка → подготовка данных → PLAY.
7. **Настройки/диагностика**: Render Scale 100/85/75/50, FPS-счётчик, качество,
   RAM/GPU-мониторинг, логи.

В APK **нет** авторских игровых активов, полного PKG или данных пользователя (D4).

## 2. Поток пользователя

```
Установка APK → открыть → SELECT GAME (SAF, *.pkg)
  → PkgInstaller.inspect: магия 7F PKG, Content ID, PARAM.SFO (Title ID)
  → quickVerify: NPUB31364 / UP4133-… / 899578848 байт / (MD5 при установке)
  → installAsync: MD5-целостность → таблица файлов → извлечение USRDIR в
    files/game с возобновлением (install-state.json, повторно не перерабатывает)
  → PLAY → ContrastActivity (libmain.so) → игра
```

Ошибки показываются человекским текстом; прерванная установка продолжается.

## 3. Что переиспользуется из Ice Age 3 (и что нет)

| Компонент | Переиспользование | Комментарий |
|---|---|---|
| tools/recompile_game.py, recomp_stats.py, hle_overlays.py, ppu_* | ✅ как есть | Игро-независимый конвейер с гейтом; вход — PKG вместо ISO |
| tools/iso_analyzer.py | ✅ как есть | Остаётся для Ice Age 3; Contrast использует `pkg_analyzer.py` |
| tools/mega_download.py (D2) | ✅ опционально | Для Contrast не обязателен (файл пользователя); механизм сохранён |
| android/native (runtime glue), build_so.sh/build_apk.sh | ✅ адаптация | Логика сборки libmain.so/APK та же; имена путей игры |
| TouchControls.java | 🔶 логика | Перенос техники (стик/кнопки/JNI) в новый UI-стиль — следующий раунд |
| Saves.java, DiagProvider.java | 🔶 логика | Бэкапы/диагностика теми же механизмами, новые имена путей |
| LauncherActivity (Ice Age) | ❌ дизайн | UI Contrast — свой (нуар/ар-деко); взята только техника рисования кодом |
| Installer.java (ISO) | ❌ заменён | `PkgInstaller.java` — PKG вместо ISO (SAF, проверки, resume) |
| Весь `android/` | ❌ не тронут | Контраст живёт в `android-contrast/` (D11) |

## 4. Контейнер PS3 PKG (Contrast-специфика)

Реализации: `tools/pkg_analyzer.py` (CI/анализ) и `PkgInstaller.java`
(устройство) — один алгоритм, закреплённый authority:
`sp00nznet/ps3recomp` @`e85647a3` `tools/pkg_extract.py` (+ psdevwiki «PKG»).

- Заголовок 0x80: magic `7F 'PKG'`, revision, тип (1 = PS3), item_count,
  data-область, Content ID @0x30, QA-digest @0x60, RIV @0x70.
- Таблица записей (0x20/запись) и имена — внутри зашифрованной data-области.
- **finalized** (retail): AES-128-CTR, ключ контейнера PS3_GPKG (публичная
  константа формата), счётчик = big-endian RIV + номер блока → keystream
  seekable, диапазоны читаются без полной расшифровки (важно для 857 МБ).
- **debug** (rev 0): SHA-1-keystream из QA-digest (RPCS3 PKGLoader).
- PSP/PS1 (pkg_type=2) — явный отказ (вне области).
- Безопасность имён: `..`, абсолютные пути, буквы дисков → запись пропускается
  и считается (path traversal невозможен).
- PARAM.SFO (PSF LE) → Title ID/Title/APP_VER; сверка с ожиданиями игры.

**Юр. граница (D14):** расшифровка контейнера файла пользователя — не DRM-обход:
RAP/RIF, подделка лицензий, обход активации/PSN не реализуются и не будут.
SELF/NPDRM (EBOOT) — отдельный закреплённый процесс D8 (fetch_keys/decrypt_self
MIT или on-device equivalent), определяется по реальному файлу.

## 5. Пайплайн сборки (целевой)

```
PKG пользователя (CI-секрет, никогда не в artifacts) → pkg_analyzer.py (Stage 1)
  → decrypt_self (D8, ключи только на runner) → recompile_game.py (PPU+SPU)
  → recomp_stats.py (строгий гейт — НЕ ослаблять) → libmain.so (NDK arm64)
  → android-contrast APK (подпись, zipalign) → Release (без игровых файлов)
```

Для Contrast нужна адаптация `recomp.yml`: вход — PKG (или извлечённые
модули) вместо ISO+MEGA. Секрет — по модели `MEGA_LINK`. Публичный репозиторий
не зависит от приватного; в artifacts — только отчёты/метаданные.

## 6. Производительность (цель, ещё не измерена)

Устройство-цель прежнее: TECNO Spark Go 1 (3 GB RAM). Применяются все
наработки Ice Age 3: prewarm гостевых пайплайнов, дисковый VkPipelineCache,
SUBOPTIMAL-fix, clock-pacing аудио, троттлинг [WAIT], RSX_SCALE дефолт 0.75.
Contrast маленький (PKG 857 МБ) — RAM-бюджет мягче Ice Age 3, но замеры
обязательны; не обещать 60 FPS без измерений.

## 7. Shadow World / свето-тени

Contrast построен на механике теней (проекции, переключение Shadow World).
Ключевые компоненты — RSX-шейдеры (guest programs через glslang) и точность
depth/blend. Проверяется скриншотами на реальном прохождении (список сцен —
в `CONTRAST_COMPATIBILITY.md` после Этапа 4).
