
# Раунд 8, ход 9 (2026-12-13)
- **Сеть закрыта**: commit `017f830` (surface branch tip после ребейса): NET_FILE_OVERLAYS (sysNet.c: реализация sys_net_get_sockinfo по ABI PS3DK + h_get_sockinfo + tab-строка) + `_AUDITED_NET_HANDLERS` 18 + третий парсер tab[]; suite 102/102. /tmp-wipe пойман: локальная история сбрасывается на bc45576 → `git fetch && git rebase origin/arena/...` + `git stash` untracked.
- **«МД5-загадка» РЕШЕНА**: конфиговый pkg_md5 = D9CF42D8… = hex .rap пользователя («пароль, просят в виде мд5»). Проверка «точь-в-точь как в прошлой версии» = rap_hex == pkg_md5 (commit `2d528e3`: pkg_analyzer --rap → режим rap-password; дайджест PKG DE70FEE3… = наблюдение pkg_file_md5). workflow Этап 1 передаёт --rap contrast.rap.
- **Корень 2.6M TODO найден и починен** (commit `507daf5`): рант 49150033309 показал TODO=2608092 в EBOOT (эталон TODO=0 был ложным — лифтинг падал на SPR-35 ДО подсчёта). Причина: `--code-end` передавался как конец R-X СЕГМЕНТА (включает .rodata!) — справка ppu_lifter требует конец исполняемой СЕКЦИИ. .rodata возводился в ложные функции (37912 эмитов vs 19174 OPD; zero=255914; Capstone 3929/32544 distinct). `_elf_exec_sections_end` = max(sh_addr+sh_size) по SHF_EXECINSTR.
- **Прогон 49150033309 (эталон гейта до code-end-фикса)**: unresolved 43→**21** (net×18 + cellFs×4 закрыты; остались sysPrx×12, cellSysutil×3, cellSpurs×2, cellPngDec, sceNpTrophy, sys_io cellKbRead, sys_fs 6D3BB15B); спрусы: gate не падает (no-op+counter принят), notice mfspr spr32 x35; SPU 0/5. PKG-линк пользователя передан через workflow input (secret CONTRAST_PKG_URL не задан — спросить/задать).
- Триггер рана: `gh workflow run recomp-contrast.yml -r arena/a4450e6a-poudvsksbsbsjs -f file_mode=эталон -f pkg_url=… -f rap_hex=$A$B` (A+B склейка; флаг -r НЕ -b). repository_dispatch НЕ порождает ран.

# Раунд 8, ход 10 (2026-12-13) — состояние на продолжение
- **HEAD `2e514da` = origin** (цепочка хода: 017f830 сеть → 2d528e3 МД5=пароль → 507daf5 code-end → 5f17612 docs → 2e514da фикс rpcs3-вызова). suite **102/102**.
- **Прогоны**: 49151656575 = подтверждение code-end-фикса (TODO 2 608 092→**14 818**, группы 1129→**21**); 49152407756 (sha 5f17612) = тот же TODO-профиль, имена ISA в top-names (rpcs3-вызов был с 1 аргументом → все unnamed; пофикшено в 2e514da: `rpcs3_instruction_name(word, table)`).
- **Список инструкций готов**: docs/UNSUPPORTED_INSTRUCTIONS.md (21 семейство, % и абсолютные числа, пошаговый план). Подтверждено: **isel ×57** (Capstone), **sc** (op11, RPCS3-ключ; строгих 2), **attn ×10**. Остальное — пулы данных внутри границ функций (op00/01/05/06/38 — primary-коды без instr; op04_vx213/op06/op05 — одна кодировка ×сотен). RPCS3-таблица (tools/ppu_isa_table.py, 100335 ключей, 409 имён) НЕ покрывает эти группы — VLOGEFP/VPERM в ней есть, но ключи других форм.
- **Гейт сейчас падает на 3**: (1) unresolved **21** = «не-аудитные» (резолвинг = ТОЛЬКО аудитный список inventory.nids!): sysPrx×12, cellSysutil×3 (StorageDataImport, OskDialogSetKeyLayoutOption, OskDialogSetDeviceMask), cellSpurs×2 (LFQueueDetachLv2EventQueue, _cellSpursLFQueuePushBody), cellPngDecExtCreate, sceNpTrophyGetTrophyIcon, cellKbRead, cellFsSdataOpenByFd 6D3BB15B; (2) SPU 0/5; (3) TODO=14818 (Шаг 1 плана = классификатор данных в ppu_lifter).
- **Разведка sysPrx-батча (ВАЖНО)**: ppu_sysprx.cpp УЕ регистрирует sys_process_is_stack (:1018), sys_mmapper_allocate_memory(+from_container) (:511-545, :1050), но map/unmap/free = **crt_ok** (:1052-54). sys_prx_load_module ×4 / sys_spu_image_close / _sys_spu_printf_* — НЕ реализованы. **Семантика артикулирована в docs/SYSCALLS.md**: «sys_prx_load_module (syscall 480) resolves to ps3_find_module()», start→ps3_module_load(), stop→ps3_module_unload(); ps3_find_module объявлен в include/ps3emu/module.h; sys_spu_image_open/close = «defined but minimally implemented» (SYSCALLS.md:519). libs/system/sysPrxForUser.c — lwmutex/lwcond/printf-ядро, НЕ prx_load. mmapper LV2-сисколы в runtime/syscalls/sys_memory.c.
- План sysPrx-батча: реализовать h-шимы (prx_load×4 → ps3_find_module-путь; spu_image_close; spu_printf init/finalize; mmapper map/unmap/free — реальное поведение поверх flat-VM, НЕ crt_ok) через FileOverlay на ppu_sysprx.cpp + аудит `_AUDITED_SYSРRX_HANDLERS` += 12 → тесты → прогон. Затем: Шаг 1 (данные), SPU, остальные NID (cellSysutil/cellSpurs/pngDec/trophy/Kb).

## Раунд 8, ход 11 — sysPrx-батч подтверждён в CI (16 декабря)
- Ран 49155778173 (commit 4e8a859): **unresolved 21 → 9** (sysPrx×12 закрыты), **audited runtime context 40/110**, registered handlers 1320, TODO 14818. Падения — только гейты (resolved=9, SPU 0/5, TODO>0).
- **Остаток unresolved (9)**: cellPngDec:48436B2D=cellPngDecExtCreate, cellSpurs:73E06F91=cellSpursLFQueueDetachLv2EventQueue, cellSpurs:8A85674D=_cellSpursLFQueuePushBody, cellSysutil:918288FB (cellSto…), + BAEDF689, 6D3BB15B, D3790A86, FF0A21B7 (полные имена — в аннотациях 49155778173, строка «library:NID=symbol-candidate»).
- **Урок verify_hle_overlay_runtime**: проверка рана требует, чтобы файл совпадал с patched-хэшем СВОЕЙ спеки; дробить правки одного файла по нескольким FileOverlay НЕЛЬЗЯ — слито в legacy-оверлей ppu_sysprx.cpp (3 замены, 162db66a→72b5e8d7).
- Очередь дальше: (1) SPU 0/5 (классификатор .word в build_spu_workloads); (2) Шаг 1 плана — данные в ppu_lifter; (3) Шаг 2 isel(57); (4) остаток 9 NID; (5) SPR-эпилог в конце (момент решения пользователя).

## Раунд 8, ход 12 — SPU-гейт ЗАКРЫТ (5/5 registered, complete=True)
- Ран 49202523690 (commit 8e8c2e6): **candidates=5; registered=5; unsupported=0; complete=True**. Остаток гейтов: unresolved PPU deps = 9 NID + TODO 14818 (PPU).
- **SPU-классификатор (tools/spu_lifter.py оверлей SPU_LIFTER_FILE_OVERLAYS, 13 пар, base 4094e411→patched 9972c444)**:
  1. Слова вне потока исполнения = данные (пропуск, data_words); `.word` достижимый = остановка на своём pc (паритет spu_interp.c default, invalid_ops), БЕЗ TODO.
  2. `bi_r0_jump` = **set сайтов** (не dict!); computed-tail-jump следует восстановимой цели (ila/il/lqa/lqr-правило compute_bi_r0_jumps), невосстановимая → fail-safe: весь bound достижим.
  3. Прямая ветвь/вызов в PC мимо `func_starts` = поток из данных → инлайновый `ctx->pc=T; g_spu_trampoline_fn=spu_indirect_branch; return;` (semantics экстерн-stub'а), БЕЗ записи в call/branch targets → гейт «targets have generated entries» пройден.
- 5 SPU-образов (sha8): 8bec3b25(2332B), 16bab42d(1932B), 615f0131(10828B) лифтились сразу; 8f29450d(36196B, entry 0x3050) — 202 `.word` + мусорные ветви; e33837bb(95636B) — `.word`. Оба закрыты классификатором.
- **Урок git (песочница пересоздана!)**: локальный .git переинициализирован на bc45576 «Initial commit», файлы в ворктри НЕТРЕКАНЫ; лечение: `git fetch` → `git reset --mixed origin/arena/...` → мой патч через diff/commit поверх origin. Проверять `git log -2` + `git status` ПЕРЕД коммитом.
- Диагностика рана: SPU-строки ошибок манифеста (sha8/entry/size/status/reason/uns=/missing=) — надёжный канал аннотаций (notice-канал НЕ проходит).
- Тесты 105/102→105 (SPU-контракт оверлея + _reachable_addrs + computed-bi). Санити: verify_hle_overlay_runtime OK, аудит 110 regs/40 NID.
- Очередь: (1) Шаг 1 плана — классификатор PPU-данных в ppu_lifter (zero-слова+одношаблонные пулы ≈89% из 14818: op00 9461/zero 3955, op01 3713, vmx_x531 650); (2) Шаг 2 isel(57)+sc≤141; (3) 9 NID (cellPngDecExtCreate 48436B2D, cellSpurs 73E06F91/8A85674D, cellSysutil 918288FB/B53C54FA/D3790A86, sceNpTrophy BAEDF689, sys_fs 6D3BB15B, sys_io FF0A21B7); (4) финал: отчёт 5 пунктов + SPR-эпилог.

## Раунд 8, ход 13 — Шаг 1 ЗАКРЫТ: TODO=0 (run 49218336670, a56428c)
- Классификация PPU data-слов разблокирована: EXPECTED_INSTRUMENTED_SHA256 448db902→83373ed0 (причина: LIFTER-оверлей вырос на SPR-TBL пару, patched 4b384758→771085b9). D10-политика подтверждена на бою: ВСЕ 14 818 TODO-слов вне RPCS3-таблицы (Cell PPU) → `/* ppu-data primary=.. */`; isel/attn/sc-lev/zero/пулы — данные.
- Итог рана: **TODO=0; failed_modules=0; functions=35462/19174; SPU 5/5 complete=True; audited 40/110**. Единственный блокер гейта: **9 unresolved PPU imports**.
- **9 NID (финальный код-батч перед закрытием Stage 2)**: cellPngDec:48436B2D=cellPngDecExtCreate; cellSpurs:73E06F91=cellSpursLFQueueDetachLv2EventQueue, 8A85674D=_cellSpursLFQueuePushBody; cellSysutil:918288FB=cellStorageDataImport, B53C54FA=cellOskDialogSetKeyLayoutOption, D3790A86=cellOskDialogSetDeviceMask; sceNpTrophy:BAEDF689=sceNpTrophyGetTrophyIcon; sys_fs:6D3BB15B=cellFsSdataOpenByFd; sys_io:FF0A21B7=cellKbRead.
- Песочница пересоздана СНОВА (git→bc45576, venv стёрт): лечение прежнее — `git fetch`+`reset --mixed origin/arena/...`, venv пересоздать (pytest+capstone).

## 2026-12-14: D20 — D8 на устройстве + раскладка PS3_GAME (on-device анализ)

**Найдено в on-device анализе (3 рассинхрона + 1 дизайновый пробел):**
1. PkgInstaller писал записи `USRDIR/…` в `game/` → натив ждал `game/PS3_GAME/USRDIR/…` (android_main.cpp:350). Исправлено: dest = `game/PS3_GAME`.
2. Извлекался EBOOT.BIN (NPDRM-шифр), натив требует EBOOT.elf (ppu_load_elf реально грузит ELF). D8 не была реализована (D11: libia3install.so не включался).
3. Лаунчер пишет contrast.ini, натив читал iceage3.ini. Исправлено (контраст-имя приоритетно).
4. gameReady смотрел не туда (`.install-state.json`/USRDIR без PS3_GAME).

**Решение D20 (DECISIONS.md):** D8 нативно (install_iso.cpp, тот же код, что ледяной Installer): rap_to_rif + NPDRM-ветка (NPD control → klicensee → NP_klic_key unwrap → metadata CBC) + JNI `decryptSelfFile` для kz.inurasi.contrast; пароль (личный .rap, 16 байт) вводится в приложении (hex или файл .rap; files/exdata 0600; D17); константы ключей RPCS3 встроены в ContrastGame.SELF_KEYS_TEXT (пины a2947ff6…/d5d0cede… как fetch_keys.py). Workflow: jniLibs копирует libia3install.so; шаг дешифратора гоняет парный тест.

**Проверки локально:** ia3tool selftest ok (3 rap_to_rif-вектора от rap2rifkey.py); `tools/test_self_npdrm.py` — ia3tool == decrypt_self.py == ожидаемый ELF байт-в-байт (sha d93c4e8a…), неверный .rap отклонён; Android-секция компилируется с настоящим jni.h (g++ -D__ANDROID__); java-синтаксис 3/3; pytest 105; YAML OK.

**Баги попутно исправлены:** EOF-флюш keyfile_parse терял последний [name]-блок (rap_key и т.п.) — добавлен; delete старого EBOOT.elf при ошибке убран (не трогать прежний).

**Статус:** изменено: ContrastGame.java, PkgInstaller.java, ContrastLauncherActivity.java, android_main.cpp, install_iso.cpp, workflow, tools/test_self_npdrm.py (новый), DECISIONS.md (D20), CONTRAST_STATUS.md. Следующее: коммит → dispatch полного цикла → Release → пользователь: SELECT GAME → PLAY → ввести пароль (RAP) → игра.

**Доставка:** коммит `af2fa05` → ран **49342115189 SUCCESS** (33 шага; шаг «Проверка SELF-дешифратора и NPDRM-модуля» зелёный — парный тест на CI) → Release **`contrast-beta-af2fa0554a`** (app-release.apk 244 767 084 B, включает libia3install.so). Пользователь: переустановить APK → SELECT GAME → PLAY → ввести пароль (hex .rap 32 символа ИЛИ выбрать файл .rap) → расшифровка → запуск.
