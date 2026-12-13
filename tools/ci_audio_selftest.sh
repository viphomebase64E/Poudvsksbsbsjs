#!/usr/bin/env bash
# Audio self-test: proves the patched cellAudio.c produces real, continuous
# sound AND heals a paused output -- with no audio device and no user
# (round 13: the user asked to be shown the sound works without their
# testing). Runs the actual module the APK ships against SDL's dummy
# driver, verifies the mix's loudness second by second, then pauses the
# output the way Android's focus loss does and requires the mixer's
# stall detector to resume it. Exit 0 = proven.
set -euo pipefail
SDL3_PREFIX="${1:-$HOME/sdl3}"
RT="${RUNTIME_DIR:-deps/ps3recomp-runtime}"
RT_ABS="$(cd "$RT" && pwd)"          # repo-relative (CI) or absolute (local)
# Both SDL3 layouts: an installed prefix (include/SDL3, lib/) and a raw
# build directory (libSDL3.so beside the source include/).
SDL_INC="$SDL3_PREFIX/include"; [ -f "$SDL_INC/SDL3/SDL.h" ] || SDL_INC="$(cd "$SDL3_PREFIX/.." && pwd)/include"
SDL_LIB="$SDL3_PREFIX/lib";     [ -d "$SDL_LIB" ] || SDL_LIB="$SDL3_PREFIX"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Shadow build tree: cellAudio.c compiled against the self-test's stub vm
# headers (the real runtime vm/ppu_memory stay out of the test's link; the
# relative includes resolve to the stubs through the tree layout).
mkdir -p "$WORK/libs/audio" "$WORK/runtime/memory" "$WORK/runtime/ppu" "$WORK/runtime/platform"
ln -s "$RT_ABS/libs/audio/cellAudio.c" "$WORK/libs/audio/cellAudio.c"
ln -s "$RT_ABS/libs/audio/cellAudio.h" "$WORK/libs/audio/cellAudio.h"
ln -s "$RT_ABS/libs/audio/audio_pace.h" "$WORK/libs/audio/audio_pace.h"
ln -s "$RT_ABS/runtime/platform/host_console.h" "$WORK/runtime/platform/host_console.h"
cp tools/audio_selftest_stubs/runtime/memory/vm.h "$WORK/runtime/memory/vm.h"
cp tools/audio_selftest_stubs/runtime/ppu/ppu_memory.h "$WORK/runtime/ppu/ppu_memory.h"

gcc -O1 -std=gnu17 -w tools/audio_selftest.c "$WORK/libs/audio/cellAudio.c" \
    -I tools/audio_selftest_stubs -I "$WORK" -I "$RT/include" -I "$WORK/libs/audio" \
    -I "$SDL_INC" -L "$SDL_LIB" -lSDL3 -lm -lpthread -ldl \
    -o "$WORK/audio_selftest"

# Both pacing paths ship: the queue-paced branch (desktops) and the
# clock-paced branch (Android's default since the garble round). Each run
# of the self-test proves one of them end to end.
echo "== self-test: queue pacing =="
LD_LIBRARY_PATH="$SDL_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" "$WORK/audio_selftest"
echo "== self-test: clock pacing (the Android default) =="
LD_LIBRARY_PATH="$SDL_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" AUDIO_PACE=c "$WORK/audio_selftest"
