# memory.md — состояние рабочей сессии (обновлено 2026-12-15)

## Текущее состояние
D22 («качественный порт») РЕАЛИЗОВАН в рабочем дереве, ещё НЕ закоммичен:
- tools/hle_overlays.py: оверлей REPORTS_GUEST_WINDOW_FILE_OVERLAY
  (cellGcmSys.c, HLE_RUNTIME): label-окно в VM_HLE_INJECT_BASE+0x10000,
  зеркало отчётов label+0x1000+off bound 0x8000 (2048×16) + secondary
  label+0x1400+off при off≥0x7C00 (RPCS3 для idx 2044–2047), GetReportDataAddress
  (_Location) → гостевой EA (idx≥2048→NULL; MAIN=gcm_io2ea(idx*16)),
  GetTimeStamp(оба) без перезаписи now(), VRAM-зеркало localAddress+off БЕЗ
  +0x0E000000 default ON (env GCM_REPORT_LOCAL_MIRROR=0). Control-блок ОСТАЁТСЯ
  +0x2000 (host_posix/rsx_replay/ppu_loader хардкодят), sentinel +0x2F00 тоже.
- Дропнуты 3 Vulkan-оверлея (backend.c/encode.inc/engine.c — подсуммированы
  upstream: s_swap_unturned, s_pipeline_cache); сплайсы закомментированы.
- Перехэшированы 6 оверлеев (ppu_sysprx×2, cellAudio, spu_channels, ppu_fs×2).
- RUNTIME_SDK_REF → e0d1f93c1883d5ac42322f65020948998c94eac2 (workflow).
- Проверки: hle_overlays --target android-runtime /tmp/mtree2 = 29/29;
  pytest 105/105; edat 11/11.

## Немедленные шаги
1. commit (все 4 файла + memory.md) → push → dispatch build-contrast-apk.yml
   (эталонный dispatch с rap_hex).
2. Дождаться APK, выложить Release, прогнать на устройстве.
3. Пользователю — итог сравнения портов (все PS3-рекомп порты, ~30).

## Важное
- Якоря цепочных оверлеев — ТОЛЬКО последовательно + межгрупповое накопление.
- codeload — только ПОЛНЫЙ sha; харнесс-сброс убивает HEAD и /tmp — перекачивать.
- /tmp/mtree (испорчен применением) и /tmp/mtree2 (свежий e0d1f93c) — деревья.
- venv /tmp/contrast-venv пересоздан (tree_sitter jdk4py pyyaml cmake ninja pytest).
- Качество — приоритет №1; без чужих ключей; rap-password pkg_md5 не менять.
