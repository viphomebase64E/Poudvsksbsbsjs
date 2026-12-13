#!/bin/bash
# Packs android/build_android/libmain.so (android/build_so.sh) and the arm64
# SDL3 (+ libc++_shared for the c++_shared STL) into a signed APK. Debug-signed
# by default; with --release-sign the APK
# is signed with the release keystore (IA3_KEYSTORE, or a fresh generated one).
#
#   android/build_apk.sh [--release-sign] [install]
#
#     --release-sign   assembleRelease with the release keystore:
#                        IA3_KEYSTORE / IA3_KEYSTORE_PASS / IA3_KEY_ALIAS
#                      (a new keystore is generated and reported when unset --
#                      ephemeral unless you keep the file yourself)
#     install          also adb install -r the APK on the connected device
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$here/.." && pwd)
. "$here/env.sh"
fail() { echo "ERROR: $*" >&2; exit 1; }
IA3_BUILD=${IA3_BUILD:-$ROOT/android/build_android}
[ -f "$IA3_BUILD/libmain.so" ] || fail "no $IA3_BUILD/libmain.so: run android/build_so.sh first"
[ -f "$PREFIX/lib/libSDL3.so" ] || fail "no SDL3 for arm64 in $PREFIX: run android/build_deps.sh"
SDL_JAVA=$here/app/src/main/java/org/libsdl/app
[ -d "$SDL_JAVA" ] || fail "no SDL Java side in app/src/main/java: run android/build_deps.sh"
[ -x "$JAVA_HOME/bin/java" ] || fail "no JDK at JAVA_HOME=$JAVA_HOME"
RELEASE_SIGN=0
INSTALL=0
for a in "$@"; do
  case "$a" in
    --release-sign) RELEASE_SIGN=1 ;;
    install)        INSTALL=1 ;;
    *) fail "unknown argument: $a" ;;
  esac
done

J=$here/app/jniLibs/arm64-v8a
mkdir -p "$J"
# The NDK builds with -g: libmain.so is huge with its debug info. The APK gets
# the stripped one (the symbol table stays, so a tombstone still names the
# functions); the full one stays in $IA3_BUILD for llvm-symbolizer.
STRIP=$NDK_BIN/llvm-strip$IA3_EXE
[ -x "$STRIP" ] || fail "no llvm-strip in the NDK ($NDK)"
if [ ! -f "$J/libmain.so" ] || [ "$IA3_BUILD/libmain.so" -nt "$J/libmain.so" ]; then
  "$STRIP" --strip-debug -o "$J/libmain.so" "$IA3_BUILD/libmain.so"
fi
# The launcher's ISO installer is its own small library (Installer.java loads
# it; it never touches libmain.so or SDL3).
if [ -f "$IA3_BUILD/libia3install.so" ]; then
  "$STRIP" --strip-debug -o "$J/libia3install.so" "$IA3_BUILD/libia3install.so"
else
  fail "no $IA3_BUILD/libia3install.so: android/native/CMakeLists.txt lost its ia3install target?"
fi
# SDL3 ships with its debug info too: strip it the same way (dod3's packaging
# strips libSDL3.so as well; the symbol table stays for tombstones).
"$STRIP" --strip-debug -o "$J/libSDL3.so" "$PREFIX/lib/libSDL3.so"
rm -f "$J/libSDL2.so"   # a leftover from the pinned SDL2 stack would ride along
# The runtime SDK builds with -DANDROID_STL=c++_shared: every .so in the APK
# shares one libc++ (the reference port's Android packaging does the same).
LIBCXX=$NDK/toolchains/llvm/prebuilt/$IA3_NDK_HOST/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so
[ -f "$LIBCXX" ] || fail "no libc++_shared.so in the NDK sysroot ($LIBCXX)"
cp -f "$LIBCXX" "$J/"

cd "$here"
echo "sdk.dir=$ANDROID_HOME" > local.properties
if [ "$RELEASE_SIGN" = 1 ]; then
  KS=${IA3_KEYSTORE:-$here/release.keystore}
  if [ ! -f "$KS" ]; then
    keytool -genkeypair -keystore "$KS" -alias "${IA3_KEY_ALIAS:-iceage3}" \
      -keyalg RSA -keysize 2048 -validity 10000 \
      -storepass "${IA3_KEYSTORE_PASS:-iceage3}" \
      -dname "CN=Ice Age 3 Recomp, OU=INurasI, O=INurasI, L=Astana, C=KZ"
    echo "generated a fresh release keystore: $KS (keep it if you want the same signature next time)"
  fi
  echo "sdk.dir=$ANDROID_HOME" > local.properties
  ./gradlew --no-daemon -q -PIA3_RELEASE_STORE_FILE="$KS" \
      -PIA3_RELEASE_STORE_PASS="${IA3_KEYSTORE_PASS:-iceage3}" \
      -PIA3_RELEASE_KEY_ALIAS="${IA3_KEY_ALIAS:-iceage3}" assembleRelease
  BT=$ANDROID_HOME/build-tools/$(ia3_newest "$ANDROID_HOME/build-tools")
  APK=$here/app/build/outputs/apk/release/app-release.apk
  "$BT/apksigner$IA3_EXE" verify --print-certs "$APK" || fail "release APK signature verification failed"
  "$BT/zipalign$IA3_EXE" -c -P 16 4 "$APK" || fail "the APK's native libraries are not 16 KB aligned"
  echo "built (release-signed): $APK ($(du -h "$APK" | cut -f1)), native libraries 16 KB aligned"
else
  ./gradlew --no-daemon -q assembleDebug
  BT=$ANDROID_HOME/build-tools/$(ia3_newest "$ANDROID_HOME/build-tools")
  APK=$here/app/build/outputs/apk/debug/app-debug.apk
  "$BT/zipalign$IA3_EXE" -c -P 16 4 "$APK" || fail "the APK's native libraries are not 16 KB aligned"
  echo "built (debug-signed): $APK ($(du -h "$APK" | cut -f1)), native libraries 16 KB aligned"
fi
if [ "$INSTALL" = 1 ]; then
  "$ANDROID_HOME/platform-tools/adb$IA3_EXE" install -r "$APK"
fi
