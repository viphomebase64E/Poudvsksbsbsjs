#!/usr/bin/env python3
"""rap2rifkey -- derive the EDAT RIF key from a .rap the operator owns.

The runtime's EDAT layer (libs/filesystem/edat.c) refuses license 1/2 files
unless the RIF key is supplied out of band -- $PS3_RIF_KEY (32 hex chars) or
a <file>.rifkey sidecar -- because the key is per-buyer license material and
is deliberately not built in.  This tool performs exactly the derivation the
runtime says it "cannot do for you": RAP -> AES-ECB decrypt with the fixed
rap_aes_key -> 5 RAP/RIF rounds.

The round constants and the round logic are transcribed from psntools'
src/raprif.c (windsurfer1122 & flatz, GPLv3), the same implementation
JihadJackass/Fat-Princess-Recompiled's tools/rap_to_key.py drives through
the psntools package.  The self-test below round-trips rap2rif -> rif2rap;
the real acceptance is the EDAT layer's own fail-closed block-hash check.

Usage:
    python3 tools/rap2rifkey.py <32-hex-rap>       -> prints 32 hex rifkey
    python3 tools/rap2rifkey.py --self-test       -> round-trip check

No key material of any real content is embedded here; the RAP comes from
the operator (the launcher input / the CI dispatch secret) and only the
derived key is printed.
"""

import subprocess
import sys

# AES key for RAP encryption (raprif.c: rap_aes_key)
RAP_AES_KEY = "869F7745C13FD890CCF29188E3CC3EDF"

PBOX = [0x0C, 0x03, 0x06, 0x04, 0x01, 0x0B, 0x0F, 0x08,
        0x02, 0x07, 0x00, 0x05, 0x0A, 0x0E, 0x0D, 0x09]
E1 = [0xA9, 0x3E, 0x1F, 0xD6, 0x7C, 0x55, 0xA3, 0x29,
      0xB7, 0x5F, 0xDD, 0xA6, 0x2A, 0x95, 0xC7, 0xA5]
E2 = [0x67, 0xD4, 0x5D, 0xA3, 0x29, 0x6D, 0x00, 0x6A,
      0x4E, 0x7C, 0x53, 0x7B, 0xF5, 0x53, 0x8C, 0x74]


def _u8(x):
    return x & 0xFF


def rap2rif_rounds(dec: bytes) -> bytes:
    out = bytearray(dec)
    for _ in range(5):
        for i in range(16):
            out[i] ^= E1[i]
        for i in range(15, 0, -1):
            p, pp = PBOX[i], PBOX[i - 1]
            out[p] ^= out[pp]
        carry = 0
        for i in range(16):
            p = PBOX[i]
            ec2 = E2[p]
            kc = _u8(out[p] - carry)
            out[p] = _u8(kc - ec2)
            if carry != 1 or kc != 0xFF:
                carry = 1 if kc < ec2 else 0
    return bytes(out)


def rif2rap_rounds(rif: bytes) -> bytes:
    out = bytearray(rif)
    for _ in range(5):
        carry = 0
        for i in range(16):
            p = PBOX[i]
            ec2 = E2[p]
            kc = _u8(out[p] + ec2)
            out[p] = _u8(kc + carry)
            if carry != 1 or kc != 0xFF:
                carry = 1 if kc < ec2 else 0
        for i in range(1, 16):
            p, pp = PBOX[i], PBOX[i - 1]
            out[p] ^= out[pp]
        for i in range(16):
            out[i] ^= E1[i]
    return bytes(out)


def aes_ecb_decrypt(key_hex: str, data: bytes) -> bytes:
    # openssl is on every runner image; keeps this tool dependency-free.
    p = subprocess.run(
        ["openssl", "enc", "-aes-128-ecb", "-d", "-K", key_hex, "-nopad"],
        input=data, capture_output=True, check=True)
    return p.stdout


def aes_ecb_encrypt(key_hex: str, data: bytes) -> bytes:
    p = subprocess.run(
        ["openssl", "enc", "-aes-128-ecb", "-e", "-K", key_hex, "-nopad"],
        input=data, capture_output=True, check=True)
    return p.stdout


def rap_to_rifkey(rap_hex: str) -> str:
    rap = bytes.fromhex(rap_hex.strip())
    if len(rap) != 16:
        raise SystemExit("the RAP must be exactly 16 bytes (32 hex chars)")
    step1 = aes_ecb_decrypt(RAP_AES_KEY, rap)
    return rap2rif_rounds(step1).hex().upper()


def self_test() -> int:
    # Round-trip: rif2rap(rap2rif(x)) == x for deterministic vectors, and the
    # AES step round-trips too (encrypt then decrypt).
    fails = 0
    for seed in range(8):
        vec = bytes((seed * 37 + i * 11 + 5) & 0xFF for i in range(16))
        back = rif2rap_rounds(rap2rif_rounds(vec))
        ok = back == vec
        print("roundtrip vector %d: %s" % (seed, "ok" if ok else "FAIL"))
        fails += 0 if ok else 1
    for seed in range(4):
        vec = bytes((seed * 91 + i * 29 + 3) & 0xFF for i in range(16))
        back = aes_ecb_decrypt(RAP_AES_KEY, aes_ecb_encrypt(RAP_AES_KEY, vec))
        ok = back == vec
        print("aes-ecb vector %d: %s" % (seed, "ok" if ok else "FAIL"))
        fails += 0 if ok else 1
    print("SELF-TEST %s" % ("PASSED" if fails == 0 else "FAILED(%d)" % fails))
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--self-test":
        sys.exit(self_test())
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    print(rap_to_rifkey(sys.argv[1]))
