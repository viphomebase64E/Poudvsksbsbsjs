# Сравнение PS3-рекомп портов (D22, 2026-12-15)

Задача пользователя: «Басқа порттармен салыстыр (барынша бүкіл портты тап)» —
найти все порты статической рекомпиляции PS3 и сравнить с нашим (Contrast,
NPUB31364). Источник: поиск GitHub (search/repositories?q=ps3recomp + forks),
README репозиториев, статус на 2026-12-15.

## База

| Репо | ★ | Что это |
|---|---|---|
| sp00nznet/ps3recomp | 786 | **Тулкит-база**: лифтеры PPU/SPU, рантайм (cellGcmSys, SPURS, LV2), HLE-библиотеки. Официально «runs a game» только Windows; downstream-порты уже дальше (Twisted Metal — меню, inFamous — macOS, Killzone 3 — Proton) |
| soyjxck/ps3recomp | — | Форк рантайма: **Android-мёрджи #9–#12** (тач, геймпад, pre-rotation), RSX_QUERY_ASYNC, warm-up, vm_watch. Наш `RUNTIME_SDK_REF` |
| RPCS3 | — | Эмулятор (не рекомп) — эталон семантики GCM/RSX/LV2 |

## Игровые порты (статическая рекомпиляция)

| Репо | ★ | Игра | Движок | Платформы | Статус |
|---|---|---|---|---|---|
| soyjxck/dod3-recomp | 419 | **Drakengard 3 (UE3!)** | UE3 | Win/mac/Linux + **Android (эксп.)** + PS5 (эксп.) | Играбельно; лаунчеры RecompLauncher/Quiver |
| sfwacko/GoW-Ascension | 451 | God of War: Ascension | Santa Monica | Win | Играбельно |
| bc160201983/GoW-Ascension-Recomp | 328 | God of War: Ascension | Santa Monica | Win (ps3kit) | Играбельно |
| timboat/demons-souls-recomp | 308 | Demon's Souls | FromSoft | Win | Играбельно |
| InkMilk-Studio/RE-Code-Veronica | 253 | RE: Code Veronica | MT Framework? | Win | Играбельно |
| soyjxck/ratchet-tod | 194 | Ratchet & Clank: ToD | Insomniac | Win | Работает |
| Gran-Turismo-5-Recomp | 167 | Gran Turismo 5 | Polyphony | Win | WIP |
| helghast / pyrrhus / vekta (Killzone 1–3) | — | Killzone 1/2/3 | Guerrilla | Win | K3 под Proton |
| infamous2-port | 101 | inFamous 2 | Sucker Punch | Win/mac | WIP (rap2rifkey в репо) |
| yakuza-kenzan | 97 | Ryū ga Gotoku Kenzan | Dragon | Win | WIP |
| allstars (ModNation/All-Stars) | 48 | PSASBR | — | Win | WIP |
| haze | 34 | Haze | Free Radical | Win | WIP |
| twistedmetal | 26 | Twisted Metal (PSN) | — | Win/Linux | Меню работают |
| motorstorm | 22 | MotorStorm | Evolution | Win | WIP |
| simpsonsarcade | 18 | The Simpsons Arcade (PSN) | — | Win | WIP |
| gow3-nx | 15 | God of War III | Santa Monica | Win | WIP |
| dot-hack-versus | 13 | .hack//Versus | CyberConnect2 | Win + **Android** | WIP |
| disgaea-d2 | 6 | Disgaea D2 | Nippon Ichi | Win | WIP |
| lbp2 | 6 | LittleBigPlanet 2 | Media Molecule | Win | WIP |
| timesplitters | 3 | TimeSplitters | Free Radical | Win | WIP |
| F1_CE_PS3 | — | F1 Championship Edition | — | Win | WIP |
| U3-PS3Recomp | — | Uncharted 3 | Naughty Dog | Win | WIP |

Всего найдено ~25–30 активных репозиториев (включая форки ps3kit/inFAMOUSreborn).

## Ключевые факты сравнения

1. **UE3 — наш класс.** Единственный крупный UE3-порт — dod3-recomp (Drakengard 3,
   тот же движок, что Contrast; Gears of War 1 на UE3 в списке нет). Мы — **второй
   UE3-рекомп в мире** и первый на Android по этому классу серьёзно.
2. **Android почти никого.** Из ~30 портов Android есть у dod3-recomp (эксп.,
   десктопный пайплайн + порт) и dot-hack-versus. **Ни один** не решает мобильный
   сценарий «одна APK → SELECT GAME → свой PKG → PLAY» без ПК/Termux/ADB.
   Наш ТЗ (PromtQ.txt) опережает все найденные порты.
3. **dod3-recomp — наш сосед и источник истины.** Тот же soyjxck, тот же форк
   рантайма; его доказанная раскладка отчётов GCM (label+0x1000+off, 2048×16) —
   основа D22; его опыт UE3-окклюзии прямо подтверждает нашу диагностику
   «ноль в отчётах = мир вычистился».
4. **Что есть только у нас:**
   - мобильный пайплайн: PKG-инсталлятор в Java (D8), SELECT GAME, тач+Bluetooth;
   - D8/D20/D21: NPDRM-decrypt личным .rap, RIF-ключ для EDAT (rap→rifkey),
     все ключи — только владельца (санкционированный self-keyed);
   - fail-closed оверлеи с контент-адресацией (29 файлов, sha256-цепочки);
   - Stage 2 гейт (лифтинг+recomp_stats) в CI, публичный PKG-эталон;
   - D22: гостевое окно отчётов 2048×16 (фикация класса «чёрный экран» UE3).
5. **Чего у нас пока нет (у десктопных есть):** disk-shader cache (у нас —
   shader cache есть в рантайме), лаунчеры RecompLauncher/Quiver-экосистема,
   встроенное меню (наш — через игровой PKG).
6. **Семантика.** Все найденные ps3kit-порты (GoW, inFAMOUSreborn) имеют тот же
   баг `GetReportDataAddress` (host-указатель, `&s_report_data[index]`) — их
   титулы просто не опрашивают отчёты тем же способом. Наш фикс (гостевой EA)
   — первый в экосистеме (по мотивам RPCS3).

## Вывод

Наш порт — не «ещё один WIP»: по мобильному сценарию он **уникален**, по
движку (UE3) — второй в мире после dod3-recomp и опирается на его же рантайм и
доказательства. Главное качество — «убрать чёрный экран» — закрыто D22
(отчёты RSX + рантайм e0d1f93c с Android-мёрджами и warm-up против чёрного
первого кадра).
