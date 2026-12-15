# Технический план: Ice Age 3 PS3 → Android ARM64

## Этап 1. Исследование игры (не завершён до фактического Actions run)
1. Скачать ISO через MEGA-клиент (`tools/mega_download.py`) во временный каталог Actions runner.
2. `tools/iso_analyzer.py`: ISO9660/PVD, корректный PARAM.SFO (Title ID, APP_VER),
   EBOOT.BIN/PRX/SPU-кандидаты, SHA-256 ISO и модулей → Markdown/JSON; выборочно
   извлечь только модули для Stage 2.
3. Определить SELF/fSELF по фактическому key revision; retail SELF расшифровывать
   закреплённым MIT-инструментом во временном каталоге. Ничего не предполагать.
4. Не кэшировать и не загружать ISO/SELF/PRX/C/C++ в публичные GitHub artifacts.

## Этап 2. Полный статический PPU/SPU-лифтинг (строгий гейт)
1. `ppu_loader.py` + `ppu_lifter.py` на EBOOT; `lift_prx.py` на каждый PRX с проверкой
   и применением известных релокаций; `build_spu_workloads.py` на все обнаруженные ELF.
2. Зафиксировать по каждому модулю входной hash, функции, импорты, пропуски, TODO/
   unsupported, unresolved targets, релокации и логи.
3. `tools/recomp_stats.py` принимает только отчёт реального `recompile_game.py`:
   100% найденных функций, ноль TODO/unsupported/потерянных продолжений/external targets,
   полный PPU imports/EBOOT exports/PRX exports dependency graph без unresolved/ambiguous/unlinked imports,
   полный HLE inventory без неизвестных NID, все PRX-релокации проверены, полный SPU inventory,
   ноль ошибок.
4. Ноль обнаруженных SPU ELF не равен доказанному отсутствию SPU-кода — такой результат
   остаётся FAIL до независимого подтверждения. Не снижать порог ради PASS.
5. Даже PASS Stage 2 не доказывает Runtime, запуск/проходимость, графику, звук или FPS;
   это только статическая генерация/проверки. Stage 3 остаётся отдельной работой.

## Этап 3. Android ARM64 Runtime
NDK, `arm64-v8a`, C/C++: память (VM 256 MB), потоки PPU/SPU, syscalls/HLE, ФС (VFS),
таймеры, аудио-интерфейс, ввод. Ориентир: `demons-souls-recomp/android/build_so.sh`
(`libmain.so`, SDL2, `-ffp-contract=off`, Vulkan ON). Без ре-интерпретации CPU-кода.

> **Обновление 2026-12-10 (Runtime SDK = путь C, гибрид).** Lift остаётся на
> сертифицированном пине `sp00nznet/ps3recomp` @ `e85647a3` (оверлеи lifter'
> 4-pair `471c73de→4b384758` и 36 HLE NID пинят его sha; Recom-workflow и
> строгий гейт без изменений). Android-рантайм (C/C++) собирается из форка
> `soyjxck/ps3recomp` @ `7c346c0a` — он поглотил все SDK-фиксы (fiber
> aarch64 по умолчанию на ANDROID, affinity через tid, cellAudio
> `audio_backend_room` ≤4 блоков) и несёт настоящий Vulkan-движок RSX
> (`rsx_vulkan_engine`), fiber-бэкенд aarch64 и SDL3-пад/аудио. ABI генерата
> идентичен (проверено диффом шаблона `ppu_lifter.py`: externs ppu_recomp.h,
> layout function_table, формат ppu_hle_nids.cpp совпадают). Стек зависимостей:
> SDL3 `release-3.4.22` + glslang `vulkan-sdk-1.4.363.0` (ENABLE_OPT=ON,
> с SPIRV-Tools), API 31 (minSdk 31), `ANDROID_STL=c++_shared`
> (+`libc++_shared.so` в APK). Ввод — публичный hook `cellPad_set_host_input`.
> D3-совместимость: Vulkan 1.3-движок генеричен (Mali/Adreno); BC-текстуры на
> Mali без BC — тот же генерический путь декодирования, что у референса.

## Этап 4. RSX → Vulkan
cellGcm/RSX → Vulkan: команды, состояния, текстуры (tiling/swizzle), буферы, VP/FP-шейдеры
(SPIR-V), синхронизация, кэш шейдеров. Проверка: текстуры, свет, тени, прозрачность,
эффекты, анимации, кат-сцены (скриншоты, не только FPS).

## Этап 5. Аудио
Музыка/SFX/окружение, 3D-позиционирование, стриминг, буферы, низкая задержка, контроль RAM.
Синхронизация звука и изображения.

## Этап 6. Управление
Сенсорный оверлей: кнопки, аналоговый стик, настраиваемые позиция/размер/прозрачность,
сохранение раскладки. Позже: клавиатура, Bluetooth-геймпады. Ориентир: `TouchControls.java`.

## Этап 7. Сохранения
Оригинальная система + Android: слоты, автосейвы, бэкапы, восстановление, безопасное хранение.

## Этап 8. Launcher
Обложка, информация об игре, выбор ISO (SAF, Direct ISO Access, 64-bit offsets, ≥7 GB),
проверка файлов, запуск, настройки графики/производительности/управления, сохранения,
FPS-монитор, журнал ошибок, диагностика, проверка обновлений (GitHub Releases, с подтверждением).

## Оптимизация под TECNO Spark Go 1 (3 GB RAM)
- CPU: параллелизм только независимых PPU/SPU-задач, отдельные потоки аудио/графики/загрузки,
  минимум блокировок, без нарушения порядка исполнения.
- GPU: меньше вызовов/копирований, кэш шейдеров, управление памятью GPU.
- RAM: стриминг, переиспользование буферов, контроль кэшей/утечек, обработка OOM.
- Настройки: Performance/Balanced/Quality; Render Scale 100/85/75/50%; FPS 30/45/60/∞;
  VSync, FPS Counter, Frame Time, CPU/GPU/RAM-мониторинг; Dynamic Resolution (авто/ручной,
  min/max scale, целевой FPS, защита от осцилляций, полное отключение).

## QA (GitHub Actions + реальное устройство)
Сборка (C/C++, лифтинг, линковка ARM64, APK, целостность) → эмулятор (установка, запуск,
Runtime, загрузка, графика, ввод, сохранения, аудио) → диагностика (logcat, crash, FPS,
Frame Time, CPU/RAM, скриншоты) → AI QA (лог → причина → модуль → фикс → повтор, с лимитом).
Эмулятор не заменяет замеры на TECNO Spark Go 1.

## Критерии завершения (все 18 из промпта)
PPU/SPU в необходимом объёме; все модули; Runtime ARM64; RSX→Vulkan; запуск; все уровни;
механики; кат-сцены; звук; управление; сохранения; нет блокеров прохождения; полное
тестирование; реальное устройство; измеренные FPS/Frame Time/CPU/RAM; рабочий APK;
актуальная документация и память. Частично работающее — честно перечисляется.
