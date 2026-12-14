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

## Блокеры (обновлено, раунд 8 — лицензия СНЯТА)

**Лицензия NPDRM решена (2026-12-13, раунд 8):** пользователь передал .rap
hex-значением из строки PSN-базы (канал `rap_hex`, 32 hex = 16 байт;
`D9CF42D8E7F824C4730304BA54F095DE` — это RAP, а НЕ MD5). Прогон
`49126071419`: `расшифровка SELF: OK` → `ppu_loader: OK` → `ppu_lifter: OK`;
PKG подтверждён (MD5 файла `DE70FEE3…`, 3/3 загрузок; эталон в конфиге не
менялся). Обход DRM не выполнялся: только пользовательский .rap через
MIT-upstream rap2rifkey (D17). Отдельный файл .rap не требуется и не
запрашивается.

**Текущий фронт — строгий гейт Stage 2 (3 задачи, все с реальными именами):**

1. **PPU: 35× `mfspr r0, spr32`** — единственный неподдержанный операнд.
   SPR 32 — НЕ стандартный PPU-регистр (нет в ISA-таблицах AIX/Linux/NetBSD;
   RPCS3 не реализует `__mfspr_32`); mftb/mftbu (268/269) закрыты (включая
   raw-кодировки mfspr/mtspr TBL/TBU, оверлей раунда 8). Требуется
   подтверждённая семантика SPR 32 (CBEA/LV2-документация) — фиктивные
   значения запрещены.
2. **SPU inventory 0/5** — `spu_8f29450d88…` (642 fns) с 202× `.word`,
   `spu_8bec3b251e…` (24 fns). Требуется классификация/закрытие `.word`.
3. **Unresolved PPU HLE NIDs: 43 → 39 после cellFs-батча.** Все 43 имени
   восстановлены и хэш-валидированы (sha1-preimage = доказательство имени,
   `hle_nid_symbols.json`, +43 записи, источник `nid-hash-match`):
   sys_net=18 (полный BSD-стек: socket/bind/connect/listen/accept/send/recv/
   sendto/recvfrom/getsockname/getsockopt/setsockopt/socketclose/socketselect/
   inet_addr/gethostbyname/_sys_net_errno_loc/sys_net_get_sockinfo),
   sysPrxForUser=12 (sys_prx_load_module×4, sys_mmapper×4, sys_process_is_stack,
   sys_spu_image_close, _sys_spu_printf_initialize/finalize), sys_fs=5
   (cellFsRmdir/SdataOpen/SdataOpenByFd/Fsync/Utime), cellSysutil=3
   (cellStorageDataImport, cellOskDialogSet{KeyLayoutOption,DeviceMask}),
   cellSpurs=2 (LFQueue{DetachLv2EventQueue,_PushBody}), cellPngDec=1
   (cellPngDecExtCreate), sceNpTrophy=1 (sceNpTrophyGetTrophyIcon), sys_io=1
   (cellKbRead). Аудит ppu_fs_register (раунд 8) закрыл 4 из 5 sys_fs
   (реальные cellFsRmdir/cellFsUtime вместо фиктивных CELL_OK; cellFsSdataOpen
   и cellFsFsync подтверждены). Остальные 39 — реальные обработчики через
   оверлеи (libs/network/sysNet.c, libs/system/sysPrxForUser.c и др.);
   заглушки `hle_net_zero`/`hle_net_wouldblock`/`crt_ok` и однострочные
   `CELL_OK`-тела аудит отвергает.

## Следующий этап (обновлено 2026-12-16)

1. ~~SPR 32~~ — РЕШЕНО (D19): 35 слов `mfspr r0, spr32` — данные в не-кодовом
   хвосте R-X сегмента (исчезли после `--code-end`; SPR=0 в ране 49151656575);
   подтверждённой семантики SPR 32 не существует (CBEA/RPCS3/QEMU/Linux) —
   фиктивные значения не вводились, fail-closed гейт остаётся.
2. ~~Сетевой батч (18 BSD)~~ — выполнено (017f830).
3. ~~SPU: классификатор `.word`~~ — выполнено (8e8c2e6; inventory 5/5).
4. **Гейт Stage 2 ЗАКРЫТ (ран 49230031490, SUCCESS: TODO=0, unresolved=0,
   SPU complete)** → Stage 3: workflow `build-contrast-apk.yml` (2026-12-16)
   — полный цикл recomp gate → libmain.so (форк soyjxck@7c346c0a) →
   подписанный APK android-contrast/. Отчёт — после полного завершения (5 пунктов).
   (`build-contrast-apk.yml`): контрастный лаунчер + PkgInstaller готовы.
2. Параллельно (не блокируется): Touch Controls + Gamepad в `android-contrast/`
   (перенос логики TouchControls из Ice Age 3).
3. После лифтинга: заполнить `compat/contrast_profiles.json` хешами EBOOT/ELF
   и замерить подготовку 1–2 мин на TECNO Spark Go 1.
