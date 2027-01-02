# Contrast app (Android)

Android қолданбасы: пайдаланушы өзінің декодталған `EBOOT.ELF` файлын таңдайды,
қолданба оны құрылғыдағы жеке бумаға көшіріп, ELF тақырыбын тексереді, native
runtime-қа (JNI, `libcontrastcore.so`) береді және PLAY арқылы SurfaceView
(Vulkan) бетінде іске қосады. Пайдаланушы өз PS3 PKG файлын таңдаса, қолданба
оның ішіндегі жай ойын файлдарын автоматты түрде `gamedata` бумасына шығарады
(NPDRM қорғалған EBOOT.BIN/EDAT шығарылмайды).

Бұл репозиторийде ойын коды жоқ: `libcontrastcore.so` ішіндегі лифтталған код
пайдаланушының өз ELF файлынан `port/tools/build_apk.sh` немесе CI арқылы
құрастырылады.

## Бөліктер

| Бөлік | Файл | Күйі |
|---|---|---|
| ELF64 BE PPC64 тақырыбын тексеру | `core/ElfHeader.java` | Тестпен жабылған |
| PKG тақырыбын оқу (magic, тип, Content ID, өлшем) | `core/PkgHeader.java` | Тестпен жабылған |
| Өлшемді адамға түсінікті жазу | `core/HumanSize.java` | Тестпен жабылған |
| PKG PLAY қақпасы (тип → титул → өлшем → ядро) | `core/LaunchGate.java` | Тестпен жабылған |
| PKG ішіндегі жай файлдарды ашу (AES-CTR, retail) | `core/PkgExtractor.java` | Тестпен жабылған |
| Виртуалды стик, батырма картасы, FPS санауыш | `core/VirtualStick.java`, `core/PadButtons.java`, `core/FpsCounter.java` | Тестпен жабылған |
| Native runtime көпірі (JNI) | `NativeRuntime.java` | APK-да, құрылғыда тексерілмеген |
| ELF таңдау → көшіру → тексеру → prepare → PLAY | `MainActivity.java` | APK-да, құрылғыда тексерілмеген |
| SurfaceView (Vulkan) және сенсор/геймпад | `MainActivity.java`, `TouchOverlayView.java` | APK-да, құрылғыда тексерілмеген |

## Не жоқ (әдейі)

- NPDRM қорғалған жазбаларды (EBOOT.BIN, EDAT) ашу, RAP/RIF кілттерімен жұмыс.
- Ойын файлдары, PKG көшірмесі және арнайы кілттер репозиторийде немесе APK-да жоқ.

## Тестілеу

Android-сыз ядро тесттері (Java 8+):

```bash
cd contrast-app
mkdir -p build/classes
javac -encoding UTF-8 --release 8 -d build/classes \
  $(find app/src/main/java/kz/inurasi/contrastport/core tests -name '*.java')
java -cp build/classes kz.inurasi.contrastport.core.CoreTests
```

Күтілетін нәтиже: `passed=130 failed=0`.

APK құру (NDK 26.3.11579264, CMake 3.22.1, Gradle 8.7, JDK 17) — ойын кодымен
бірге `port/tools/build_apk.sh <EBOOT.ELF>`, немесе CI
`.github/workflows/android-port.yml` арқылы. Тек қолданбаны (синтетикалық
fixture кодымен) құрастыру:

```bash
cd port && make && ./build/ps3port lift build/fixture.elf -o build/android_lifted
```

(алдымен `python3 tests/gen_fixture.py build/fixture.elf`), содан кейін:

```bash
cd contrast-app
echo "sdk.dir=$ANDROID_HOME" > local.properties
gradle --no-daemon :app:assembleDebug -PliftedDir="$PWD/../port/build/android_lifted"
```

Дайын APK: `app/build/outputs/apk/debug/app-debug.apk` (arm64-v8a,
`lib/arm64-v8a/libcontrastcore.so` ішінде).

## Аудит

Ескі тармақтардан не алынғаны және не алынбағаны — `docs/CONTRAST_AUDIT.md`.
