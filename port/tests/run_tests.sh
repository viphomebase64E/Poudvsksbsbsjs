#!/usr/bin/env bash
# Host tests for ps3port: ELF analysis, lifting, execution of generated C++,
# FPU/VMX/atomic instructions, HLE imports and the RSX command stream.
# The fixture program is synthetic; no game files are involved.
set -euo pipefail
cd "$(dirname "$0")/.."

CXX="${CXX:-g++}"
OUT=build/tests
rm -rf "$OUT"
mkdir -p "$OUT"

fail() { echo "FAIL: $*" >&2; exit 1; }

python3 tests/gen_fixture.py "$OUT/fixture.elf"
python3 tests/gen_fixture.py "$OUT/fixture_unsupported.elf" --variant unsupported

echo "== analyze =="
./build/ps3port analyze "$OUT/fixture.elf" | tee "$OUT/analyze.txt"
grep -q "functions discovered: 5" "$OUT/analyze.txt" || fail "expected 5 functions (ptr_fn comes from a data pointer)"
grep -q "data function pointers: 1 candidates, 1 function starts added" "$OUT/analyze.txt" || fail "data pointer scan"
grep -q "unsupported=0" "$OUT/analyze.txt" || fail "fixture must be fully supported"

echo "== analyze (unsupported variant) =="
./build/ps3port analyze "$OUT/fixture_unsupported.elf" | tee "$OUT/analyze_unsupported.txt"
grep -q "unsupported=1" "$OUT/analyze_unsupported.txt" || fail "expected 1 unsupported insn"

# Data-driven NID table: cellPadInit is only mapped through this file.
printf '# fixture NID table\ncellPadInit 70000099\n' > "$OUT/nids.txt"

CORE_SRC="src/elf/Ps3Elf.cpp src/runtime/GuestMemory.cpp src/runtime/Fiber.cpp src/runtime/Runtime.cpp src/hle/Hle.cpp src/rsx/Rsx.cpp src/spu/Spu.cpp src/spurs/Spurs.cpp"

echo "== lift + compile + run =="
./build/ps3port lift "$OUT/fixture.elf" -o "$OUT" --nids "$OUT/nids.txt"
"$CXX" -std=c++17 -O2 -Wall -Wextra -I src -I "$OUT" \
  $CORE_SRC "$OUT/lifted.cpp" "$OUT"/lifted_p*.cpp src/host_runner.cpp \
  -o "$OUT/runner"
"$OUT/runner" "$OUT/fixture.elf" \
  0x20000 0x20008 0x20010 0x20018 0x20020 0x20028 \
  0x20040 0x20048 0x20050 0x20058 0x20060 0x20068 0x20070 0x20078 \
  0x200A8 0x200B0 0x200C8 0x200D0 0x200D8 0x200E0 > "$OUT/run.txt"
cat "$OUT/run.txt"

grep -q '^halt=0$' "$OUT/run.txt" || fail "fixture did not halt cleanly"
# scalar core
grep -q '^mem\[0x20000\]=0x0000003700000000$' "$OUT/run.txt" || fail "sum_to slot mismatch"
grep -q '^mem\[0x20008\]=0x0000001400000000$' "$OUT/run.txt" || fail "double_it(5)*2 should be 20"
grep -q '^mem\[0x20010\]=0x9000000000000000$' "$OUT/run.txt" || fail "stb/lbz byte slot mismatch"
grep -q '^mem\[0x20018\]=0xFFFFFFFFFFFFFF90$' "$OUT/run.txt" || fail "extsb(-112) mismatch"
grep -q '^mem\[0x20020\]=0x000000A500000000$' "$OUT/run.txt" || fail "mulli 55*3 should be 165"
grep -q '^mem\[0x20028\]=0xFFFFFFFFFFFFD954$' "$OUT/run.txt" || fail "mix(165) mismatch"
# FPU
grep -q '^mem\[0x20040\]=0x400B000000000000$' "$OUT/run.txt" || fail "fmul 1.5*2.25 should be 3.375"
grep -q '^mem\[0x20048\]=0x4013800000000000$' "$OUT/run.txt" || fail "fmadd 1.5*2.25+1.5 should be 4.875"
grep -q '^mem\[0x20050\]=0x0000000000000003$' "$OUT/run.txt" || fail "fctiwz(3.75) should be 3"
grep -q '^mem\[0x20058\]=0x3FC0000000000000$' "$OUT/run.txt" || fail "stfs(1.5) should be 0x3FC00000"
grep -q '^mem\[0x20060\]=0x10121416181A1C1E$' "$OUT/run.txt" || fail "vaddubm low half mismatch"
grep -q '^mem\[0x20068\]=0x20222426282A2C2E$' "$OUT/run.txt" || fail "vaddubm high half mismatch"
grep -q '^mem\[0x20070\]=0x0302010007060504$' "$OUT/run.txt" || fail "vxor/vspltisb low half mismatch"
grep -q '^mem\[0x20078\]=0x0B0A09080F0E0D0C$' "$OUT/run.txt" || fail "vxor/vspltisb high half mismatch"
# pointer dispatch, HLE and RSX
grep -q '^mem\[0x200A8\]=0x0000000C00000000$' "$OUT/run.txt" || fail "ptr_fn(5) via data pointer should be 12"
grep -q '^mem\[0x200B0\]=0x0000001800000000$' "$OUT/run.txt" || fail "cellPadGetData should write len=24"
grep -q '^mem\[0x200C8\]=0x0000003800000000$' "$OUT/run.txt" || fail "stwcx. should store 0x38"
grep -q '^mem\[0x200D0\]=0x0000000100000000$' "$OUT/run.txt" || fail "stwcx. should set CR0[EQ]"
grep -q '^mem\[0x200D8\]=0x0000000000000000$' "$OUT/run.txt" || fail "cellPadGetData should return 0"
grep -q '^mem\[0x200E0\]=0x0000000100000000$' "$OUT/run.txt" || fail "fcmpu(1.5, 2.25) should set CR1[LT]"
grep -q 'rsx: packets=3 flips=1 clears=1 unknown=0 lastColor=0x11223344 flags=0x1' "$OUT/run.txt" || fail "RSX stream"
grep -q '^renderer: clears=1 presents=1 lastColor=0x11223344$' "$OUT/run.txt" || fail "null renderer"

echo "== SPU interpreter (synthetic program + MFC DMA) =="
"$CXX" -std=c++17 -O2 -Wall -Wextra -I src src/spu/Spu.cpp src/runtime/GuestMemory.cpp tests/test_spu.cpp -o "$OUT/test_spu"
"$OUT/test_spu"

echo "== SPURS wake-up path (synthetic SPU ELF, SIGNALLED bit, 0xA70 syscall) =="
"$CXX" -std=c++17 -O2 -Wall -Wextra -I src $CORE_SRC tests/test_spurs.cpp -o "$OUT/test_spurs"
"$OUT/test_spurs" "$OUT/fixture.elf" > "$OUT/test_spurs.txt" 2> "$OUT/test_spurs.err"
cat "$OUT/test_spurs.txt"
grep -q 'SPURS wake-up tests passed' "$OUT/test_spurs.txt" || fail "SPURS wake-up test"

echo "== unsupported instruction becomes a runtime trap =="
./build/ps3port lift "$OUT/fixture_unsupported.elf" -o "$OUT/unsupported"
"$CXX" -std=c++17 -O2 -Wall -Wextra -I src -I "$OUT/unsupported" \
  $CORE_SRC "$OUT/unsupported/lifted.cpp" "$OUT"/unsupported/lifted_p*.cpp src/host_runner.cpp \
  -o "$OUT/runner_unsupported"
set +e
"$OUT/runner_unsupported" "$OUT/fixture_unsupported.elf" > "$OUT/run_unsupported.txt" 2> "$OUT/run_unsupported.err"
set -e
cat "$OUT/run_unsupported.txt" "$OUT/run_unsupported.err"
grep -q '^halt=1$' "$OUT/run_unsupported.txt" || fail "unsupported insn should stop execution"
grep -q 'unsupported instruction' "$OUT/run_unsupported.err" || fail "missing unsupported diagnostic"

echo "ALL TESTS PASSED"
