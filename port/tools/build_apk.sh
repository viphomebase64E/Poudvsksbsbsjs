#!/usr/bin/env bash
# Builds an arm64-v8a debug APK from the user's own decoded EBOOT.ELF.
# The ELF and the generated lifted code stay on this machine (port/build is
# git-ignored); the APK is written to contrast-app/app/build/outputs/apk/debug/.
#
# usage: tools/build_apk.sh /path/to/EBOOT.ELF
# env:   ANDROID_HOME (Android SDK with ndk;26.3.11579264 and cmake;3.22.1)
#        NIDS_FILE    optional "name nid" table baked into the lifted module
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PORT="$ROOT/port"
APP="$ROOT/contrast-app"

ELF="${1:?usage: tools/build_apk.sh <decoded EBOOT.ELF>}"
[ -f "$ELF" ] || { echo "no such file: $ELF" >&2; exit 1; }

ANDROID_HOME="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}}"
export ANDROID_HOME
GRADLE="${GRADLE:-gradle}"

LIFTED="$PORT/build/android_lifted"
rm -rf "$LIFTED"
(cd "$PORT" && make)
NIDS_ARGS=()
if [ -n "${NIDS_FILE:-}" ]; then
    NIDS_ARGS=(--nids "$NIDS_FILE")
elif [ -f "$(dirname "$ELF")/nids.txt" ]; then
    NIDS_ARGS=(--nids "$(dirname "$ELF")/nids.txt")
elif [ -f "$PORT/hle/nids.txt" ]; then
    NIDS_ARGS=(--nids "$PORT/hle/nids.txt")
fi
(cd "$PORT" && ./build/ps3port lift "$ELF" -o "$LIFTED" "${NIDS_ARGS[@]}")

echo "sdk.dir=$ANDROID_HOME" > "$APP/local.properties"
cd "$APP"
"$GRADLE" --no-daemon :app:assembleDebug -PliftedDir="$LIFTED"
APK="$APP/app/build/outputs/apk/debug/app-debug.apk"
echo "APK: $APK"
ls -l "$APK"
