# memory.md (D21)

- **Доставка D21**: коммит `88603fc`, ран **49374454118 SUCCESS (32m32s)**,
  Release **`contrast-beta-88603fc205`** (app-release.apk 244 764 884 B).
  Все SELF-проверки прошли в CI (ia3tool selftest, парный тест, edat-rifkey).

- **D21 (2026-12-14) — OOM 589 МиБ РАЗОБРАН и ИСПРАВЛЕН.** Причина: игра (UE3)
  открывала `COOKEDPS3/COALESCED_INT.BIN.EDAT`, слой edat.c отказывал
  («license type 2 needs a RIF key and none was supplied» — лог err:186–222),
  игра парсила шифротекст (NPD) как данные и запрашивала 589 МиБ (0x24D90000)
  → ENOMEM → своя печать UE3 `OOM 618164224…` и выход. «OOM» — печать ИГРЫ.
- **Фикс**: RIF-ключ владельца (rap_to_rif из ЛИЧНОГО .rap, тот же что D8) —
  `install_iso.cpp` `writeRifkeyFile` (JNI) → `files/exdata/<content id>.rifkey`
  (16 байт, 0600; decryptEbootAsync пишет до дешифровки; ensureRifkeyAsync —
  для уже установленной игры); `android_main.cpp`: `exdata/*.rifkey` →
  `setenv("PS3_RIF_KEY",32hex)`; лаунчер PLAY доводит ключ сам. Контракт
  edat.c: $PS3_RIF_KEY (32 hex) или `<file>.rifkey`; SDAT self-keyed;
  licence 3 — klicensee из кода игры (игрой регистрируется).
- **Тест**: `tools/test_edat_rifkey.c` против РЕАЛЬНОГО edat.c — синтетика,
  оба режима (flags=0 и продовый v4/flags=0x3C как у COALESCED): нет ключа
  → -6; ЧУЖОЙ ключ → block hash -11, выход не остаётся; свой ключ → текст
  совпадает. **11/11 ok**, включён в CI (шаг SELF-проверок).
- **Проверки перед сдачей**: ia3tool selftest+iso-selftest ok; install_iso.cpp
  (Android) syntax ok; java 3/3 ok; pytest **105 passed**; workflow YAML ok.
- **Скриншот «MD5 … не совпадает»** — артефакт СТАРОЙ beta (константа была
  hex .rap); в `af2fa0554a`/новее `PKG_FILE_MD5=DE70FEE3…` (верный) — гейт
  пройдёт. **PromtQ.txt (ТЗ)**: «MD5: D9CF42D8…» = hex .rap = пароль (RAP) —
  `config/contrast.json` pkg_md5 = rap-password, НЕ менять; одна APK, без ПК.
- **Хаос логов после фикса ждать**: первый запуск расшифрует EDAT в .dec-кэш
  (~110 файлов, однократно). Контрольный признак успеха: 0 ENOMEM/OOM,
  ненулевые draws/текстуры.
- Доставлено ранее: Release `contrast-beta-af2fa0554a` (D20: D8 на устройстве,
  раскладка game/PS3_GAME; PKG md5 DE70FEE3…; eboot+exdata). HEAD 1b11b78.
- Эталон ключей (D14/D17): key_vault.cpp/.h@b8ca6d95, пины a2947ff6/d5d0cede
  совпадают → /tmp/selfkeys.json (маскировать); RAP_KEY sha сверен.
  `install_iso.cpp` — общий порт decrypt_self.py (rap_to_rif + PBOX/E1/E2,
  NPD-ветка, ia3_self_decrypt_buffer(…,rap), CLI `self-decrypt --rap`, JNI).
  Парный тест `tools/test_self_npdrm.py` PASS (8332 B, sha d93c4e8a…).
- /tmp не надёжен (сбросы): при сбое —
  `python3 -m venv /tmp/contrast-venv && pip install tree_sitter tree_sitter_java
  jdk4py pyyaml cmake ninja pytest`; zlib: codeload madler/zlib v1.3.1;
  SDK форка: codeload soyjxck/ps3recomp@7c346c0a → /tmp/forktree (симлинк
  deps/ps3recomp для CMake); ia3tool: `g++ -O2 -DIA3_INSTALL_TOOL -o /tmp/ia3tool
  android/native/install_iso.cpp -lz`. Harness-сброс ветки:
  `git fetch origin && git reset --mixed origin/arena/a4450e6a-poudvsksbsbsjs`.
- Правила: ключи/rap/содержимое игры в вывод/git не класть; без
  подтверждённого источника семантику не вводить (D12/D14); «обычные ошибки»
  — по линиям ошибок, не вслепую (указание пользователя); PKG URL — dispatch.
