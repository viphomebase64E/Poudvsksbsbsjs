# Аудит трёх проектов-ориентиров (2026-12-09)

## 1. ps3recomp — https://github.com/sp00nznet/ps3recomp (MIT)

**Что это:** тулчейн статической рекомпиляции PS3 → нативный C/C++ (PPU + SPU),
Runtime, HLE syscalls, RSX → D3D12/Metal/Vulkan/null бэкенды.

**Ключевые компоненты для нас:**
- `tools/ppu_loader.py`, `ppu_lifter.py`, `find_functions.py` — PPU-лифтинг (`.opd`-seed,
  jump tables, VMX/AltiVec).
- `tools/spu_lifter.py`, `spu_disasm.py`, `extract_spu_images.py`, `find_spu_functions.py` — SPU.
- `tools/prx_analyzer.py`, `nid_database.py`, `unfself.py`, `elf_parser.py` — PRX/NID/decrypt.
- `runtime/ppu/`, `runtime/spu/`, `runtime/memory/vm.h`, `runtime/syscalls/`, `runtime/prx/` —
  Runtime для сгенерированного кода.
- `libs/video/` (`cellGcmSys`, `rsx_*`, `rsx_vulkan_backend`, `rsx_shader_spirv`) — RSX→Vulkan.
- `libs/audio/` (`cellAudio`), `libs/input/`, `libs/filesystem/`, `libs/sync/` — HLE-библиотеки.
- `templates/project/` — шаблон игрового проекта (main.cpp, stubs.cpp, CMake, SPU-регистрация).

**Применимость:** ОСНОВА Этапов 2–4. Используем как пин (D1), не копируем целиком.
Ограничение: retail-игра в самом `ps3recomp` не запускается (только synthetic ELF + host-тесты);
каждая игра требует своего лифтинга и HLE-стабов. Полнота для Ice Age 3 — TBD (Задача 2).

## 2. demons-souls-recomp — https://github.com/timboat/demons-souls-recomp (MIT)

**Что это:** нативный порт Demon's Souls (PS3) на `ps3recomp`: вся игра играбельна,
Android — ранняя фаза.

**Ключевые компоненты для нас:**
- `android/build_so.sh` — кросс-сборка `libmain.so` (arm64-v8a, NDK, `-ffp-contract=off`,
  Vulkan-движок форка (2026-12-10: Runtime SDK = soyjxck fork @7c346c0a), без AVX2/LTO).
- `android/build_deps.sh` — SDL3 + glslang (с SPIRV-Tools) для arm64-v8a, API 31.
- `android/build_apk.sh`, `app/build.gradle` (compileSdk 35, minSdk 31, `arm64-v8a`,
  uncompressed `libmain.so`, 16 KB alignment) — упаковка APK.
- `android/android_main.cpp` — точка входа SDLActivity → boot harness, `des.ini`, RSS-мониторинг.
- `android/app/.../TouchControls.java` — сенсорное управление → `ps3_pad_touch_set`.
- `project/` — пример игрового CMake (PPU scaffold + SPU + stubs).

**Применимость:** ОСНОВНОЙ ориентир Этапов 3, 6, 8 (Android Runtime, ввод, APK).
Не переносим игровые патчи Demon's Souls — только инфраструктуру.

## 3. Resistance2Port — https://github.com/miroslavdanutalexandru-alt/Resistance2Port (MIT; RPCS3-патч GPL-2.0)

**Что это:** нативный порт Resistance 2 (PS3) на `ps3recomp` + патч RPCS3 RSX/Vulkan-рендерера,
FSR 3, launcher, HD UI pack.

**Ключевые компоненты для нас:**
- `project/` — launcher, `port_*` (perf, frametime, mem, OSD, crash), FSR/Vulkan-интеграция.
- `ps3recomp/` (вендоренный снапшот + патчи) — пример работы с апстримом.
- `tools/` — `ppu_hooks.py`, `spu_directhop.py`, `lift_jobmods_base.py`, FSR, shaderscan.
- `THIRD_PARTY_NOTICES.md` — аккуратный учёт лицензий (MIT/GPL-2.0/LGPL/AMD/NVIDIA).

**Применимость:** ДОПОЛНИТЕЛЬНЫЙ ориентир Этапов 4 и 8 (RSX→Vulkan, launcher, perf-мониторинг).
Внимание: его RPCS3-патч — GPL-2.0; если используем, учитываем copyleft. Не копируем целиком.

## 4. Сравнение и вывод

| Ось | ps3recomp | demons-souls-recomp | Resistance2Port |
|---|---|---|---|
| Роль | Тулчейн + Runtime | Android-пример | Графика + launcher |
| Лицензия | MIT | MIT | MIT (+ GPL-2.0 патч) |
| Android | Нет (только POSIX/Win/macOS) | Да (arm64, SDL3, Vulkan) | Нет |
| Vulkan | Да (бэкенд) | Да (через ps3recomp) | Да (через RPCS3-патч) |

**Вывод:** `ps3recomp` (рекомпиляция+Runtime+Vulkan) + Android-инфраструктура из
`demons-souls-recomp` + идеи launcher/perf из `Resistance2Port`. Всё — с проверкой
лицензий и без слепого копирования. Детали — `docs/TECH_PLAN.md`, решения — `DECISIONS.md`.
