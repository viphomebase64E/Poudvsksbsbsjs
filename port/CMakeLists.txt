cmake_minimum_required(VERSION 3.16)
project(ps3port CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(ps3recomp_core STATIC
    src/elf/Ps3Elf.cpp
    src/ppu/PpuLift.cpp
    src/runtime/GuestMemory.cpp
    src/runtime/Fiber.cpp
    src/runtime/Runtime.cpp
    src/hle/Hle.cpp
    src/rsx/Rsx.cpp
    src/spu/Spu.cpp
    src/spurs/Spurs.cpp
)
target_include_directories(ps3recomp_core PUBLIC src)

add_executable(ps3port src/main.cpp)
target_link_libraries(ps3port PRIVATE ps3recomp_core)
