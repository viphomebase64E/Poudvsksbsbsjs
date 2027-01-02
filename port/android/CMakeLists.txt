cmake_minimum_required(VERSION 3.22)
project(contrastcore CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

set(PS3PORT_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/..")
# Directory with generated lifted.cpp / lifted.h (from the user's EBOOT.ELF or
# from the synthetic fixture in CI). It is never committed to the repository.
set(LIFTED_DIR "${PS3PORT_ROOT}/build/android_lifted" CACHE PATH "Directory with generated lifted.cpp")

if(NOT EXISTS "${LIFTED_DIR}/lifted.cpp")
    message(FATAL_ERROR
        "lifted.cpp not found in ${LIFTED_DIR}. Run:\n"
        "  ps3port lift <decoded EBOOT.ELF> -o ${LIFTED_DIR}\n"
        "or use port/tools/build_apk.sh <decoded EBOOT.ELF>")
endif()

# Function bodies are emitted as lifted_p<N>.cpp part files (parallel TUs).
# CONFIGURE_DEPENDS: re-run CMake when the part list changes (big EBOOT vs fixture).
file(GLOB LIFTED_PARTS CONFIGURE_DEPENDS "${LIFTED_DIR}/lifted_p*.cpp")

add_library(contrastcore SHARED
    ${PS3PORT_ROOT}/src/elf/Ps3Elf.cpp
    ${PS3PORT_ROOT}/src/runtime/GuestMemory.cpp
    ${PS3PORT_ROOT}/src/runtime/Fiber.cpp
    ${PS3PORT_ROOT}/src/runtime/Runtime.cpp
    ${PS3PORT_ROOT}/src/hle/Hle.cpp
    ${PS3PORT_ROOT}/src/rsx/Rsx.cpp
    ${PS3PORT_ROOT}/src/spu/Spu.cpp
    ${PS3PORT_ROOT}/src/spurs/Spurs.cpp
    ${PS3PORT_ROOT}/android/VulkanRenderer.cpp
    ${PS3PORT_ROOT}/android/jni_bridge.cpp
    ${LIFTED_DIR}/lifted.cpp
    ${LIFTED_PARTS}
)

target_include_directories(contrastcore PRIVATE
    ${PS3PORT_ROOT}/src
    ${PS3PORT_ROOT}/android
    ${LIFTED_DIR}
)

target_compile_options(contrastcore PRIVATE -O2 -fexceptions -frtti -Wall -Wno-unused-parameter)
# The function registration table is one huge translation unit; optimizing it
# takes very long and gives no runtime benefit, so build it without -O2.
set_source_files_properties("${LIFTED_DIR}/lifted.cpp" PROPERTIES COMPILE_OPTIONS "-O0")
target_link_libraries(contrastcore PRIVATE android vulkan log)
