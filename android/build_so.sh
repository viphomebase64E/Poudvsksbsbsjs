#!/bin/bash
# Cross-builds the game as an arm64-v8a Android shared library (libmain.so)
# with the NDK: the same project graph as the host build (android/native),
# plus the NDK toolchain. Needs the game lifted first (tools/recompile_game.py
# in CI, or a local Stage 2 run) and SDL3 + glslang built for arm64-v8a into
# one prefix (android/build_deps.sh).
#
#   android/build_so.sh --recomp <dir> [--spu "<elf;elf;...>"]
#
#     --recomp  the lifter's output root: the PPU lift lives in
#               modules/EBOOT/ppu (ppu_recomp.h + the lifted sources) and the
#               generated HLE table ppu_hle_nids.cpp sits at the root; both
#               are wired into the project directory automatically.
#     --spu     decrypted ELF/PRX paths (semicolon-separated) to scan for
#               embedded SPU programs at build time (PORT_SPU_INPUTS).
#
# Environment: android/env.sh (ANDROID_HOME, NDK, IA3_ANDROID_PREFIX).
#   IA3_BUILD     the build folder (default android/build_android)
#   JOBS          parallel compile jobs (ninja's -j)
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$here/.." && pwd)
. "$here/env.sh"
fail() { echo "ERROR: $*" >&2; exit 1; }
IA3_BUILD=${IA3_BUILD:-$ROOT/android/build_android}
RECOMP=""
SPU_INPUTS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --recomp) RECOMP=$2; shift 2 ;;
    --spu)    SPU_INPUTS=$2; shift 2 ;;
    *) fail "unknown argument: $1" ;;
  esac
done
[ -n "$RECOMP" ] || fail "no --recomp <dir>: where is the lift?"
RECOMP=$(cd "$RECOMP" && pwd)
# The runtime SDK the NDK build compiles against: the soyjxck fork of
# sp00nznet/ps3recomp (see android/README.md) -- a real Vulkan RSX engine,
# the aarch64 fiber backend and the SDL3 input/audio. The lift itself stays
# on the certified sp00nznet pin; the generated code ABI is unchanged between
# the two (verified: the emitted ppu_recomp.h externs, the function_table
# layout and the ppu_hle_nids.cpp registration format are identical).
RUNTIME_SDK=${IA3_RUNTIME_SDK:-$ROOT/deps/ps3recomp-runtime}
[ -d "$RUNTIME_SDK/runtime" ] || fail "no runtime SDK at $RUNTIME_SDK: checkout soyjxck/ps3recomp (7c346c0a) there, or set IA3_RUNTIME_SDK"
# The EBOOT module's directory name is slug_for("PS3_GAME/USRDIR/EBOOT.BIN")
# (hash-suffixed), so discover it through its decrypted EBOOT.elf instead of
# hard-coding a slug.
PPU_DIR=""
for d in "$RECOMP"/modules/*/source/EBOOT.elf; do
  PPU_DIR="${d%/source/EBOOT.elf}/ppu"
  break
done
[ -n "$PPU_DIR" ] && [ -f "$PPU_DIR/ppu_recomp.h" ] || fail "no ppu_recomp.h under $RECOMP/modules/*/ppu: run the Stage 2 lift first"
[ -f "$RECOMP/ppu_hle_nids.cpp" ] || fail "no ppu_hle_nids.cpp in $RECOMP: the generator did not run"
[ -f "$NDK/build/cmake/android.toolchain.cmake" ] || fail "no NDK at '$NDK' (ANDROID_NDK)"
[ -f "$PREFIX/lib/libSDL3.so" ] || fail "no SDL3 for arm64 in $PREFIX: run android/build_deps.sh"

# The project CMake expects the HLE table beside the lifted sources
# (RECOMP_DIR/ppu_hle_nids.cpp); the pipeline writes it at the output root.
[ -f "$PPU_DIR/ppu_hle_nids.cpp" ] || cp -f "$RECOMP/ppu_hle_nids.cpp" "$PPU_DIR/ppu_hle_nids.cpp"

# The runtime SDK's HLE sources must carry the title's overlay handlers
# (cellSail, cellPamf, cellL10n, cellResc, ...): the generated ppu_hle_nids.cpp
# registers them, and the fork runtime does not have them upstream. Applied
# fail-closed on the fork's own content hashes (see tools/hle_overlays.py,
# --target android-runtime).
python3 "$ROOT/tools/hle_overlays.py" --target android-runtime "$RUNTIME_SDK"

# No -march, no LTO. -ffp-contract=off: arm64 would fuse a multiply and an add
# the game does separately (the lifted PPU code has it already; this covers
# the SPU code and the runtime too).
flags="-ffp-contract=off"
# PS3RECOMP_RSX_VULKAN is the fork's switch that assembles the Vulkan draw
# engine (rsx_vulkan_engine + the glslang shader translation) into the
# runtime and publishes PS3RECOMP_VULKAN_ENGINE_SDL -- main.cpp's present
# backend and the vendored CMakeLists' configure guard both require it
# (dod3's top CMakeLists FORCE-sets it ON for Linux/Android for the same
# reason). MSL (the Metal translator) has no consumer here and would want
# spirv-cross: off.
cmake_args=(-S "$here/native" -B "$IA3_BUILD" -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo \
      -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
      -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=31 \
      -DCMAKE_PREFIX_PATH="$PREFIX" -DCMAKE_FIND_ROOT_PATH="$PREFIX" \
      -DCMAKE_C_FLAGS="$flags" -DCMAKE_CXX_FLAGS="$flags" \
      -DPS3RECOMP_BUILD_TESTS=OFF \
      -DPS3RECOMP_RSX_VULKAN=ON \
      -DPS3RECOMP_FFMPEG_RUNTIME=OFF \
      -DPS3RECOMP_MSL=OFF \
      -DANDROID_STL=c++_shared \
      -DPS3RECOMP_DIR="$RUNTIME_SDK" -DRECOMP_DIR="$PPU_DIR")
if [ -n "$SPU_INPUTS" ]; then
    cmake_args+=(-DPORT_ENABLE_SPU=ON -DPORT_SPU_INPUTS="$SPU_INPUTS")
else
    cmake_args+=(-DPORT_ENABLE_SPU=OFF)
fi
cmake "${cmake_args[@]}" || fail "cmake could not configure the Android build (see the lines above)"
jobs=; [ -n "${JOBS:-}" ] && jobs="-j $JOBS"
# shellcheck disable=SC2086
ninja -C "$IA3_BUILD" $jobs main ia3install || fail "the build failed (see the lines above)"
[ -f "$IA3_BUILD/libmain.so" ] || fail "the build ended without $IA3_BUILD/libmain.so"
[ -f "$IA3_BUILD/libia3install.so" ] || fail "the build ended without $IA3_BUILD/libia3install.so (the launcher's ISO installer)"
echo "built: $IA3_BUILD/libmain.so ($(du -h "$IA3_BUILD/libmain.so" | cut -f1)), $IA3_BUILD/libia3install.so ($(du -h "$IA3_BUILD/libia3install.so" | cut -f1))"
