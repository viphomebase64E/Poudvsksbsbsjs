# Аудит меню: 18 кнопка, функция сайын тексерілген (D53)

Панель: `TouchControls.java` → `rebuildRows()`. Ашылуы — сол жақ жоғарыдағы
жүрек/иконка емес, **үш саусақпен экранға түсу** (`panelOpen` toggle); жолға
басқанда `rowAt()` анықтап, `Row.action.run()` шақырады (UI thread).

Дәлел көзі — құрылғы логы `docs/run-logs/last_run_err-11.txt` (build
`contrast-beta-26c10990b8`, 13 терезе, median 144.4 FPS, PASS) және кодтың өзі.
`nativeApplyDisplay()` тек **үш** ключті тірідей қосады: `RSX_SCALE`,
`RSX_VSYNC`, `PS3RECOMP_VK_ROT` (android_main.cpp); қалғаны `iniWrite` арқылы
файлға жазылады — яғни кейбіреуі келесі стартта ғана істейді.

| # | Жол | Не істейді (код) | Дәлел | Вердикт / не түзетілді |
|---|-----|------------------|-------|--------------------------|
| 1 | Графика: 640x360… | `applyGraphics()` → ini + `nativeApplyDisplay("RSX_SCALE")` + `g_rsx_display_reload` | код; err-11-де басылған жоқ | істейді (тірі). -D_WIN32 емес, Android жолы |
| 2 | Пресет: Быстрая/Стандарт/Красивая | `applyGraphics()` + `iniWrite("RSX_ANISO")` | `nativeApplyDisplay` RSX_ANISO-ны **танымайды** | жартылай: масштаб тірі, анизотропия — келесі старт. Коммент қосылды |
| 3 | VSync: Вкл/Выкл | `applyVsync()` | err-11:874, 1132, 1160 `RSX_VSYNC=0/1 applied live` | **істейді, құрылғыда дәлелденді** |
| 4 | Поворот: Авто/90/270/180 | `applyRotation()` | err-11: 994=90, 1008=270, 1038=180, 1087=(auto) | **BUG табылды:** цикл `Авто→0°`-мен басталатын, ал `0` еш жерде қабылданбайды (`ok = v[0]==0 ‖ 90/180/270`; рантайм да `atoi∉{90,180,270} → 0` = auto). Алғашқы басу ешбір нәрсе етпейтін — логта `0` жоқ. Цикл `Авто→90→270→180→Авто` қылынды, `rotationName()`те `0°`=Авто |
| 5 | Звук: 160/80/40 мс | `iniWrite("PS3_AUDIO_BUF_MS")` ғана | тірі apply жоқ | істейді, бірақ **келесі стартта**. Жолға «(после рестарта)» жазылды |
| 6 | Раскладка | `editMode=true`, басқарулар босатылады (`letGo`, `send()`) | UI | істейді |
| 7 | Размер кнопок: 85…130% | `btnScale` + `applyLayout` + `saveLayout` | UI, `touch_layout.json` | істейді |
| 8 | Сброс раскладки | `layoutFile.delete()` + `placeDefaults` + `saveLayout` | UI | істейді |
| 9 | Раскладка: полная/простая | `toggleLayoutMode()` → `hidden` set + `send()` | UI; жасырынған түйме `pointer=-1` | істейді |
| 10 | Прозрачность: 30…100% | `opacity` + `iniWrite("IA3_TOUCH_OPACITY")` | `alpha()` draw-да қолданылады | істейді (тірі) |
| 11 | Захват звука: 15 с | `nativeAudioCapture(15)` → env `AUDIO_WAV`/`AUDIO_PORT_RAW*`, стоп-таймер | `[ia3] audio capture started` коды | істейді; қайта басу — жаңа capture (`captureLeft>0` болса елемейді) |
| 12 | Диагностика | `pollStats()` → `nativeStats()` | RAM/өлшем/ftime көрсетеді | істейді. **Қосылды:** `idle N MB` — D52 reaper-ының қанша қайтарғаны экранда көрінеді |
| 13 | **Проверка файлов** | `startFileCheck()` — USRDIR-дің барлық файлын SHA-256 | err-11:65 с-те процесс **[frame] арасында** үзілді; алдында `VmHWM 1001→1452 MB`, `iters=218 wait=959ms` | **КРАШ ОСЫ ЖОЛДА.** Түзетілді — D53, төменде |
| 14 | Отправить отчёт разработчику | `exportZip()` → `DiagProvider.diagZip` + chooser | zip құрамы: ini, layout, log head/tail, capture, digest | істейді. **Түзетілді:** `zipOne` бір `read()`-мен 200 KB-ты оқыған — short read болса логтың **соңы** жоғалатын |
| 15 | Лог текстом | `sendLog()` — екі логтың құйрығы | ACTION_SEND text/plain | істейді. **Түзетілді:** сол short-read (`sendLog`та да) |
| 16 | Подробный лог | `iniWrite("PS3_VERBOSE")` | рантайм стартта оқиды | істейді, **келесі стартта**. Жолға «(после рестарта)» |
| 17 | Выход | `finishAndRemoveTask()` + `killProcess(myPid())` | эмулятор **осы процессің ішінде** (`System.loadLibrary`, child процесс жоқ) | істейді; лог `_IONBF` болғандықтан соңғы жолдар сақталады |
| 18 | Закрыть | `panelOpen=false; invalidate()` | UI | істейді |

## Жүйелік табылған ақау: `iniValue()`

Бұрын файлдың **алғашқы 16384 байтын бір `read()`-мен** оқитын. Екі салдары:
(i) `read()` short-read қайтаруға құқылы (ол кезде жолдың өрісі кесіледі);
(ii) ini өседі — панель жазған ключтер + `android_main.cpp`-тың 30 `def()` жолы.
Ключ кесілген жерден кейін тұрса, жол **дефолтын** көрсетеді: «VSync: Вкл»
файлда `0` тұрғанда, және басқанда сол мәнді қайта жазады — түйме өлі
көрінеді. Қазір `BufferedReader.readLine()` циклі (бүкіл файл).

## D53 — «Проверка файлов» крашы: себеп және түзету

**Не болды.** Файлдарды хештеудің өлімі CPU емес, **page cache** қысымы:

```
[mem] VmHWM 1001 MB, VmRSS 963 MB     (check басталар алдында)
[clock] iters=218 ticks=126 wait=959ms drain=663ms   ← loop stall
[mem] VmHWM 1452 MB, VmRSS 1170 MB    (+451 MB)
[frametime] t=65s 172.7 fps · [usercmd] #8448 · present SUBOPTIMAL 8581
… лог осы жерде бітеді — бір де қателік жолы жоқ
```

stderr `_IONBF` (android_main.cpp:419), сондықтан өлім сәті логта толық көрінеді:
процесс **сау күйде** өлген → ядро/Android өлтірген (LMK), ойын емес. 3 GB
құрылғыда (config/contrast.json `target_device.ram_gb=3`) 1.17 GB resident +
гигабайт оқылған файлдың cache-і — сол шек.

**Не істелді (төрт бөлек, әрқайсысы өлшенетін):**

1. **D52 (runtime):** `sys_memory.c` босатылған диапазонды `madvise
   (MADV_DONTNEED)`-пен ОС-қа қайтарады + `sys_memory_reap_freed()`.
   Өлшенген дәлел: `tools/test_d52_free_returns_memory.py` — 150 MB тұтынған
   соңғы RSS **407 → 258 MB**; A/B: `SYS_MEM_FREE_DONTNEED=0` кезінде түспейді
   (тест сол кезде құлайды). free() жолы `reaped N MB` деп жазады.
2. **D52b (host):** `rss_thread` VmRSS құрылғы RAM-ның 1/3-інен асқан сайын
   reaper-ды шақырады (`[mem] pressure: … reaper dropped N MB idle, now M MB`).
3. **D53 (Java):** file check — background приоритет, бір 128 KB buffer, файл
   сайын `POSIX_FADV_DONTNEED`, 200 файл сайын 40 ms пауза, **қайта басу
   тоқтатады**, `fcResult` volatile, бос каталог хабарланады.
4. **D53 (marker):** `nativeFileCheck()` — `[filecheck] start|running|done|
   stopped: i/N, M MB hashed, T s (VmRSS R MB)` жолдары дәл `[mem]` жолдарының
   арасына түседі. Келесі логта check-тің RSS-ке әсері **тікелей өлшенеді**.

## Басқару түймелерінің өзі (панельден тыс) — дәлел жоқ еді

`TouchControls` → `nativeTouchPad()` → `s_touch_btns/s_touch_sticks` (atomic) →
`cellPad_set_host_input(touch_host_input)` (android_main.cpp:562) →
`pad_poll_host_input()` port 0-ге қосады. Тізбек коdda бар, бірақ
`last_run_err-11.txt`-де (2115 жол) **pad туралы бір де жол жоқ** — «түйме
басылды, ойын естіді» дегенді лог растай алмайтын. Енді `touch_host_input`
саусақ тиген сайын ~5 с-те бір рет жазады:

```
[pad] touch -> port 0: btns=0x4000 L=128,96 R=128,128 (4123 polls, 611 with input)
```

Үш жағдай ажырайды: жол жоқ → hook өлі; `with input` өспейді → UI жібермейді;
өседі де ойын қимылдамайды → merge/порт жағы. Мінез өзгерген жоқ — бұл сол
return мәнін ғана жазып тұр.

## Келесі логта не өлшенеді (құрал дайын)

```
python3 tools/device_fps.py docs/run-logs/last_run_err-12.txt --gate-memory
```

`device_fps` енді жады осьін де оқиды (err-11 үстінде тексерілген):

```
device_fps memory samples=6 hwm=743->1452 peak=1452 grew=709 MB reaped=0 MB pressure=0 dropped=0 MB lifetime=65s
```

- `reaped=` — `sys_memory`-дің free() жолындағы жинақталған сан (D52);
- `dropped=` + `pressure=` — host қысым бақылауының оқиғалары (D52b);
- `filecheck events=N last=<phase>` — «Проверка файлов» өтті ме, қалды ма;
- `--gate-memory` — осылардың бірі бұзылса FAIL (әдепкі fps үкімі өзгерген жоқ:
  `-11` әдепкіде PASS, `-7` `--gate-memory`-да да PASS).

**Shell-тен тыс ескерту:** `drm_checks=0 decrypted=0` (EDAT жолы құрылғыда әлі
жалпы іске қосылған жоқ) және D48b Mali `no memory type with properties 0xe` —
бұлармәзірге қатысы жоқ, ашық күйде.
