# memory.md — состояние рабочей сессии (обновлено 2026-12-15)

## Текущее состояние
**D22 ДОСТАВЛЕН**: ран **49464475442 SUCCESS (47m32s)** → Release
**`contrast-beta-27a4c3612b`** (app-release.apk 246 130 948 B) = качественный
порт: рантайм soyjxck/ps3recomp **e0d1f93c** (Android #9–#12, RSX_QUERY_ASYNC,
warm-up, vm_watch) + фикс гостевого окна отчётов 2048×16 (корень чёрного
экрана UE3: индексы 2044–2047 отбрасывались → нули → мир вычищался).
Ветка: 27a4c36 (шим-глюи) поверх 3f30a21 (D22) поверх c9ce759 (memory).

## Ключевые решения (D22, см. DECISIONS.md)
- label-окно GCM: VM_HLE_INJECT_BASE+0x10000 (низ занят: control +0x2000,
  sentinel +0x2F00, таблицы +0x3000/+0x5000, gvars +0x4800, msgdialog +0x4900);
  **control остаётся +0x2000** — хардкод в host_posix.c/rsx_replay.c/ppu_loader.cpp.
- зеркало: primary label+0x1000+off bound 0x8000 + secondary label+0x1400+off
  при off≥0x7C00 (RPCS3, idx 2044–2047); интерлив N=M+64 исключён.
- GetReportDataAddress(_Location) → гостевой EA (idx≥2048→NULL; MAIN=gcm_io2ea);
  GetTimeStamp(оба) — чтение без перезаписи; VRAM-зеркало localAddress+off
  БЕЗ +0x0E000000, default ON (env GCM_REPORT_LOCAL_MIRROR=0).
- Дроп 3 Vulkan-оверлеев (upstream подсуммировал: s_swap_unturned, s_pipeline_cache).
- **android/native/dod3_host_glue.c**: 4 хост-глюи рантайма (dod3_linux_data_dir,
  dod3_android_native_lib_dir, dod3_android_sgsr2_supported=0,
  adrenotools_open_libvulkan=NULL) — без них линковка libmain.so падала.
- RUNTIME_SDK_REF=e0d1f93c1883d5ac42322f65020948998c94eac2.

## Сравнение портов
CONTRAST_PORT_COMPARISON.md: ~30 PS3-рекомп портов; мы — 2-й UE3-порт в мире
(после dod3-recomp) и ЕДИНСТВЕННЫЙ с мобильным сценарием «одна APK →
SELECT GAME → PKG → PLAY». dod3-recomp = сосед по рантайму и источник истины.

## Follow-up (D23, не блокеры)
- warm-up rsx_warmup_set_blocking (config/schema rsxWarmup) — против чёрного
  первого кадра после загрузки; требует rootfs/ini.
- Кнопка PS3RECOMP_VK_ROT в TouchControls — теперь пустышка (upstream
  авто-детект пре-ротации); убрать/переименовать.
- Прогон на устройстве contrast-beta-27a4c3612b — проверить, что чёрный экран
  загрузки исчез (ожидание: мир рисуется, окклюзия живая).

## Немедленные шаги
1. Доставить пользователю итог + APK (contrast-beta-27a4c3612b) + сравнение.
2. Ждать прогон на устройстве; если обрыв/глюк — новый класс диагностики.

## Важное (постоянно)
- Якоря цепочных оверлеев — ТОЛЬКО последовательно + межгрупповое накопление.
- codeload — только ПОЛНЫЙ sha; харнесс-сброс убивает HEAD и /tmp — перекачивать.
- venv /tmp/contrast-venv (tree_sitter jdk4py pyyaml cmake ninja pytest).
- Качество — приоритет №1; только ключи владельца (D21); pkg_md5=rap-password
  не менять; пошаговые dispatch-параметры — в DECISIONS.md/memory (A+B).
- **(2026-12-15, вечер) `27a4c36` ОТВЕРГНУТ («қара экран әлі»); делать по образцу РАБОЧЕГО порта Ice Age 3 (github.com/INurasI/Mancjosgagah). D23: fail-closed EDAT (edat_resolve→NULL, 3 двери ФС→ENOENT), RIF-ключ ДО старта SDL (ContrastActivity, синхронно из .rap), stderr-статус; пин рантайма = форк 7c346c0a (база Ice Age 3). Сравнивать с любыми портами; качество №1.**
- **(2026-12-15, ночь) D23 дәлелденді (конфиг расшифровался, OOM жоқ) — бірақ ойын SPU-стартта тұрып қалды (тапсырма WAIT_SIGNAL, dispatch-сигнал жоқ). D24: dispatch-сигнал (SPURS_START_BIT) + LFQueue empty→non-empty wake + join-лог + contrast.dbg диагностика құбыры. «Көшіріп ал» сұрағына жауап: қозғалтқыш бірдей (7c346c0a), айырма ~1000 жол = EDAT/импорттар/отчёты; тұрып қалу ортақ кемшілікте.**
