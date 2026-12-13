# Shared settings for android/build_deps.sh, build_so.sh and build_apk.sh.
# Sourced, not run. Adapted from the reference port's android/env.sh (MIT).
#
#   ANDROID_HOME        the Android SDK (default ~/Android/sdk on Linux)
#   ANDROID_NDK         the NDK (default: the newest under $ANDROID_HOME/ndk)
#   IA3_ANDROID_PREFIX  SDL3 + glslang for arm64 (default: prefix-arm64 beside the SDK folder)
#   IA3_ANDROID_SRC     their sources (default: src beside the SDK folder)
#   JAVA_HOME           a JDK 17 for Gradle
case "$(uname -s)" in
  Darwin)               IA3_HOST_OS=darwin;  IA3_NDK_HOST=darwin-x86_64;  IA3_EXE= ;;
  MINGW*|MSYS*|CYGWIN*) IA3_HOST_OS=windows; IA3_NDK_HOST=windows-x86_64; IA3_EXE=.exe
                        _sdk=$(cygpath -u "${LOCALAPPDATA:-$USERPROFILE/AppData/Local}")/Android/Sdk ;;
  *)                    IA3_HOST_OS=linux;   IA3_NDK_HOST=linux-x86_64;   IA3_EXE=;  _sdk=$HOME/Android/sdk ;;
esac
export ANDROID_HOME=${ANDROID_HOME:-$_sdk}
# The newest NDK by version number (names like 28.2.13676358).
ia3_newest() { ls "$1" 2>/dev/null | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1; }
NDK=${ANDROID_NDK:-$ANDROID_HOME/ndk/$(ia3_newest "$ANDROID_HOME/ndk")}
# PREFIX/SRC must be writable: on CI runners ANDROID_HOME (/usr/local/lib/android/sdk)
# is root-owned, so the defaults live under $HOME instead of beside the SDK folder.
_base=${IA3_ANDROID_BASE:-$HOME/ia3-android}
PREFIX=${IA3_ANDROID_PREFIX:-$_base/prefix-arm64}
SRC_DIR=${IA3_ANDROID_SRC:-$_base/src}
NDK_BIN=$NDK/toolchains/llvm/prebuilt/$IA3_NDK_HOST/bin
if [ "$IA3_HOST_OS" = linux ] && [ -z "${JAVA_HOME:-}" ]; then
  for _j in /usr/lib/jvm/java-17-openjdk-amd64 /usr/lib/jvm/temurin-17-jdk-amd64; do
    [ -x "$_j/bin/java" ] && { export JAVA_HOME=$_j; break; }
  done
fi
