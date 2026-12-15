# Android-часть (Этапы 3, 6, 7, 8)

> Статус: **Stage 3 реализован** (Строгий Stage 2 гейт PASSED 2026-12-10, run
> `48472986586`; D3-гейт открыт). Сборка — workflow `Android beta build (Stage 3)`:
> он принимает ID успешного Recomp run с тем же commit, повторно проверяет
> strict gate, делает свежий lift и собирает `libmain.so` (NDK arm64-v8a) и
> подписанный APK. Игровые бинарники (ISO/SELF/PRX/generated C/C++) остаются
> на runner'е и удаляются в конце; наружу идёт только APK/метаданные.

## Что здесь

- `native/` — native-проект, vendored из pinned `ps3recomp/templates/project`
  @ `e85647a3` (main.cpp `b103a91c…`, stubs.cpp `9dc48126…`, port_extension
  `a6e82601…/a503919a…`, guest_arena.h, cmake/PortExtensions.cmake) + адаптация
  под Android: на Android таргет — SHARED-библиотека `main` (libmain.so),
  вход через SDL_main (`android_main.cpp`), `main.cpp` компилируется с
  `-Dmain=game_main`; на остальных хостах — обычный исполняемый файл шаблона.
  С Runtime SDK = форк soyjxck `7c346c0a` (см. ниже) `main.cpp` также несёт
  ветку present-бэенда движка (`PS3RECOMP_VULKAN_ENGINE_SDL`):
  `rsx_vulkan_engine_init` + `rsx_draw_engine_present_buffer` — реальный
  рендер; конфигурация падает, если движок не собрался (чёрный экран
  недопустим молча). Проверено host-smoke сборкой: полный граф
  (runtime + SDL2 + HLE-таблица 1280 handlers + synthetic lift) линкуется
  gcc 12/cmake 4.5/ninja 1.13 (на pinned SDL2-стеке; под форк-рантайм —
  та же структура графа с SDL3/glslang из prefix).
- `android_main.cpp` — Android-хост: каталоги приложения
  (`Android/data/kz.inurasi.iceage3/files`), drives (`hdd0/hdd1/gamedata/no_flash`),
  env рантайма (`PS3_TITLE`, `PS3_NO_SAIL=1`, Vulkan/SPU-SPIRV-кэш), опциональный
  `files/iceage3.ini` (KEY=VALUE), логи запуска в `files/logs/`, thread VmHWM/VmRSS
  в logcat (tag `IceAge3`).
- `env.sh`, `build_deps.sh`, `build_so.sh`, `build_apk.sh` — NDK-сборка.
  Ориентир: `demons-souls-recomp/android/` @ `50e2e9af` (MIT).
- `app/` — Gradle-проект APK (SDL3's `SDLActivity` + `IceAge3Activity`).
  Java-сторона SDL (`org.libsdl.app`) копируется из исходников SDL
  `build_deps.sh`'ом — не хранится в репозитории (D4: сторонние исходники
  остаются внешними).

## Сборка (локально, Linux/macOS/Windows-GitBash)

```sh
# 1. lift игры (Stage 2) — tools/recompile_game.py, результат: <out>/recompiled
# 2. зависимости для arm64 (SDL3 3.4.22 + glslang vulkan-sdk-1.4.363.0,
#    API 31): Android-рантайм собирается из форка soyjxck/ps3recomp
#    @ 7c346c0a (поглотил все SDK-фиксы; Vulkan-движок RSX, fiber aarch64,
#    SDL3-пад/аудио) — чекаут в deps/ps3recomp-runtime или IA3_RUNTIME_SDK;
#    lift остаётся на сертифицированном sp00nznet-пине e85647a3
#    (ABI генерата идентичен, проверено диффом шаблонов ppu_lifter).
android/build_deps.sh
# 3. libmain.so (нужен NDK; JAVA_HOME для gradle):
android/build_so.sh --recomp <out>/recompiled --spu "<elf;elf;...>"
# 4. APK:
android/build_apk.sh                # debug-подпись
android/build_apk.sh --release-sign # release-подпись (IA3_KEYSTORE/PASS/ALIAS или свежий keystore)
```

## Сборка в CI

`Actions → Android beta build (Stage 3) → Run workflow`:
`recomp_run_id` — ID успешного Recompilation (PPU/SPU) run **этого же commit**;
`release=true` дополнительно создаёт GitHub Release `beta-<sha>` с APK.
Подпись: секреты `IA3_KEYSTORE` (base64 PKCS12/JKS), `IA3_KEYSTORE_PASS`,
`IA3_KEY_ALIAS` — или ephemeral keystore, сгенерированный в runner'е (ключ
меняется от сборки к сборке, если секреты не заданы).

## На устройстве (Этапы 6–8)

- **Запуск:** приложение открывает launcher (статус игровых файлов, «Играть»,
  настройки, сохранения, диагностика). Настройки пишутся в `files/iceage3.ini`
  и применяются при следующем запуске игры: `PS3_VERBOSE`, `SPU_INTERP_UNLIFTED`,
  `PS3_NO_SAIL`, `PS3RECOMP_VK_GUEST_PROGRAMS`, `IA3_TOUCH_OPACITY`, `IA3_FPS`
  (счётчик FPS на экране, 1 по умолчанию), `RSX_SCALE` (масштаб рендера 0.5–8;
  по умолчанию 0.5 — рендер 640×360 (GPU-замер: 6 мс/кадр против 28 мс при 960×540
  и 70 мс при 1080); панель ⚙ в игре применяет размер мгновенно;
  меньше 1.0 разгружает GPU и поднимает FPS), `RSX_ANISO` (анизотропия 1–16,
  по умолчанию 2 — движок без значения тянет 16×, что заметно ест полосу
  памяти слабых GPU), `RSX_VK_PIPELINE_CACHE` (1 по умолчанию на Android:
  дисковый кэш Vulkan-пайплайнов в files/cache/spirv — без него Mali/PowerVR
  перекомпилируют шейдеры каждый запуск, ~58 мс на пайплайн, это фризы при
  входе в новые сцены; 0 выключает), `PS3_AUDIO_BUF_MS` (буфер звука,
  20–500 мс, по умолчанию 40; больше — звук реже заикается при просадках FPS),
  `PS3RECOMP_VK_ROT` (поворот кадра, 90|270|180; пусто = авто по трансформации
  поверхности — если экран вдруг боком или вверх ногами, поставьте другое
  значение и перезапустите игру),
  `PS3_PRIO_START` (1 по умолчанию: созданный поток с более высоким приоритетом
  доигрывает инициализацию до первого блокирования до того, как создатель
  продолжит — как на консоли; без него главный поток обгоняет микшерный,
  читает неопубликованный ключ очереди и звук пропадает вовсе).
- **Управление (Этап 6):** поверх игры — сенсорный оверлей (два плавающих стика,
  кнопки, D-pad, плечи, START/SELECT/R3), мержится в pad-порт 0 и скрыт при
  подключённом Bluetooth-геймпаде. Раскладка редактируется в игре: кнопка
  «Раскладка сенсорных кнопок» в лаунчере (или `IA3_TOUCH_EDIT=1` в
  `files/iceage3.ini`) → drag переносит кнопку, SIZE± масштаб,
  OP± прозрачность, SAVE сохраняет в `files/touch_layout.json`.
- **Сохранения (Этап 7):** launcher → «Бэкап» копирует `gamedata/` и `hdd0/home/`
  (реальные корни сохранений; cellSaveData пишет в
  `{gamedata}/dev_hdd0/home/00000001/savedata/`) в `files/backups/<метка времени>/`;
  «Восстановить последний» затирает текущие сохранения копией — только при
  незапущенной игре. Держатся 10 последних бэкапов.
- **Диагностика (Этап 8):** launcher показывает хвост `files/logs/last_run_err.txt`
  последнего запуска (сюда же идут [mem] VmHWM/VmRSS раз в 10 с).

## Файлы игры на устройстве

APK не содержит игру — нужен ISO своего диска (не с сайта). Установка «на месте»,
без ручной распаковки и без копирования в `files/`:

1. В лаунчере нажать **«Выбрать ISO и установить»** (SAF-пикер, разрешение на
   хранилище не нужно). Файл может лежать где угодно — образ читается прямо
   через content-fd, ничего не перемещается.
2. Приложение само:
   - извлекает дерево диска в `files/game/PS3_GAME/…` (ISO9660, порт
     `tools/iso_analyzer.py`; файлы `.sfd`/`.pam` пропускаются, пока включён
     `PS3_NO_SAIL`);
   - расшифровывает `PS3_GAME/USRDIR/EBOOT.BIN` (SELF, key revision 0x0001)
     в `files/game/PS3_GAME/USRDIR/EBOOT.elf` и, если есть, `game.self` →
     `game.elf`. Ключи — публичные константы RPCS3 (`KeyVault::LoadSelfAPPKeys`,
     пин b8ca6d95), пишутся в `filesDir/keys/self_keys.txt` (mode 600).
3. Кнопка **«Играть»** становится активна, когда `EBOOT.elf` на месте.

Сборка `libia3install.so` (инсталлятор) идёт вместе с `libmain.so`
(`android/build_so.sh`), тесты нативной части: `ia3tool selftest` +
`ia3tool iso-selftest` (хост-CLI `android/native/install_iso.cpp`).

Логи запуска: `Android/data/kz.inurasi.iceage3/files/logs/last_run_err.txt`.

## Целевое устройство

TECNO Spark Go 1: ARM64, Android 14 Go Edition, 3 GB RAM. См. `docs/TECH_PLAN.md`.
Vulkan — рендер (feature не помечен required, чтобы beta ставилась везде;
инициализация бэкенда видна в логе). Известное ограничение beta: `PS3_NO_SAIL=1`
(видеоролики cellSail без FFmpeg), PRX-загрузка через `ps3_load_prx_modules`
оставлена пустой (stubs.cpp) — все PPU-импорты отвечают HLE (strict gate:
unresolved=0); реальная загрузка/проходимость — предмет beta-тестирования
и не доказывается статикой.

### Аудио-самотест (раунд 13)

Дыбыс дәлелденеді ҚҰРЫЛҒЫСЫЗ: `tools/ci_audio_selftest.sh` патчтелген `cellAudio.c`-ті SDL3 (dummy
driver) арқылы хостта жүргізіп, синтез-ойыншы (FMOD-сияқты BE float блоктар) жазған порты бар
толық тізбекті тексереді — әр секундтың RMS-і (үн бар), 187.5 blocks/s (каданс дұрыс), және
Android-фокус жоғалтуы жасайтын паузa → `[audio-dev] resume` 1.5 с ішінде самовосстановление.
CI-да әр ран: `.github/workflows/linux-runtime.yml` қадамы «Аудио-самотест». Құрылғыда `[audio-peak]`
(default on) аралас сыңарының деңгейін, `[audio-dev]` — өлім/қайта тірілу сәттерін көрсетеді.
