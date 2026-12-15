#!/bin/bash
# Builds SDL3 and glslang for arm64-v8a (Android API 31) into one prefix, for
# android/build_so.sh. Sources are git clones (glslang needs its submodule
# layout: SPIRV-Tools and SPIRV-Headers inside External/, which the release
# tarballs do not carry -- ENABLE_OPT=ON needs them at configure time).
#
#   android/build_deps.sh
#
# Environment: android/env.sh (ANDROID_HOME, NDK, IA3_ANDROID_PREFIX, IA3_ANDROID_SRC).
#
# SDL3, not SDL2: the runtime SDK the NDK build compiles against (the soyjxck
# fork of sp00nznet/ps3recomp, see android/README.md) uses SDL3 for the pad
# and audio backends on non-Windows hosts, and its Vulkan draw engine creates
# its window through SDL3 (the surface on Android included). glslang carries
# SPIRV-Tools (ENABLE_OPT=ON): the engine's HLSL legalization passes need it
# (the reference port's Android deps build does the same).
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
. "$here/env.sh"
SRC=$SRC_DIR
SDL_TAG=release-3.4.22
KHR_TAG=vulkan-sdk-1.4.363.0      # glslang, SPIRV-Tools, SPIRV-Headers
fail() { echo "ERROR: $*" >&2; exit 1; }
[ -f "$NDK/build/cmake/android.toolchain.cmake" ] || fail "no NDK at '$NDK' (ANDROID_NDK)"
mkdir -p "$SRC"
fetch() {   # repo dir tag
  [ -d "$2/.git" ] || git clone -q --depth 1 --branch "$3" "https://github.com/$1.git" "$2"
}
cd "$SRC"
fetch libsdl-org/SDL               SDL3                    "$SDL_TAG"
fetch KhronosGroup/glslang         glslang                 "$KHR_TAG"
fetch KhronosGroup/SPIRV-Tools     glslang/External/spirv-tools "$KHR_TAG"
fetch KhronosGroup/SPIRV-Headers   glslang/External/spirv-tools/external/spirv-headers "$KHR_TAG"
# -ffile-prefix-map: __FILE__ in the libraries' asserts and logs would otherwise
# carry this machine's source directory into what ships.
X=(-G Ninja -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" -DANDROID_ABI=arm64-v8a
   -DANDROID_PLATFORM=android-31 -DANDROID_STL=c++_shared -DCMAKE_BUILD_TYPE=Release
   -DCMAKE_INSTALL_PREFIX="$PREFIX" -DCMAKE_PREFIX_PATH="$PREFIX" -DCMAKE_FIND_ROOT_PATH="$PREFIX"
   -DCMAKE_C_FLAGS="-ffile-prefix-map=$SRC=." -DCMAKE_CXX_FLAGS="-ffile-prefix-map=$SRC=.")
cmake -S SDL3 -B build-sdl "${X[@]}" \
      -DSDL_SHARED=ON -DSDL_STATIC=OFF -DSDL_TEST_LIBRARY=OFF -DSDL_TESTS=OFF -DSDL_EXAMPLES=OFF
ninja -C build-sdl install
cmake -S glslang -B build-glslang "${X[@]}" -DBUILD_SHARED_LIBS=OFF -DENABLE_OPT=ON -DGLSLANG_TESTS=OFF \
      -DENABLE_GLSLANG_BINARIES=OFF -DGLSLANG_ENABLE_INSTALL=ON -DSPIRV_SKIP_TESTS=ON \
      -DSPIRV_SKIP_EXECUTABLES=ON
ninja -C build-glslang install
# SDL's Java side (org.libsdl.app) is vendored into the APK project at build
# time -- not stored in this repository (D4: third-party sources stay external).
J=$here/app/src/main/java
mkdir -p "$J"
rm -rf "$J/org/libsdl/app"
cp -r "$SRC/SDL3/android-project/app/src/main/java/org" "$J/"
echo "SDL3 $SDL_TAG + glslang $KHR_TAG for arm64-v8a in $PREFIX (SDL Java side copied into app/src/main/java)"
