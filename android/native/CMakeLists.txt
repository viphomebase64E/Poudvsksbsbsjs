# Ice Age 3 (ps3recomp) -- native build, vendored from
# ps3recomp templates/project/CMakeLists.txt @ e85647a3 and re-merged with the
# soyjxck fork's template @ 7c346c0a (the fork changed only the CXX_COMPILER_ID
# guard below and comments; main.cpp/stubs/PortExtensions are byte-identical).
# (sha256 of the template at vendoring time: see android/README.md).
#
# Differences from the template, all Android-driven and none semantic:
#   * ANDROID: the game is a SHARED library `main` (libmain.so -- the name
#     SDLActivity loads), entered through SDL_main in ../android_main.cpp,
#     which calls game_main (templates main.cpp compiled with -Dmain=game_main).
#     On every other host it is the template's plain executable.
#   * project name / output name are ours.
#
# Everything else -- the SDK subdirectory, the HLE NID table, the lifted
# sources glob, the SPU inputs path, the flags -- is the template, unchanged.
cmake_minimum_required(VERSION 3.20)
project(IceAge3Recomp
    VERSION 0.1.0
    LANGUAGES C CXX
    DESCRIPTION "Ice Age 3: Dawn of the Dinosaurs (PS3) static recompilation"
)

# D44: every libmain.so has to name the commit it came from. A device crash
# report is only actionable when it can be tied to a build: the report handed
# to us on 2026-12-24 (the WAIT_SIGNAL boot stall, and separately the OOM exit)
# came from a PRE-D24/PRE-D23 runtime. Evidence: that log's LFQueuePush line
# reads "used=0" yet has no `empty->non-empty wake:` line, which the current
# patch state prints unconditionally on a used==0 push, and the push line
# itself lacks the `dir=` field of the current format string. A round was
# spent on a bug the tree no longer has. The build id is printed as the first
# line of last_run_err.txt, so any future log settles the question by itself.
find_package(Git QUIET)
set(CONTRAST_GIT "unknown")
if(GIT_FOUND)
    execute_process(COMMAND "${GIT_EXECUTABLE}" rev-parse --short HEAD
        WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/../.."
        OUTPUT_VARIABLE CONTRAST_GIT
        ERROR_QUIET
        OUTPUT_STRIP_TRAILING_WHITESPACE)
    if(NOT CONTRAST_GIT)
        set(CONTRAST_GIT "unknown")
    endif()
endif()
message(STATUS "build id: ${CONTRAST_GIT}")

set(CMAKE_C_STANDARD 17)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(NOT DEFINED PS3RECOMP_DIR)
    get_filename_component(PS3RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../deps/ps3recomp" ABSOLUTE)
endif()
get_filename_component(PS3RECOMP_DIR "${PS3RECOMP_DIR}" ABSOLUTE)

set(RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/recompiled" CACHE PATH
    "Directory holding the lifter's output: ppu_recomp.h and the lifted sources")
get_filename_component(RECOMP_DIR "${RECOMP_DIR}" ABSOLUTE)

message(STATUS "ps3recomp SDK:   ${PS3RECOMP_DIR}")
message(STATUS "Lifted output:   ${RECOMP_DIR}")

if(NOT EXISTS "${RECOMP_DIR}/ppu_recomp.h")
    message(FATAL_ERROR
        "No ppu_recomp.h in ${RECOMP_DIR}.\n"
        "That header and the lifted sources beside it are what "
        "tools/ppu_lifter.py writes. Run the lift, drop its output there, "
        "or point -DRECOMP_DIR= at wherever it already is.")
endif()

file(GLOB RECOMP_SOURCES CONFIGURE_DEPENDS
    "${RECOMP_DIR}/*.c"
    "${RECOMP_DIR}/*.cpp"
)
if(NOT RECOMP_SOURCES)
    message(FATAL_ERROR
        "${RECOMP_DIR} has a ppu_recomp.h but no .c or .cpp beside it.")
endif()
list(LENGTH RECOMP_SOURCES RECOMP_SOURCE_COUNT)
message(STATUS "Lifted sources:  ${RECOMP_SOURCE_COUNT} file(s)")

add_subdirectory("${PS3RECOMP_DIR}" "${CMAKE_BINARY_DIR}/ps3recomp_sdk"
                 EXCLUDE_FROM_ALL)

if(EXISTS "${RECOMP_DIR}/ppu_hle_nids.cpp")
    set(HLE_NID_TABLE "${RECOMP_DIR}/ppu_hle_nids.cpp")
    message(STATUS "HLE NID table:   ${HLE_NID_TABLE}")
else()
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    set(HLE_NID_TABLE "${CMAKE_CURRENT_BINARY_DIR}/ppu_hle_nids.cpp")
    file(GLOB_RECURSE HLE_NID_SOURCES CONFIGURE_DEPENDS
        "${PS3RECOMP_DIR}/libs/*.c")
    set(HLE_NID_SOURCE_LIST "${CMAKE_CURRENT_BINARY_DIR}/hle_nid_sources.txt")
    file(GENERATE OUTPUT "${HLE_NID_SOURCE_LIST}" CONTENT "${HLE_NID_SOURCES}\n")
    add_custom_command(
        OUTPUT "${HLE_NID_TABLE}"
        COMMAND "${Python3_EXECUTABLE}"
                "${PS3RECOMP_DIR}/tools/gen_hle_nids.py"
                --out "${HLE_NID_TABLE}" --all
        DEPENDS "${PS3RECOMP_DIR}/tools/gen_hle_nids.py"
                "${PS3RECOMP_DIR}/tools/nid_database.py"
                ${HLE_NID_SOURCES} "${HLE_NID_SOURCE_LIST}"
        COMMENT "Generating the HLE NID -> handler table")
    message(STATUS "HLE NID table:   generated (every module)")
endif()

# The PPU boot scaffold, compiled from the SDK (unchanged from the template).
set(PS3RECOMP_SCAFFOLD
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_loader.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_hle.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_fs.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_sysprx.cpp"
)

set(SPU_DIR "${CMAKE_CURRENT_SOURCE_DIR}/spu" CACHE PATH
    "Directory holding the lifted SPU images (<SPU_DIR>/<image>/spu_recomp.c)")
option(PORT_ENABLE_SPU "Compile and register the title's lifted SPU images" ON)

set(PORT_SPU_INPUTS "" CACHE STRING
    "Input files to scan for all embedded SPU ELF programs (semicolon-separated decrypted ELF/PRX/data paths)")
set(SPU_SOURCES "")
if(PORT_ENABLE_SPU AND PORT_SPU_INPUTS)
    include("${PS3RECOMP_DIR}/cmake/PS3RecompSPU.cmake")
    ps3recomp_generate_spu("${CMAKE_CURRENT_BINARY_DIR}/generated_spu" ${PORT_SPU_INPUTS})
    list(APPEND SPU_SOURCES ${SPU_GENERATED_SOURCES}
         "${PS3RECOMP_DIR}/runtime/spu/spu_dispatch_mt.c")
elseif(PORT_ENABLE_SPU)
    file(GLOB SPU_LIFTED CONFIGURE_DEPENDS "${SPU_DIR}/*/spu_recomp.c")
    if(SPU_LIFTED)
        list(LENGTH SPU_LIFTED SPU_IMAGE_COUNT)
        message(STATUS "Lifted SPU:      ${SPU_IMAGE_COUNT} image(s)")
        list(APPEND SPU_SOURCES ${SPU_LIFTED}
             "${PS3RECOMP_DIR}/runtime/spu/spu_dispatch_mt.c")
        foreach(gen IN ITEMS spu_workloads.c jobmods_register.c taskset_policy_bytes.c)
            if(EXISTS "${SPU_DIR}/${gen}")
                list(APPEND SPU_SOURCES "${SPU_DIR}/${gen}")
            else()
                message(STATUS "  (no ${gen} -- not registered)")
            endif()
        endforeach()
    else()
        message(STATUS "Lifted SPU:      none found in ${SPU_DIR}")
    endif()
endif()

if(ANDROID)
    # libmain.so: SDLActivity loads "SDL3", then "main", and runs SDL_main.
    # android_main.cpp does the device setup and calls game_main (main.cpp
    # with its `main` renamed at compile time -- the reference-port pattern).
    add_library(main SHARED
        "${CMAKE_CURRENT_SOURCE_DIR}/../android_main.cpp"
        main.cpp
        stubs.cpp
        port_extension.cpp
        dod3_host_glue.c   # D22: runtime's host-app hooks (custom driver/SGSR2: none)
        ${PS3RECOMP_SCAFFOLD}
        ${HLE_NID_TABLE}
        ${RECOMP_SOURCES}
        ${SPU_SOURCES}
    )
    set_source_files_properties(main.cpp PROPERTIES
        COMPILE_DEFINITIONS "main=game_main")
    # D44: name the commit inside libmain.so (see the build id discovery above);
    # android_main.cpp prints it as the first line of last_run_err.txt.
    target_compile_definitions(main PRIVATE
        CONTRAST_BUILD_ID="${CONTRAST_GIT}")
    # libia3install.so: the launcher's ISO installer (android/native/install_iso.cpp).
    # A separate, tiny library so Installer.java never loads libmain.so (which
    # drags SDL3 and the whole runtime into the launcher process). System zlib
    # (the NDK's libz.so) serves the inflate; the AES is implemented in-file.
    add_library(ia3install SHARED install_iso.cpp)
    target_link_libraries(ia3install PRIVATE log z)
    set_target_properties(ia3install PROPERTIES LINKER_LANGUAGE CXX)
else()
    add_executable(main
        main.cpp
        stubs.cpp
        port_extension.cpp
        ${PS3RECOMP_SCAFFOLD}
        ${HLE_NID_TABLE}
        ${RECOMP_SOURCES}
        ${SPU_SOURCES}
    )
endif()

if(SPU_SOURCES)
    set_source_files_properties(${SPU_SOURCES} PROPERTIES
        INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu"
        COMPILE_DEFINITIONS SPU_USE_DISPATCH_MT)
    if(NOT MSVC OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
        set_source_files_properties(${SPU_SOURCES} PROPERTIES COMPILE_OPTIONS "-O2")
    endif()
endif()

target_include_directories(main PRIVATE
    "${RECOMP_DIR}"
    "${PS3RECOMP_DIR}/include"
    "${PS3RECOMP_DIR}/runtime/ppu"
    "${PS3RECOMP_DIR}/runtime/spu"
    "${PS3RECOMP_DIR}/runtime/memory"
    "${PS3RECOMP_DIR}/runtime/syscalls"
    "${PS3RECOMP_DIR}/runtime/platform"
    "${PS3RECOMP_DIR}/libs/video"
    "${PS3RECOMP_DIR}/libs/input"              /* cellPad.h: the touch hook */
    "${CMAKE_CURRENT_SOURCE_DIR}"
)

target_link_libraries(main PRIVATE
    ps3recomp_runtime
)

if(ANDROID)
    # android_main.cpp includes <SDL3/SDL.h> directly; the runtime's SDL3
    # include directories are PRIVATE, so the shared lib needs its own wiring
    # (the SDK compiles cellPad/cellAudio against the same prefix).  This also
    # puts libSDL3.so in libmain.so's DT_NEEDED list for the APK packager.
    find_package(SDL3 CONFIG REQUIRED)
    # The renderer is the runtime's Vulkan draw engine (PS3RECOMP_VULKAN_ENGINE_SDL,
    # a PUBLIC define of ps3recomp_runtime when its configure found glslang).
    # Without it main.cpp falls back to the headless null backend: a black
    # screen, so make a missing engine a configure error instead.
    get_target_property(_ia3_rt_defs ps3recomp_runtime INTERFACE_COMPILE_DEFINITIONS)
    if(NOT "PS3RECOMP_VULKAN_ENGINE_SDL=1" IN_LIST _ia3_rt_defs)
        message(FATAL_ERROR "the runtime SDK built no Vulkan draw engine "
            "(PS3RECOMP_VULKAN_ENGINE_SDL missing): glslang was not found -- run "
            "android/build_deps.sh and pass its prefix in CMAKE_PREFIX_PATH and "
            "CMAKE_FIND_ROOT_PATH")
    endif()
    # libSDL3.so in DT_NEEDED, and __android_log_print (device logcat
    # diagnostics) lives in liblog.so.
    target_link_libraries(main PRIVATE SDL3::SDL3 log)
endif()

set_target_properties(main PROPERTIES LINKER_LANGUAGE CXX)

if(WIN32)
    target_link_libraries(main PRIVATE
        dbghelp
        user32
        gdi32
        winmm
    )
endif()

if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    target_compile_options(main PRIVATE
        -Wall -Wextra -Wno-unused-parameter
        -fno-strict-aliasing
        -fwrapv
        $<$<NOT:$<CONFIG:Debug,Release,RelWithDebInfo,MinSizeRel>>:-O1>
    )
elseif(MSVC)
    target_compile_options(main PRIVATE
        /W3 /wd4100 /wd4244 /wd4267
        /Zc:__cplusplus
        /experimental:c11atomics
    )
    target_compile_definitions(main PRIVATE
        _CRT_SECURE_NO_WARNINGS
    )
endif()

if(MSVC)
    set_source_files_properties(${RECOMP_SOURCES} PROPERTIES
        COMPILE_OPTIONS "/w;/bigobj")
else()
    set_source_files_properties(${RECOMP_SOURCES} PROPERTIES
        COMPILE_OPTIONS "-w;-ffp-contract=off")
endif()

include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/PortExtensions.cmake")
port_apply_extensions(main)

install(TARGETS main RUNTIME DESTINATION bin)
