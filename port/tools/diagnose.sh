#!/usr/bin/env bash
# Runs the full pipeline on a decoded EBOOT.ELF and keeps every log:
#   analyze -> lift -> host runner (parts compiled in parallel) -> APK build.
# The ELF and the generated code stay on this machine (port/build, git-ignored).
#
# usage: tools/diagnose.sh /path/to/EBOOT.ELF [nids.txt]
# env:   BUILD_JOBS  parallel compile jobs (default: nproc)
#        RUNNER_OPT  optimization flag for the host runner (default: -O0)
#        RUN_TIMEOUT seconds to run the host runner (default: 30)
#        SKIP_APK=1  stop after the host runner (no Android SDK needed)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PORT="$ROOT/port"
ELF="$(cd "$(dirname "${1:?usage: tools/diagnose.sh <decoded EBOOT.ELF> [nids.txt]}")" && pwd)/$(basename "$1")"
NIDS="${2:-}"
[ -f "$ELF" ] || { echo "no such file: $ELF" >&2; exit 1; }

JOBS="${BUILD_JOBS:-$(nproc 2>/dev/null || echo 2)}"
RUNNER_OPT="${RUNNER_OPT:--O0}"
RUN_TIMEOUT="${RUN_TIMEOUT:-30}"
CXX="${CXX:-g++}"

OUT="$PORT/build/diagnose"
rm -rf "$OUT"
mkdir -p "$OUT/lifted" "$OUT/obj"

cd "$PORT"
make > "$OUT/00_make.log" 2>&1

echo "== analyze =="
./build/ps3port analyze "$ELF" > "$OUT/01_analyze.txt" 2>&1 || true
grep -E "functions discovered|instructions:|syscall/import|unsupported families|op[0-9]+_xo" "$OUT/01_analyze.txt" | head -40 || true

echo "== lift =="
LIFT_ARGS=()
if [ -n "$NIDS" ]; then LIFT_ARGS=(--nids "$NIDS"); fi
./build/ps3port lift "$ELF" -o "$OUT/lifted" "${LIFT_ARGS[@]}" > "$OUT/02_lift.txt" 2>&1 || true
tail -5 "$OUT/02_lift.txt"
PARTS=( "$OUT"/lifted/lifted_p*.cpp )
[ -e "${PARTS[0]}" ] || PARTS=()
echo "lift: ${#PARTS[@]} part file(s), $(du -sh "$OUT/lifted" | cut -f1) generated"

echo "== host runner: compile $(( ${#PARTS[@]} + 1 )) unit(s) with $JOBS job(s), $RUNNER_OPT =="
CORE_SRC=( src/elf/Ps3Elf.cpp src/runtime/GuestMemory.cpp src/runtime/Fiber.cpp src/runtime/Runtime.cpp
           src/hle/Hle.cpp src/rsx/Rsx.cpp src/spu/Spu.cpp src/spurs/Spurs.cpp src/host_runner.cpp )
CXXFLAGS=( -std=c++17 "$RUNNER_OPT" -I src -I "$OUT/lifted" )
BUILD_SRC=( "${CORE_SRC[@]}" "$OUT/lifted/lifted.cpp" "${PARTS[@]}" )
cat > "$OUT/compile_one.sh" <<EOF
#!/usr/bin/env bash
set -e
src="\$1"
obj="$OUT/obj/\$(printf '%s' "\$src" | tr '/' '_').o"
exec $CXX ${CXXFLAGS[*]} -c "\$src" -o "\$obj"
EOF
chmod +x "$OUT/compile_one.sh"
printf '%s\n' "${BUILD_SRC[@]}" | xargs -P "$JOBS" -n 1 "$OUT/compile_one.sh" > "$OUT/03_host_build.txt" 2>&1 || {
  echo "host build failed, last lines:"; tail -25 "$OUT/03_host_build.txt"; exit 1; }
"$CXX" "${CXXFLAGS[@]}" "$OUT"/obj/*.o -o "$OUT/runner" >> "$OUT/03_host_build.txt" 2>&1 || {
  echo "host link failed, last lines:"; tail -25 "$OUT/03_host_build.txt"; exit 1; }

echo "== host runner: run (timeout ${RUN_TIMEOUT}s) =="
set +e
timeout "$RUN_TIMEOUT" "$OUT/runner" "$ELF" > "$OUT/04_host_run.txt" 2> "$OUT/04_host_run.err"
rc=$?
set -e
echo "runner exit=$rc (124 = still running/timeout)" | tee -a "$OUT/04_host_run.txt"
cat "$OUT/04_host_run.txt" "$OUT/04_host_run.err"

if [ "${SKIP_APK:-0}" = "1" ]; then
  echo "== APK skipped (SKIP_APK=1) =="
  echo "logs: $OUT"
  exit 0
fi

echo "== APK =="
if [ -n "$NIDS" ]; then export NIDS_FILE="$NIDS"; fi
"$PORT/tools/build_apk.sh" "$ELF" > "$OUT/05_apk.txt" 2>&1 || {
  echo "APK build failed, last lines:"; tail -25 "$OUT/05_apk.txt"; exit 1; }
tail -3 "$OUT/05_apk.txt"

echo "logs: $OUT"
