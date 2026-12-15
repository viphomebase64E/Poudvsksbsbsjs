# android-contrast — Android-приложение порта Contrast (PS3 NPUB31364)

Отдельный Gradle-проект рядом с базовым `android/` (Ice Age 3). Базовая
инфраструктура не изменяется (D11): общий код (нативный рантайм, SDL,
build_so.sh/build_apk.sh) переиспользуется, интерфейс — свой, не копия
Ice Age 3 (промпт, раздел 4).

## Что здесь есть сейчас (см. CONTRAST_STATUS.md — источник истины)

- `ContrastLauncherActivity` — экран SELECT GAME → PLAY: выбор PKG через SAF,
  автоматические проверки (Title ID `NPUB31364`, Content ID, размер, MD5),
  установка с возобновлением, статус/прогресс, настройки графики и управления,
  диагностика («Проверить файлы игры», «Лог последнего запуска»).
- `PkgInstaller` — разбор PS3 PKG на устройстве: заголовок, auto-detect
  keystream (finalized AES-128-CTR PS3_GPKG / debug SHA-1), таблица файлов,
  PARAM.SFO, извлечение с защитой от path traversal, install-state.json.
  Юр. граница (D14): без RAP/RIF и обхода активации.
- `ContrastActivity` — игровая SDL-активити; до подключения libmain.so с
  рекомпилированным кодом игры показывает честную диагностику.
- `ContrastGame` — константы проверки + files/contrast.ini.

## Сборка

Wrapper-скриптов здесь нет намеренно: используется общий gradle из `android/`:

```bash
android/gradlew -p android-contrast assembleDebug
```

Полная сборка APK с игрой идёт CI-workflow после гейта рекомпиляции
(файлы игры никогда не попадают в Git/APK/Releases — D4).
