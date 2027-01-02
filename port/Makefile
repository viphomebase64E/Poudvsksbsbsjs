CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -I src

CORE_SRC := src/elf/Ps3Elf.cpp src/ppu/PpuLift.cpp src/runtime/GuestMemory.cpp src/runtime/Fiber.cpp src/runtime/Runtime.cpp \
            src/hle/Hle.cpp src/rsx/Rsx.cpp src/spu/Spu.cpp src/spurs/Spurs.cpp

all: build/ps3port

build/ps3port: $(CORE_SRC) src/main.cpp
	@mkdir -p build
	$(CXX) $(CXXFLAGS) -o $@ $(CORE_SRC) src/main.cpp

test: build/ps3port
	bash tests/run_tests.sh

clean:
	rm -rf build

.PHONY: all test clean
