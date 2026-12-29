# Contrast app (Android)

Android қолданбасының қаңқасы. Пайдаланушы өз PS3 PKG файлын таңдайды, қолданба
метадеректі тексереді және PLAY-ды тек барлық шарт орындалғанда қосады.

## Не бар

| Бөлік | Файл | Күйі |
|---|---|---|
| PKG тақырыбын оқу (magic, тип, Content ID, өлшем) | `core/PkgHeader.java` | Тестпен жабылған |
| PLAY қақпасы (тип → титул → өлшем → ядро) | `core/LaunchGate.java` | Тестпен жабылған |
| Виртуалды стик (deadzone, клиппинг) | `core/VirtualStick.java` | Тестпен жабылған |
| Батырма картасы (Android keyCode → PS3 бит) | `core/PadButtons.java` | Тестпен жабылған, биттер SDK-мен тексерілуі керек |
| FPS санауыш | `core/FpsCounter.java` | Тестпен жабылған |
| Ядро интерфейсі + "қосылмаған" іске асыру | `core/GameRuntime.java` | Ядро жоқ |
| Сенсорлық басқару view | `TouchOverlayView.java` | Құрылғыда тексерілмеген |
| Бастапқы экран (SAF таңдау, статус, UI FPS) | `MainActivity.java` | Құрылғыда тексерілмеген |

## Не жоқ (навмысынша)

- PKG деректерін шифрден ашу, RAP/RIF кілттерімен жұмыс, EDAT/SELF өңдеу.
- Ойын кодын рекомпиляциялау және ойын кодынан жасалған кітапхана.
- Ойын файлдары, PKG көшірмесі және кілттер репозиторийде немесе APK-да жоқ.

Сондықтан бұл құрастыру ойынды іске қоспайды. `GameRuntime.NotConnected`
әрқашан "ядро жоқ" дейді, және PLAY басылмайды.

## Тестілеу

Android-сыз ядро тесттері (Java 8+):

```bash
cd contrast-app
mkdir -p build/classes
javac -encoding UTF-8 --release 8 -d build/classes \
  $(find app/src/main/java/kz/inurasi/contrastport/core tests -name '*.java')
java -cp build/classes kz.inurasi.contrastport.core.CoreTests
```

APK құру (Gradle 8.7, Android SDK 34, JDK 17):

```bash
cd contrast-app
gradle :app:assembleDebug
```

Gradle wrapper (`gradlew`) бұл коммитте жоқ, CI жүйелік Gradle 8.7-мен құрады.
Wrapper қажет болса, `gradle wrapper --gradle-version 8.7` командасымен жасауға болады.

## Аудит

Ескі тармақтардан не алынғаны және не алынбағаны — `docs/CONTRAST_AUDIT.md`.
