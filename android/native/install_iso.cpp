/*
 * install_iso.c -- in-place ISO installer for the Ice Age 3 Android port.
 *
 * The launcher hands the user-picked ISO to this module through SAF (a
 * seekable fd; the file stays wherever the user keeps it -- nothing is moved
 * or copied). Two jobs, both ports of the pipeline's proven Python tools:
 *
 *   ISO9660 walk + extract   -- tools/iso_analyzer.py's IsoReader (PVD at
 *                               sector 16, directory records, extents copied
 *                               to files/game/PS3_GAME/...; movie files are
 *                               skipped while PS3_NO_SAIL is on);
 *   SELF -> ELF              -- demons-souls-recomp tools/decrypt_self.py
 *                               (AES-256-CBC metadata info, AES-128-CTR
 *                               header table and segments, zlib inflate;
 *                               scetool-format key file written by the
 *                               launcher from RPCS3's public key_vault.cpp).
 *
 * The AES primitives (128/256 ECB/CBC/CTR) are implemented here so both the
 * Android build and the host test need no external crypto library.
 *
 *   IA3_INSTALL_TOOL         plain CLI for host/CI: `selftest`,
 *                            `iso-selftest`, `self-decrypt IN -o OUT --keys
 *                            FILE [--rap FILE.rap]`, `iso-extract ISO DEST
 *                            [--movies]`.  The CI decrypts the title's
 *                            EBOOT.BIN with this tool and compares it
 *                            byte-for-byte with the decrypt_self.py output
 *                            the lift consumed.  `--rap` passes the owner's
 *                            own 16-byte .rap for an NPDRM SELF (decision
 *                            D17: personal licence only, never forged).
 *   otherwise (__ANDROID__)  the JNI entry points the launcher's Installer
 *                            class calls (install/decrypt/progress) and the
 *                            Contrast PkgInstaller's decryptSelfFile (D8).
 */
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include <zlib.h>

#ifdef __ANDROID__
#include <jni.h>
#endif

#define SECTOR 2048
#define ISO_MAX_DIR_BYTES (32u * 1024u * 1024u)
#define ISO_MAX_DEPTH 64
#define ISO_MAX_ENTRIES 200000
#define ISO_MAX_FILES 50000

/* ------------------------------------------------------------------ */
/* Minimal AES-128/256 (FIPS-197) with ECB/CBC/CTR.                     */
/* ------------------------------------------------------------------ */

typedef struct {
    uint32_t enc[60];           /* encryption round keys               */
    uint32_t dec[60];           /* decryption round keys               */
    int nr;                     /* 10 (AES-128) / 14 (AES-256)         */
    int nk;                     /* 4 / 8                               */
} AesCtx;

static const uint8_t SBOX[256] = {
    0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b, 0xfe, 0xd7, 0xab, 0x76,
    0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0, 0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0,
    0xb7, 0xfd, 0x93, 0x26, 0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
    0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2, 0xeb, 0x27, 0xb2, 0x75,
    0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0, 0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84,
    0x53, 0xd1, 0x00, 0xed, 0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
    0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f, 0x50, 0x3c, 0x9f, 0xa8,
    0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5, 0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2,
    0xcd, 0x0c, 0x13, 0xec, 0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
    0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14, 0xde, 0x5e, 0x0b, 0xdb,
    0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c, 0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79,
    0xe7, 0xc8, 0x37, 0x6d, 0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
    0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f, 0x4b, 0xbd, 0x8b, 0x8a,
    0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e, 0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e,
    0xe1, 0xf8, 0x98, 0x11, 0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
    0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f, 0xb0, 0x54, 0xbb, 0x16
};

static const uint8_t SBOX_INV[256] = {
    0x52, 0x09, 0x6a, 0xd5, 0x30, 0x36, 0xa5, 0x38, 0xbf, 0x40, 0xa3, 0x9e, 0x81, 0xf3, 0xd7, 0xfb,
    0x7c, 0xe3, 0x39, 0x82, 0x9b, 0x2f, 0xff, 0x87, 0x34, 0x8e, 0x43, 0x44, 0xc4, 0xde, 0xe9, 0xcb,
    0x54, 0x7b, 0x94, 0x32, 0xa6, 0xc2, 0x23, 0x3d, 0xee, 0x4c, 0x95, 0x0b, 0x42, 0xfa, 0xc3, 0x4e,
    0x08, 0x2e, 0xa1, 0x66, 0x28, 0xd9, 0x24, 0xb2, 0x76, 0x5b, 0xa2, 0x49, 0x6d, 0x8b, 0xd1, 0x25,
    0x72, 0xf8, 0xf6, 0x64, 0x86, 0x68, 0x98, 0x16, 0xd4, 0xa4, 0x5c, 0xcc, 0x5d, 0x65, 0xb6, 0x92,
    0x6c, 0x70, 0x48, 0x50, 0xfd, 0xed, 0xb9, 0xda, 0x5e, 0x15, 0x46, 0x57, 0xa7, 0x8d, 0x9d, 0x84,
    0x90, 0xd8, 0xab, 0x00, 0x8c, 0xbc, 0xd3, 0x0a, 0xf7, 0xe4, 0x58, 0x05, 0xb8, 0xb3, 0x45, 0x06,
    0xd0, 0x2c, 0x1e, 0x8f, 0xca, 0x3f, 0x0f, 0x02, 0xc1, 0xaf, 0xbd, 0x03, 0x01, 0x13, 0x8a, 0x6b,
    0x3a, 0x91, 0x11, 0x41, 0x4f, 0x67, 0xdc, 0xea, 0x97, 0xf2, 0xcf, 0xce, 0xf0, 0xb4, 0xe6, 0x73,
    0x96, 0xac, 0x74, 0x22, 0xe7, 0xad, 0x35, 0x85, 0xe2, 0xf9, 0x37, 0xe8, 0x1c, 0x75, 0xdf, 0x6e,
    0x47, 0xf1, 0x1a, 0x71, 0x1d, 0x29, 0xc5, 0x89, 0x6f, 0xb7, 0x62, 0x0e, 0xaa, 0x18, 0xbe, 0x1b,
    0xfc, 0x56, 0x3e, 0x4b, 0xc6, 0xd2, 0x79, 0x20, 0x9a, 0xdb, 0xc0, 0xfe, 0x78, 0xcd, 0x5a, 0xf4,
    0x1f, 0xdd, 0xa8, 0x33, 0x88, 0x07, 0xc7, 0x31, 0xb1, 0x12, 0x10, 0x59, 0x27, 0x80, 0xec, 0x5f,
    0x60, 0x51, 0x7f, 0xa9, 0x19, 0xb5, 0x4a, 0x0d, 0x2d, 0xe5, 0x7a, 0x9f, 0x93, 0xc9, 0x9c, 0xef,
    0xa0, 0xe0, 0x3b, 0x4d, 0xae, 0x2a, 0xf5, 0xb0, 0xc8, 0xeb, 0xbb, 0x3c, 0x83, 0x53, 0x99, 0x61,
    0x17, 0x2b, 0x04, 0x7e, 0xba, 0x77, 0xd6, 0x26, 0xe1, 0x69, 0x14, 0x63, 0x55, 0x21, 0x0c, 0x7d
};

static uint8_t gf_mul(uint8_t x, uint8_t y) {
    uint8_t r = 0;
    while (y) {
        if (y & 1) r ^= x;
        x = (uint8_t)((x << 1) ^ ((x & 0x80) ? 0x1b : 0));
        y >>= 1;
    }
    return r;
}
static uint32_t sub_word(uint32_t w) {
    return ((uint32_t)SBOX[(w >> 24) & 0xff] << 24) | ((uint32_t)SBOX[(w >> 16) & 0xff] << 16) |
           ((uint32_t)SBOX[(w >> 8) & 0xff] << 8) | (uint32_t)SBOX[w & 0xff];
}
static uint32_t rot_word(uint32_t w) { return (w << 8) | (w >> 24); }

static void aes_key_setup(AesCtx* c, const uint8_t* key, int keybits) {
    static const uint8_t RCON[10] = {0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80,0x1b,0x36};
    c->nk = keybits / 32;
    c->nr = c->nk + 6;
    int nw = 4 * (c->nr + 1);
    for (int i = 0; i < c->nk; i++)
        c->enc[i] = ((uint32_t)key[4*i] << 24) | ((uint32_t)key[4*i+1] << 16) |
                    ((uint32_t)key[4*i+2] << 8) | key[4*i+3];
    for (int i = c->nk; i < nw; i++) {
        uint32_t t = c->enc[i - 1];
        if (i % c->nk == 0)
            t = sub_word(rot_word(t)) ^ ((uint32_t)RCON[i / c->nk - 1] << 24);
        else if (c->nk > 6 && i % c->nk == 4)
            t = sub_word(t);
        c->enc[i] = c->enc[i - c->nk] ^ t;
    }
    for (int i = 0; i < nw; i++) c->dec[i] = c->enc[i];
    /* Equivalent inverse cipher: InvMixColumns on every word of the middle
     * round keys (each word is one column of the key schedule state); ARK0
     * (words 0..3) and the LAST round key stay untouched -- for every key
     * size a round key is 4 words. */
    for (int i = 4; i < nw - 4; i++) {
        uint32_t wd = c->dec[i];
        uint8_t b0 = (uint8_t)(wd >> 24), b1 = (uint8_t)(wd >> 16), b2 = (uint8_t)(wd >> 8), b3 = (uint8_t)wd;
        c->dec[i] = ((uint32_t)(gf_mul(b0,14)^gf_mul(b1,11)^gf_mul(b2,13)^gf_mul(b3,9)) << 24) |
                    ((uint32_t)(gf_mul(b0,9)^gf_mul(b1,14)^gf_mul(b2,11)^gf_mul(b3,13)) << 16) |
                    ((uint32_t)(gf_mul(b0,13)^gf_mul(b1,9)^gf_mul(b2,14)^gf_mul(b3,11)) << 8) |
                    (uint32_t)(gf_mul(b0,11)^gf_mul(b1,13)^gf_mul(b2,9)^gf_mul(b3,14));
    }
}

static void aes_encrypt_block(const AesCtx* c, const uint8_t in[16], uint8_t out[16]) {
    uint32_t s0, s1, s2, s3, t0, t1, t2, t3;
    const uint32_t* w = c->enc;
    s0 = ((uint32_t)in[0] << 24) | ((uint32_t)in[1] << 16) | ((uint32_t)in[2] << 8) | in[3];
    s1 = ((uint32_t)in[4] << 24) | ((uint32_t)in[5] << 16) | ((uint32_t)in[6] << 8) | in[7];
    s2 = ((uint32_t)in[8] << 24) | ((uint32_t)in[9] << 16) | ((uint32_t)in[10] << 8) | in[11];
    s3 = ((uint32_t)in[12] << 24) | ((uint32_t)in[13] << 16) | ((uint32_t)in[14] << 8) | in[15];
    s0 ^= w[0]; s1 ^= w[1]; s2 ^= w[2]; s3 ^= w[3];
#define AES_RND(r) do {                                                       \
    /* SubBytes + ShiftRows: column j reads bytes j, j+5, j+10, j+15 */       \
    uint8_t a0 = SBOX[(s0 >> 24) & 0xff], a1 = SBOX[(s1 >> 16) & 0xff],       \
            a2 = SBOX[(s2 >> 8) & 0xff],  a3 = SBOX[s3 & 0xff];               \
    uint8_t b0 = SBOX[(s1 >> 24) & 0xff], b1 = SBOX[(s2 >> 16) & 0xff],       \
            b2 = SBOX[(s3 >> 8) & 0xff],  b3 = SBOX[s0 & 0xff];               \
    uint8_t c0 = SBOX[(s2 >> 24) & 0xff], c1 = SBOX[(s3 >> 16) & 0xff],       \
            c2 = SBOX[(s0 >> 8) & 0xff],  c3 = SBOX[s1 & 0xff];               \
    uint8_t d0 = SBOX[(s3 >> 24) & 0xff], d1 = SBOX[(s0 >> 16) & 0xff],       \
            d2 = SBOX[(s1 >> 8) & 0xff],  d3 = SBOX[s2 & 0xff];               \
    /* MixColumns (2,3,1,1 / 1,2,3,1 / 1,1,2,3 / 3,1,1,2) + AddRoundKey */    \
    t0 = ((uint32_t)(gf_mul(a0,2)^gf_mul(a1,3)^a2^a3) << 24) |                \
         ((uint32_t)(a0^gf_mul(a1,2)^gf_mul(a2,3)^a3) << 16) |                \
         ((uint32_t)(a0^a1^gf_mul(a2,2)^gf_mul(a3,3)) << 8) |                 \
         (uint32_t)(gf_mul(a0,3)^a1^a2^gf_mul(a3,2));                         \
    t1 = ((uint32_t)(gf_mul(b0,2)^gf_mul(b1,3)^b2^b3) << 24) |                \
         ((uint32_t)(b0^gf_mul(b1,2)^gf_mul(b2,3)^b3) << 16) |                \
         ((uint32_t)(b0^b1^gf_mul(b2,2)^gf_mul(b3,3)) << 8) |                 \
         (uint32_t)(gf_mul(b0,3)^b1^b2^gf_mul(b3,2));                         \
    t2 = ((uint32_t)(gf_mul(c0,2)^gf_mul(c1,3)^c2^c3) << 24) |                \
         ((uint32_t)(c0^gf_mul(c1,2)^gf_mul(c2,3)^c3) << 16) |                \
         ((uint32_t)(c0^c1^gf_mul(c2,2)^gf_mul(c3,3)) << 8) |                 \
         (uint32_t)(gf_mul(c0,3)^c1^c2^gf_mul(c3,2));                         \
    t3 = ((uint32_t)(gf_mul(d0,2)^gf_mul(d1,3)^d2^d3) << 24) |                \
         ((uint32_t)(d0^gf_mul(d1,2)^gf_mul(d2,3)^d3) << 16) |                \
         ((uint32_t)(d0^d1^gf_mul(d2,2)^gf_mul(d3,3)) << 8) |                 \
         (uint32_t)(gf_mul(d0,3)^d1^d2^gf_mul(d3,2));                         \
    t0 ^= w[4*(r)]; t1 ^= w[4*(r)+1]; t2 ^= w[4*(r)+2]; t3 ^= w[4*(r)+3];     \
    s0 = t0; s1 = t1; s2 = t2; s3 = t3; } while (0)
    for (int r = 1; r < c->nr; r++) AES_RND(r);
#undef AES_RND
    t0 = ((uint32_t)SBOX[(s0 >> 24) & 0xff] << 24) ^ ((uint32_t)SBOX[(s1 >> 16) & 0xff] << 16) ^
         ((uint32_t)SBOX[(s2 >> 8) & 0xff] << 8) ^ (uint32_t)SBOX[s3 & 0xff] ^ w[4*c->nr];
    t1 = ((uint32_t)SBOX[(s1 >> 24) & 0xff] << 24) ^ ((uint32_t)SBOX[(s2 >> 16) & 0xff] << 16) ^
         ((uint32_t)SBOX[(s3 >> 8) & 0xff] << 8) ^ (uint32_t)SBOX[s0 & 0xff] ^ w[4*c->nr+1];
    t2 = ((uint32_t)SBOX[(s2 >> 24) & 0xff] << 24) ^ ((uint32_t)SBOX[(s3 >> 16) & 0xff] << 16) ^
         ((uint32_t)SBOX[(s0 >> 8) & 0xff] << 8) ^ (uint32_t)SBOX[s1 & 0xff] ^ w[4*c->nr+2];
    t3 = ((uint32_t)SBOX[(s3 >> 24) & 0xff] << 24) ^ ((uint32_t)SBOX[(s0 >> 16) & 0xff] << 16) ^
         ((uint32_t)SBOX[(s1 >> 8) & 0xff] << 8) ^ (uint32_t)SBOX[s2 & 0xff] ^ w[4*c->nr+3];
    out[0] = (uint8_t)(t0 >> 24); out[1] = (uint8_t)(t0 >> 16); out[2] = (uint8_t)(t0 >> 8); out[3] = (uint8_t)t0;
    out[4] = (uint8_t)(t1 >> 24); out[5] = (uint8_t)(t1 >> 16); out[6] = (uint8_t)(t1 >> 8); out[7] = (uint8_t)t1;
    out[8] = (uint8_t)(t2 >> 24); out[9] = (uint8_t)(t2 >> 16); out[10] = (uint8_t)(t2 >> 8); out[11] = (uint8_t)t2;
    out[12] = (uint8_t)(t3 >> 24); out[13] = (uint8_t)(t3 >> 16); out[14] = (uint8_t)(t3 >> 8); out[15] = (uint8_t)t3;
}

static void aes_decrypt_block(const AesCtx* c, const uint8_t in[16], uint8_t out[16]) {
    uint8_t buf[16];
    const uint32_t* w = c->dec;
    uint32_t s0, s1, s2, s3;
    s0 = ((uint32_t)in[0] << 24) | ((uint32_t)in[1] << 16) | ((uint32_t)in[2] << 8) | in[3];
    s1 = ((uint32_t)in[4] << 24) | ((uint32_t)in[5] << 16) | ((uint32_t)in[6] << 8) | in[7];
    s2 = ((uint32_t)in[8] << 24) | ((uint32_t)in[9] << 16) | ((uint32_t)in[10] << 8) | in[11];
    s3 = ((uint32_t)in[12] << 24) | ((uint32_t)in[13] << 16) | ((uint32_t)in[14] << 8) | in[15];
    s0 ^= w[4*c->nr]; s1 ^= w[4*c->nr+1]; s2 ^= w[4*c->nr+2]; s3 ^= w[4*c->nr+3];
#define AES_IRND(r) do {                                                      \
    /* InvShiftRows + InvSubBytes: column j reads bytes 0, 13, 10, 7 (+4j) */ \
    uint8_t a0 = SBOX_INV[(s0 >> 24) & 0xff], a1 = SBOX_INV[(s3 >> 16) & 0xff],\
            a2 = SBOX_INV[(s2 >> 8) & 0xff],  a3 = SBOX_INV[s1 & 0xff];       \
    uint8_t b0 = SBOX_INV[(s1 >> 24) & 0xff], b1 = SBOX_INV[(s0 >> 16) & 0xff],\
            b2 = SBOX_INV[(s3 >> 8) & 0xff],  b3 = SBOX_INV[s2 & 0xff];       \
    uint8_t c0 = SBOX_INV[(s2 >> 24) & 0xff], c1 = SBOX_INV[(s1 >> 16) & 0xff],\
            c2 = SBOX_INV[(s0 >> 8) & 0xff],  c3 = SBOX_INV[s3 & 0xff];       \
    uint8_t d0 = SBOX_INV[(s3 >> 24) & 0xff], d1 = SBOX_INV[(s2 >> 16) & 0xff],\
            d2 = SBOX_INV[(s1 >> 8) & 0xff],  d3 = SBOX_INV[s0 & 0xff];       \
    /* InvMixColumns (14,11,13,9 / 9,14,11,13 / 13,9,14,11 / 11,13,9,14) */   \
    s0 = ((uint32_t)(gf_mul(a0,14)^gf_mul(a1,11)^gf_mul(a2,13)^gf_mul(a3,9)) << 24) | \
         ((uint32_t)(gf_mul(a0,9)^gf_mul(a1,14)^gf_mul(a2,11)^gf_mul(a3,13)) << 16) |  \
         ((uint32_t)(gf_mul(a0,13)^gf_mul(a1,9)^gf_mul(a2,14)^gf_mul(a3,11)) << 8) |   \
         (uint32_t)(gf_mul(a0,11)^gf_mul(a1,13)^gf_mul(a2,9)^gf_mul(a3,14));           \
    s1 = ((uint32_t)(gf_mul(b0,14)^gf_mul(b1,11)^gf_mul(b2,13)^gf_mul(b3,9)) << 24) | \
         ((uint32_t)(gf_mul(b0,9)^gf_mul(b1,14)^gf_mul(b2,11)^gf_mul(b3,13)) << 16) |  \
         ((uint32_t)(gf_mul(b0,13)^gf_mul(b1,9)^gf_mul(b2,14)^gf_mul(b3,11)) << 8) |   \
         (uint32_t)(gf_mul(b0,11)^gf_mul(b1,13)^gf_mul(b2,9)^gf_mul(b3,14));           \
    s2 = ((uint32_t)(gf_mul(c0,14)^gf_mul(c1,11)^gf_mul(c2,13)^gf_mul(c3,9)) << 24) | \
         ((uint32_t)(gf_mul(c0,9)^gf_mul(c1,14)^gf_mul(c2,11)^gf_mul(c3,13)) << 16) |  \
         ((uint32_t)(gf_mul(c0,13)^gf_mul(c1,9)^gf_mul(c2,14)^gf_mul(c3,11)) << 8) |   \
         (uint32_t)(gf_mul(c0,11)^gf_mul(c1,13)^gf_mul(c2,9)^gf_mul(c3,14));           \
    s3 = ((uint32_t)(gf_mul(d0,14)^gf_mul(d1,11)^gf_mul(d2,13)^gf_mul(d3,9)) << 24) | \
         ((uint32_t)(gf_mul(d0,9)^gf_mul(d1,14)^gf_mul(d2,11)^gf_mul(d3,13)) << 16) |  \
         ((uint32_t)(gf_mul(d0,13)^gf_mul(d1,9)^gf_mul(d2,14)^gf_mul(d3,11)) << 8) |   \
         (uint32_t)(gf_mul(d0,11)^gf_mul(d1,13)^gf_mul(d2,9)^gf_mul(d3,14));           \
    s0 ^= w[4*(r)]; s1 ^= w[4*(r)+1]; s2 ^= w[4*(r)+2]; s3 ^= w[4*(r)+3]; } while (0)
    for (int r = c->nr - 1; r > 0; r--) AES_IRND(r);
#undef AES_IRND
    buf[0]  = SBOX_INV[(s0 >> 24) & 0xff]; buf[1]  = SBOX_INV[(s3 >> 16) & 0xff];
    buf[2]  = SBOX_INV[(s2 >> 8) & 0xff];  buf[3]  = SBOX_INV[s1 & 0xff];
    buf[4]  = SBOX_INV[(s1 >> 24) & 0xff]; buf[5]  = SBOX_INV[(s0 >> 16) & 0xff];
    buf[6]  = SBOX_INV[(s3 >> 8) & 0xff];  buf[7]  = SBOX_INV[s2 & 0xff];
    buf[8]  = SBOX_INV[(s2 >> 24) & 0xff]; buf[9]  = SBOX_INV[(s1 >> 16) & 0xff];
    buf[10] = SBOX_INV[(s0 >> 8) & 0xff];  buf[11] = SBOX_INV[s3 & 0xff];
    buf[12] = SBOX_INV[(s3 >> 24) & 0xff]; buf[13] = SBOX_INV[(s2 >> 16) & 0xff];
    buf[14] = SBOX_INV[(s1 >> 8) & 0xff];  buf[15] = SBOX_INV[s0 & 0xff];
    for (int i = 0; i < 16; i++)
        out[i] = buf[i] ^ (uint8_t)(w[i / 4] >> (24 - 8 * (i % 4)));
}

static void aes_cbc(const AesCtx* c, const uint8_t iv[16], const uint8_t* in, size_t n,
                    uint8_t* out, int decrypt) {
    uint8_t prev[16], buf[16];
    memcpy(prev, iv, 16);
    for (size_t i = 0; i + 16 <= n; i += 16) {
        if (decrypt) {
            uint8_t ct[16];          /* keep the ciphertext: out may alias in */
            memcpy(ct, in + i, 16);
            aes_decrypt_block(c, in + i, buf);
            for (int j = 0; j < 16; j++) out[i + j] = buf[j] ^ prev[j];
            memcpy(prev, ct, 16);
        } else {
            for (int j = 0; j < 16; j++) buf[j] = in[i + j] ^ prev[j];
            aes_encrypt_block(c, buf, out + i);
            memcpy(prev, out + i, 16);
        }
    }
}
/* Whole 128-bit big-endian counter, the way decrypt_self.py's
 * AES.MODE_CTR(nonce=b'', initial_value=iv) counts. */
static void aes_ctr(const AesCtx* c, const uint8_t iv[16], const uint8_t* in, size_t n, uint8_t* out) {
    uint8_t ctr[16], ks[16];
    memcpy(ctr, iv, 16);
    for (size_t i = 0; i < n; i += 16) {
        aes_encrypt_block(c, ctr, ks);
        size_t m = n - i < 16 ? n - i : 16;
        for (size_t j = 0; j < m; j++) out[i + j] = in[i + j] ^ ks[j];
        for (int b = 15; b >= 0; b--) if (++ctr[b] != 0) break;
    }
}

/* ------------------------------------------------------------------ */
/* ISO9660 (PVD) over a seekable fd -- the port of tools/iso_analyzer.py */
/* ------------------------------------------------------------------ */

typedef struct {
    int fd;
    uint64_t size;
    uint32_t root_lba, root_size;
    /* extraction progress (volatile: Java polls it) */
    volatile uint32_t files_done, files_total;
    volatile uint64_t bytes_done, bytes_total;
    volatile int phase;      /* 1 scanning, 2 extracting, 3 done, <=0 error id */
    volatile int cancel;
} Iso;

static const char* iso_errstr(int e) {
    switch (e) {
        case 1: return "no ISO9660 primary volume descriptor at sector 16";
        case 2: return "extent out of ISO bounds";
        case 3: return "truncated ISO extent";
        case 4: return "corrupt ISO9660 directory record";
        case 5: return "directory too large / too deep / too many entries";
        case 6: return "write failed (disk full?)";
        case 7: return "not a SELF (no SCE\\0 magic)";
        case 8: return "not a 64-bit PPU SELF (or the ELF header is missing)";
        case 9: return "SELF header truncated";
        case 10: return "metadata info did not decrypt (wrong key)";
        case 11: return "bad SELF metadata";
        case 12: return "no SELF key for this program type / key revision in the key file";
        case 13: return "decrypted ELF does not look right (wrong key?)";
        case 14: return "already a plain ELF";
        case 15: return "key file unreadable";
        case 16: return "segment does not inflate (wrong key?)";
        default: return "unknown error";
    }
}

static int extent_ok(const Iso* iso, uint32_t lba, uint32_t size) {
    uint64_t start = (uint64_t)lba * SECTOR;
    if (start > iso->size) return 0;
    return (uint64_t)size <= iso->size - start;
}

static int pread_full(int fd, void* buf, size_t n, uint64_t off) {
    uint8_t* p = (uint8_t*)buf;
    while (n) {
        ssize_t r = pread(fd, p, n, (off_t)off);
        if (r <= 0) return -1;
        p += r; n -= (size_t)r; off += (uint64_t)r;
    }
    return 0;
}

static uint32_t rd32le(const uint8_t* p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static int iso_open(Iso* iso, int fd) {
    memset(iso, 0, sizeof *iso);
    iso->fd = fd;
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size < (off_t)(17 * SECTOR)) return 1;
    iso->size = (uint64_t)st.st_size;
    uint8_t pvd[SECTOR];
    if (pread_full(fd, pvd, SECTOR, 16 * SECTOR) != 0) return 3;
    if (pvd[0] != 1 || memcmp(pvd + 1, "CD001", 5) != 0 || pvd[6] != 1) return 1;
    const uint8_t* root = pvd + 156;
    if (root[0] < 34) return 4;
    iso->root_lba = rd32le(root + 2);
    iso->root_size = rd32le(root + 10);
    if (!extent_ok(iso, iso->root_lba, iso->root_size)) return 2;
    return 0;
}

static int looks_like_movie(const char* path) {
    size_t n = strlen(path);
    return (n > 4 && strcasecmp(path + n - 4, ".sfd") == 0) ||
           (n > 4 && strcasecmp(path + n - 4, ".pam") == 0);
}

static void mkdirs_host(const char* path) {
    char tmp[2048];
    snprintf(tmp, sizeof tmp, "%s", path);
    for (char* p = tmp + 1; *p; p++)
        if (*p == '/') { *p = 0; mkdir(tmp, 0775); *p = '/'; }
    mkdir(tmp, 0775);
}

typedef struct {
    const char* dest;      /* destination root (files/game) */
    int movies;            /* include movie files */
    int scanning;
} Extract;

/* Recursive walk: counting pass (scanning=1) then the copy pass. The layout
 * follows iso_analyzer.py's list_dir/walk exactly (record lengths, sector
 * gap skip, ';' version strip, '/'/'\\' sanitising, depth cap). */
static int walk_rec(Iso* iso, uint32_t lba, uint32_t size, const char* prefix, int depth,
                    Extract* x, uint32_t* budget) {
    if (depth > ISO_MAX_DEPTH) return 5;
    if (size > ISO_MAX_DIR_BYTES) return 5;
    uint8_t* data = (uint8_t*)malloc(size ? size : 1);
    if (!data) return 6;
    if (pread_full(iso->fd, data, size, (uint64_t)lba * SECTOR) != 0) { free(data); return 3; }
    int rc = 0;
    size_t pos = 0;
    while (pos < size) {
        if (iso->cancel) { rc = 6; break; }
        uint8_t len = data[pos];
        if (len == 0) { pos = ((pos / SECTOR) + 1) * SECTOR; continue; }
        if (len < 34 || pos + len > size) { rc = 4; break; }
        const uint8_t* rec = data + pos;
        uint8_t name_len = rec[32];
        if (33 + name_len > len) { rc = 4; break; }
        if (name_len == 1 && (rec[33] == 0 || rec[33] == 1)) { pos += len; continue; }
        char name[256];
        size_t n = name_len < sizeof name - 1 ? name_len : sizeof name - 1;
        for (size_t i = 0; i < n; i++) {
            char ch = (char)rec[33 + i];
            if (ch == '/' || ch == '\\') ch = '_';
            name[i] = ch;
        }
        name[n] = 0;
        char* semi = strchr(name, ';');
        if (semi) *semi = 0;
        uint32_t e_lba = rd32le(rec + 2);
        uint32_t e_size = rd32le(rec + 10);
        int is_dir = (rec[25] & 0x02) != 0;
        if (!is_dir && !extent_ok(iso, e_lba, e_size)) { rc = 2; break; }
        if ((*budget)-- == 0) { rc = 5; break; }
        char rel[1024];
        snprintf(rel, sizeof rel, "%s%s", prefix, name);
        if (is_dir) {
            char pre[1100];
            snprintf(pre, sizeof pre, "%s/", rel);
            rc = walk_rec(iso, e_lba, e_size, pre, depth + 1, x, budget);
            if (rc) break;
        } else {
            int skip = !x->movies && looks_like_movie(rel);
            if (x->scanning) {
                if (!skip) { iso->files_total++; iso->bytes_total += e_size; }
            } else if (!skip) {
                char dest[2048];
                snprintf(dest, sizeof dest, "%s/%s", x->dest, rel);
                {
                    char ddir[2048];
                    snprintf(ddir, sizeof ddir, "%s", dest);
                    char* slash = strrchr(ddir, '/');
                    if (slash) *slash = 0;
                    mkdirs_host(ddir);
                }
                char part[2100];
                snprintf(part, sizeof part, "%s.part", dest);
                int out = open(part, O_WRONLY | O_CREAT | O_TRUNC, 0644);
                if (out < 0) { rc = 6; break; }
                uint64_t off = (uint64_t)e_lba * SECTOR;
                uint32_t left = e_size;
                static uint8_t buf[64 * 1024];
                int wrc = 0;
                while (left) {
                    size_t chunk = left < sizeof buf ? left : sizeof buf;
                    if (pread_full(iso->fd, buf, chunk, off) != 0) { wrc = 3; break; }
                    if (write(out, buf, chunk) != (ssize_t)chunk) { wrc = 6; break; }
                    off += chunk; left -= (uint32_t)chunk;
                    iso->bytes_done += chunk;
                }
                close(out);
                if (wrc) { unlink(part); rc = wrc; break; }
                if (rename(part, dest) != 0) { unlink(part); rc = 6; break; }
                iso->files_done++;
            }
        }
        pos += len;
    }
    free(data);
    return rc;
}

static int iso_extract(Iso* iso, const char* dest, int movies) {
    Extract x = { dest, movies, 1 };   /* pass 1: count only */
    uint32_t budget = ISO_MAX_ENTRIES;
    iso->phase = 1;
    int rc = walk_rec(iso, iso->root_lba, iso->root_size, "", 0, &x, &budget);
    if (rc) { iso->phase = -rc; return rc; }
    x.scanning = 0;                    /* pass 2: copy the files */
    iso->phase = 2;
    budget = ISO_MAX_ENTRIES;
    rc = walk_rec(iso, iso->root_lba, iso->root_size, "", 0, &x, &budget);
    iso->phase = rc ? -rc : 3;
    return rc;
}

/* ------------------------------------------------------------------ */
/* SELF -> ELF: the port of demons-souls-recomp tools/decrypt_self.py.  */
/* ------------------------------------------------------------------ */

#define KEY_REV_DEBUG 0x8000
static const char* program_type_name(uint32_t t) {
    switch (t) {
        case 1: return "LV0"; case 2: return "LV1"; case 3: return "LV2";
        case 4: return "APP"; case 5: return "ISO"; case 6: return "LDR";
        case 8: return "NPDRM"; default: return "?";
    }
}

typedef struct { char ptype[16]; uint32_t rev; uint8_t erk[32]; uint8_t riv[16]; } SelfKey;
typedef struct { char name[64]; uint8_t* val; size_t len; } NamedKey;
typedef struct { SelfKey keys[64]; int nkeys; NamedKey named[16]; int nnamed; } KeyFile;

static int hex_decode(const char* s, uint8_t* out, size_t outmax, size_t* outlen) {
    uint8_t tmp[512];
    size_t n = 0;
    for (const char* p = s; *p; p++) {
        if (*p == ' ' || *p == ',' || *p == '\t') continue;
        if (p == s && p[0] == '0' && (p[1] == 'x' || p[1] == 'X')) { p++; continue; }
        char c = *p;
        uint8_t v;
        if (c >= '0' && c <= '9') v = (uint8_t)(c - '0');
        else if (c >= 'a' && c <= 'f') v = (uint8_t)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') v = (uint8_t)(c - 'A' + 10);
        else return -1;
        if (n & 1) tmp[n / 2] |= v;
        else { if (n / 2 >= sizeof tmp) return -1; tmp[n / 2] = (uint8_t)(v << 4); }
        n++;
    }
    if (n & 1) return -1;
    *outlen = n / 2;
    if (*outlen > outmax) return -1;
    memcpy(out, tmp, *outlen);
    return 0;
}


static void keyfile_parse(KeyFile* k, const char* text) {
    memset(k, 0, sizeof *k);
    char blockname[64] = "";
    int in_block = 0;
    char type[32] = "", ptype[32] = "", revision[32] = "", erk[256] = "", riv[256] = "", key[256] = "";
    const char* p = text;
    while (*p) {
        char line[600];
        size_t n = 0;
        while (*p && *p != '\n' && n + 1 < sizeof line) line[n++] = *p++;
        while (*p && *p != '\n') p++;
        if (*p == '\n') p++;
        line[n] = 0;
        char* hash = strchr(line, '#');
        if (hash) *hash = 0;
        char* s = line;
        while (*s == ' ' || *s == '\t' || *s == '\r') s++;
        char* e = s + strlen(s);
        while (e > s && (e[-1] == ' ' || e[-1] == '\t' || e[-1] == '\r')) *--e = 0;
        if (!*s || *s == ';') continue;
        if (*s == '[' && e > s && e[-1] == ']') {
            /* finish the previous block */
            if (in_block && erk[0] && riv[0] && revision[0] && strcasecmp(type, "SELF") == 0 && k->nkeys < 64) {
                SelfKey* sk = &k->keys[k->nkeys++];
                snprintf(sk->ptype, sizeof sk->ptype, "%s", ptype);
                sk->rev = (uint32_t)strtoul(revision, NULL, 16);
                size_t l;
                if (hex_decode(erk, sk->erk, 32, &l) != 0 || l != 32 ||
                    hex_decode(riv, sk->riv, 16, &l) != 0 || l != 16) k->nkeys--;
            }
            if (in_block && key[0] && !erk[0] && !riv[0] && k->nnamed < 16) {
                NamedKey* nk = &k->named[k->nnamed++];
                snprintf(nk->name, sizeof nk->name, "%s", blockname);
                size_t l;
                nk->val = (uint8_t*)malloc(512);
                if (hex_decode(key, nk->val, 512, &l) != 0) { k->nnamed--; free(nk->val); }
                else nk->len = l;
            }
            e[-1] = 0;
            snprintf(blockname, sizeof blockname, "%s", s + 1);
            type[0] = ptype[0] = revision[0] = erk[0] = riv[0] = key[0] = 0;
            in_block = 1;
            continue;
        }
        char* eq = strchr(s, '=');
        if (!eq) continue;
        *eq = 0;
        char* val = eq + 1;
        if (!in_block) {
            if (k->nnamed < 16) {
                NamedKey* nk = &k->named[k->nnamed++];
                snprintf(nk->name, sizeof nk->name, "%s", s);
                size_t l;
                nk->val = (uint8_t*)malloc(512);
                if (hex_decode(val, nk->val, 512, &l) != 0) { k->nnamed--; free(nk->val); }
                else nk->len = l;
            }
            continue;
        }
        if (strcasecmp(s, "type") == 0 || strcasecmp(s, "category") == 0) snprintf(type, sizeof type, "%s", val);
        else if (strcasecmp(s, "self_type") == 0 || strcasecmp(s, "program_type") == 0) snprintf(ptype, sizeof ptype, "%s", val);
        else if (strcasecmp(s, "revision") == 0) snprintf(revision, sizeof revision, "%s", val);
        else if (strcasecmp(s, "erk") == 0) snprintf(erk, sizeof erk, "%s", val);
        else if (strcasecmp(s, "riv") == 0) snprintf(riv, sizeof riv, "%s", val);
        else if (strcasecmp(s, "key") == 0) snprintf(key, sizeof key, "%s", val);
    }
    if (in_block && erk[0] && riv[0] && revision[0] && strcasecmp(type, "SELF") == 0 && k->nkeys < 64) {
        SelfKey* sk = &k->keys[k->nkeys++];
        snprintf(sk->ptype, sizeof sk->ptype, "%s", ptype);
        sk->rev = (uint32_t)strtoul(revision, NULL, 16);
        size_t l;
        if (hex_decode(erk, sk->erk, 32, &l) != 0 || l != 32 ||
            hex_decode(riv, sk->riv, 16, &l) != 0 || l != 16) k->nkeys--;
    }
    /* the trailing [name] key= block (e.g. rap_key) is finished here too */
    if (in_block && key[0] && !erk[0] && !riv[0] && k->nnamed < 16) {
        NamedKey* nk = &k->named[k->nnamed++];
        snprintf(nk->name, sizeof nk->name, "%s", blockname);
        size_t l;
        nk->val = (uint8_t*)malloc(512);
        if (hex_decode(key, nk->val, 512, &l) != 0) { k->nnamed--; free(nk->val); }
        else nk->len = l;
    }
}

static int keyfile_self_key(const KeyFile* k, const char* ptype, uint32_t rev,
                            uint8_t erk[32], uint8_t riv[16]) {
    for (int i = 0; i < k->nkeys; i++)
        if (strcmp(k->keys[i].ptype, ptype) == 0 && k->keys[i].rev == rev) {
            memcpy(erk, k->keys[i].erk, 32);
            memcpy(riv, k->keys[i].riv, 16);
            return 0;
        }
    return -1;
}

/* The [name] key= blocks of the key file (NP_klic_key, NP_klic_free, rap_key). */
static const NamedKey* keyfile_named(const KeyFile* k, const char* name) {
    for (int i = 0; i < k->nnamed; i++)
        if (strcmp(k->named[i].name, name) == 0) return &k->named[i];
    return NULL;
}

typedef struct {
    uint64_t data_off, data_size;
    uint32_t type, prog_idx, hashed, sha1_idx, encrypted, key_idx, iv_idx, compressed;
} SceSection;

static uint64_t be64(const uint8_t* p) {
    uint64_t v = 0;
    for (int i = 0; i < 8; i++) v = (v << 8) | p[i];
    return v;
}
static uint32_t be32(const uint8_t* p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}
static uint16_t be16(const uint8_t* p) { return (uint16_t)((p[0] << 8) | p[1]); }

static const char* g_err;

static int sce_metadata(const uint8_t* d, size_t dlen, uint64_t off, uint64_t header_len,
                        const uint8_t info_in[64], SceSection* secs, int* nsec_out,
                        uint8_t dkeys[][16], int* nkeys_out) {
    const uint8_t* info = info_in;
    static const uint8_t zero16[16] = {0};
    if (memcmp(info + 16, zero16, 16) != 0 || memcmp(info + 48, zero16, 16) != 0) {
        g_err = "metadata info did not decrypt (wrong key)"; return 10;
    }
    if (header_len > dlen || header_len < off + 0x40 + 0x20) { g_err = "bad SCE header length"; return 11; }
    size_t hdr_len = (size_t)(header_len - (off + 0x40));
    uint8_t* hdrs = (uint8_t*)malloc(hdr_len);
    if (!hdrs) return 6;
    AesCtx c;
    aes_key_setup(&c, info, 128);
    uint8_t ctr_iv[16];
    memcpy(ctr_iv, info + 32, 16);
    aes_ctr(&c, ctr_iv, d + off + 0x40, hdr_len, hdrs);
    uint32_t nsec = be32(hdrs + 12), nkeys = be32(hdrs + 16);
    if (!(nsec > 0 && nsec < 256 && nkeys > 0 && nkeys < 1024) ||
        0x20u + (uint64_t)nsec * 0x30 + (uint64_t)nkeys * 0x10 > hdr_len) {
        free(hdrs); g_err = "implausible metadata"; return 11;
    }
    for (uint32_t i = 0; i < nsec; i++) {
        const uint8_t* s = hdrs + 0x20 + i * 0x30;
        SceSection* sec = &secs[i];
        sec->data_off = be64(s); sec->data_size = be64(s + 8);
        sec->type = be32(s + 16); sec->prog_idx = be32(s + 20);
        sec->hashed = be32(s + 24); sec->sha1_idx = be32(s + 28);
        sec->encrypted = be32(s + 32); sec->key_idx = be32(s + 36);
        sec->iv_idx = be32(s + 40); sec->compressed = be32(s + 44);
    }
    for (uint32_t i = 0; i < nkeys; i++)
        memcpy(dkeys[i], hdrs + 0x20 + nsec * 0x30 + i * 0x10, 16);
    *nsec_out = (int)nsec; *nkeys_out = (int)nkeys;
    free(hdrs);
    return 0;
}

/* rap2rifkey.py's rap_to_rif (the public RPCS3 Crypto/key_vault.cpp
 * conversion, MIT tools/rap2rifkey.py, SamiEnazi/infamous2-port@bb088e18):
 * AES-128-ECB decrypt of the owner's .rap under the RAP key, then five
 * rounds of the P-box / E1 / E2 mixing. Used only for the owner's own
 * licence file (decision D17), never to forge one. */
static const uint8_t RIF_PBOX[16] = {
    0x0C, 0x03, 0x06, 0x04, 0x01, 0x0B, 0x0F, 0x08,
    0x02, 0x07, 0x00, 0x05, 0x0A, 0x0E, 0x0D, 0x09};
static const uint8_t RIF_E1[16] = {
    0xA9, 0x3E, 0x1F, 0xD6, 0x7C, 0x55, 0xA3, 0x29,
    0xB7, 0x5F, 0xDD, 0xA6, 0x2A, 0x95, 0xC7, 0xA5};
static const uint8_t RIF_E2[16] = {
    0x67, 0xD4, 0x5D, 0xA3, 0x29, 0x6D, 0x00, 0x6A,
    0x4E, 0x7C, 0x53, 0x7B, 0xF5, 0x53, 0x8C, 0x74};

static void rap_to_rif(const uint8_t rap[16], const uint8_t rap_key[16],
                       uint8_t out[16]) {
    AesCtx c;
    aes_key_setup(&c, rap_key, 128);
    aes_decrypt_block(&c, rap, out);
    for (int round = 0; round < 5; round++) {
        int i;
        for (i = 0; i < 16; i++) {
            uint8_t p = RIF_PBOX[i];
            out[p] ^= RIF_E1[p];
        }
        for (i = 15; i > 0; i--) {
            uint8_t p = RIF_PBOX[i], pp = (uint8_t)RIF_PBOX[i - 1];
            out[p] ^= out[pp];
        }
        unsigned o = 0;
        for (i = 0; i < 16; i++) {
            uint8_t p = RIF_PBOX[i];
            unsigned kc = ((unsigned)out[p] - o) & 0xFF;
            unsigned ec2 = RIF_E2[p];
            if (o != 1 || kc != 0xFF) {
                o = (kc < ec2) ? 1u : 0u;
                out[p] = (uint8_t)((kc - ec2) & 0xFF);
            } else if (kc == 0xFF) {
                out[p] = (uint8_t)((kc - ec2) & 0xFF);
            } else {
                out[p] = (uint8_t)kc;
            }
        }
    }
}

/* decrypt_self.py's Self.to_elf: build the ELF in memory.  */
int ia3_self_decrypt_buffer(const uint8_t* d, size_t dlen, const char* keys_text,
                            uint8_t** out, size_t* outlen, const char** errmsg,
                            const uint8_t* rap, size_t rap_len) {
    g_err = NULL;
    *errmsg = NULL;
    KeyFile kf;
    keyfile_parse(&kf, keys_text);
    if (kf.nkeys == 0 && kf.nnamed == 0) { *errmsg = iso_errstr(15); return 15; }
    if (dlen < 0x70 || memcmp(d, "SCE\0", 4) != 0) { *errmsg = iso_errstr(7); return 7; }
    uint16_t key_revision = be16(d + 8);
    uint16_t header_type = be16(d + 10);
    uint32_t meta_off = be32(d + 12);
    uint64_t header_len = be64(d + 16);
    if (header_type != 1) { *errmsg = "SCE header type is not a SELF"; return 8; }
    uint64_t app_info_off = be64(d + 0x28);
    uint64_t elf_off = be64(d + 0x30);
    uint64_t phdr_off = be64(d + 0x38);
    uint64_t shdr_off = be64(d + 0x40);
    if (app_info_off + 0x20 > dlen || elf_off + 0x40 > dlen) { *errmsg = iso_errstr(9); return 9; }
    uint32_t program_type = be32(d + app_info_off + 12);   /* '>QIIQ': auth_id, vendor_id, program_type, app_version */
    const uint8_t* eh = d + elf_off;
    if (memcmp(eh, "\177ELF", 4) != 0) { *errmsg = "the embedded ELF header is missing"; return 8; }
    if (eh[4] != 2) { *errmsg = "a 32-bit ELF (an SPU image?): only 64-bit PPU ELFs are handled"; return 8; }
    uint64_t e_shoff = be64(eh + 0x28);
    int e_phentsize = be16(eh + 0x36), e_phnum = be16(eh + 0x38);
    int e_shentsize = be16(eh + 0x3a), e_shnum = be16(eh + 0x3c);
    (void)e_shoff;
    if (e_phentsize != 0x38 || (e_shnum && e_shentsize != 0x40)) { *errmsg = "unexpected ELF header/entry sizes"; return 9; }
    if (e_phnum > 16) { *errmsg = "too many program headers"; return 9; }
    if (phdr_off + (uint64_t)e_phnum * 0x38 > dlen) { *errmsg = iso_errstr(9); return 9; }
    uint64_t phdrs[16][8];
    for (int i = 0; i < e_phnum; i++) {
        const uint8_t* p = d + phdr_off + (size_t)i * 0x38;
        phdrs[i][0] = be32(p);         /* p_type */
        phdrs[i][1] = be32(p + 4);     /* p_flags */
        phdrs[i][2] = be64(p + 8);     /* p_offset */
        phdrs[i][3] = be64(p + 16);    /* p_vaddr */
        phdrs[i][4] = be64(p + 24);    /* p_paddr */
        phdrs[i][5] = be64(p + 32);    /* p_filesz */
        phdrs[i][6] = be64(p + 40);    /* p_memsz */
        phdrs[i][7] = be64(p + 48);    /* p_align */
    }

    uint8_t info[64];
    if (0x20 + (uint64_t)meta_off + 0x40 > dlen) { *errmsg = iso_errstr(9); return 9; }
    memcpy(info, d + 0x20 + meta_off, 0x40);
    const char* ptype = program_type_name(program_type);
    if (!(key_revision & KEY_REV_DEBUG)) {
        /* decrypt_self.py's klicensee(): a PSN SELF (NPDRM) wraps the
         * metadata key twice more -- klicensee under NP_klic_key (ECB), then
         * the metadata info under klicensee (CBC, zero IV). Licence 1/2
         * klicensee comes from the owner's own .rap (rap_to_rif); licence 3
         * (free) from the published NP_klic_free. A disc SELF has no NPD
         * control block and skips this entirely. */
        uint8_t klic[16];
        int have_klic = 0;
        uint64_t ctrl_off = be64(d + 0x58), ctrl_size = be64(d + 0x60);
        if (ctrl_off && ctrl_size && ctrl_off + ctrl_size <= dlen) {
            const uint8_t* ctrl = d + ctrl_off;
            const uint8_t* npd = NULL;
            for (uint64_t i = 0; i + 4 <= ctrl_size; i++)
                if (memcmp(ctrl + i, "NPD\0", 4) == 0) { npd = ctrl + i; break; }
            if (npd) {
                uint64_t ni = (uint64_t)(npd - ctrl);
                if (ni + 0x40 > ctrl_size) {
                    *errmsg = "NPDRM control info truncated"; return 17;
                }
                uint32_t lic = be32(npd + 8);
                if (lic == 1 || lic == 2) {
                    const NamedKey* rk = keyfile_named(&kf, "rap_key");
                    if (!rap || rap_len != 16 || !rk || rk->len != 16) {
                        *errmsg = "NPDRM licence 1/2: the owner's .rap (16 bytes) and rap_key are needed";
                        return 17;
                    }
                    rap_to_rif(rap, rk->val, klic);
                    have_klic = 1;
                } else if (lic == 3) {
                    const NamedKey* nk = keyfile_named(&kf, "NP_klic_free");
                    if (!nk || nk->len != 16) {
                        *errmsg = "NPDRM licence 3: no NP_klic_free in the key file";
                        return 17;
                    }
                    memcpy(klic, nk->val, 16);
                    have_klic = 1;
                } else {
                    *errmsg = "unknown NPDRM licence type";
                    return 17;
                }
            }
        }
        if (have_klic) {
            const NamedKey* nk = keyfile_named(&kf, "NP_klic_key");
            if (!nk || nk->len != 16) {
                *errmsg = "no NP_klic_key in the key file"; return 17;
            }
            AesCtx kc;
            aes_key_setup(&kc, nk->val, 128);
            uint8_t k[16], zeroiv[16] = {0};
            aes_decrypt_block(&kc, klic, k);
            AesCtx c0;
            aes_key_setup(&c0, k, 128);
            aes_cbc(&c0, zeroiv, info, 64, info, 1);
        }
        uint8_t erk[32], riv[16];
        if (keyfile_self_key(&kf, ptype, key_revision, erk, riv) != 0) {
            *errmsg = iso_errstr(12); return 12;
        }
        AesCtx c;
        aes_key_setup(&c, erk, 256);
        aes_cbc(&c, riv, info, 64, info, 1);
    }
    SceSection secs[255];
    static uint8_t dkeys_store[256][16];
    int nsec = 0, nkeys = 0;
    int rc = sce_metadata(d, dlen, 0x20 + meta_off, header_len, info, secs, &nsec, dkeys_store, &nkeys);
    if (rc) { *errmsg = g_err ? g_err : iso_errstr(11); return rc; }

    size_t cap = dlen + 0x1000;
    uint8_t* o = (uint8_t*)calloc(1, cap);
    if (!o) { *errmsg = "out of memory"; return 6; }
    size_t out_len = 0;
#define PUT(off_, blob_, blen_)                                              \
    do {                                                                     \
        size_t _o = (size_t)(off_), _n = (size_t)(blen_);                    \
        if (_o + _n > cap) {                                                 \
            size_t nc = _o + _n + 0x1000;                                    \
            uint8_t* q = (uint8_t*)realloc(o, nc);                           \
            if (!q) { free(o); *errmsg = "out of memory"; return 6; }        \
            o = q; cap = nc;                                                 \
        }                                                                    \
        memcpy(o + _o, (blob_), _n);                                         \
        if (_o + _n > out_len) out_len = _o + _n;                            \
    } while (0)
    PUT(0, eh, 0x40);
    PUT(0x40, d + phdr_off, (size_t)e_phnum * 0x38);
    for (int i = 0; i < nsec; i++) {
        const SceSection* s = &secs[i];
        if (s->type != 2) continue;
        if (s->prog_idx >= (uint32_t)e_phnum) { free(o); *errmsg = "section names a program header out of range"; return 11; }
        uint64_t p_offset = phdrs[s->prog_idx][2], p_filesz = phdrs[s->prog_idx][5];
        if (s->data_off + s->data_size > dlen) { free(o); *errmsg = iso_errstr(9); return 9; }
        const uint8_t* blob = d + s->data_off;
        size_t blen = (size_t)s->data_size;
        uint8_t* tmp = NULL;
        if (s->encrypted == 3) {
            if (s->key_idx >= (uint32_t)nkeys || s->iv_idx >= (uint32_t)nkeys) {
                free(o); *errmsg = "section key index out of range"; return 11;
            }
            tmp = (uint8_t*)malloc(blen ? blen : 1);
            if (!tmp) { free(o); *errmsg = "out of memory"; return 6; }
            AesCtx c;
            aes_key_setup(&c, dkeys_store[s->key_idx], 128);
            aes_ctr(&c, dkeys_store[s->iv_idx], blob, blen, tmp);
            blob = tmp;
        }
        if (s->compressed == 2) {
            size_t need = (size_t)p_filesz;
            uint8_t* inf = (uint8_t*)malloc(need ? need : 1);
            if (!inf) { free(tmp); free(o); *errmsg = "out of memory"; return 6; }
            z_stream zs;
            memset(&zs, 0, sizeof zs);
            if (inflateInit(&zs) != Z_OK) { free(tmp); free(inf); free(o); *errmsg = "inflate init failed"; return 16; }
            zs.next_in = (Bytef*)(uintptr_t)blob;
            zs.avail_in = (uInt)blen;
            zs.next_out = inf;
            zs.avail_out = (uInt)need;
            int zrc = inflate(&zs, Z_FINISH);
            size_t got = need - zs.avail_out;
            inflateEnd(&zs);
            free(tmp);
            /* decrypt_self.py: decompress(blob, p_filesz) -- take what
             * inflates (the file may declare more memsz than the stream
             * holds); only corrupt data is an error. */
            if (zrc < 0) {
                free(inf); free(o);
                *errmsg = iso_errstr(16); return 16;
            }
            PUT(p_offset, inf, got);
            free(inf);
        } else {
            PUT(p_offset, blob, blen);
            free(tmp);
        }
    }
    if (shdr_off && e_shnum) {
        if (shdr_off + (uint64_t)e_shnum * 0x40 > dlen) { free(o); *errmsg = iso_errstr(9); return 9; }
        PUT(e_shoff, d + shdr_off, (size_t)e_shnum * 0x40);
    }
#undef PUT
    *out = o; *outlen = out_len;
    return 0;
}

/* The ELF-shape check of decrypt_self.py's check_elf: a wrong key still
 * yields a file, make sure this one looks like code. */
int ia3_check_elf(const uint8_t* elf, size_t n, int prx) {
    if (n < 0x40 || memcmp(elf, "\177ELF", 4) != 0) return 13;
    int e_type = (elf[0x10] << 8) | elf[0x11];
    uint64_t e_entry = be64(elf + 0x18), e_phoff = be64(elf + 0x20);
    int phnum = (elf[0x38] << 8) | elf[0x39];
    if (phnum <= 0 || phnum > 16 || e_phoff + (uint64_t)phnum * 0x38 > n) return 13;
    uint64_t end = 0;
    int loads = 0;
    for (int i = 0; i < phnum; i++) {
        const uint8_t* p = elf + e_phoff + (size_t)i * 0x38;
        if (be32(p) == 1) {
            loads++;
            uint64_t v = be64(p + 24) + be64(p + 32);
            if (v > end) end = v;
        }
    }
    if (!loads) return 13;
    if (prx || e_type == 0xFFA4) return 0;
    for (int i = 0; i < phnum; i++) {
        const uint8_t* p = elf + e_phoff + (size_t)i * 0x38;
        if (be32(p) != 1) continue;
        uint64_t vaddr = be64(p + 16), filesz = be64(p + 32), off = be64(p + 8);
        if (vaddr <= e_entry && e_entry < vaddr + filesz) {
            uint64_t fo = off + (e_entry - vaddr);
            if (fo + 8 > n) return 13;
            /* the OPD entry descriptor: two u32 words (func, toc) */
            uint32_t func = be32(elf + fo), toc = be32(elf + fo + 4);
            if (func > 0 && (uint64_t)func < end && toc > 0 && (uint64_t)toc < end) return 0;
            return 13;
        }
    }
    return 13;
}

/* Find one file of the disc tree by its ISO-relative path ("/" separated;
 * the leading "/" is stripped by the caller). */
static int find_rec(Iso* iso, uint32_t lba, uint32_t size, int depth,
                    const char* target, uint32_t* out_lba, uint32_t* out_size) {
    if (depth > ISO_MAX_DEPTH || size > ISO_MAX_DIR_BYTES) return 5;
    uint8_t* data = (uint8_t*)malloc(size ? size : 1);
    if (!data) return 6;
    if (pread_full(iso->fd, data, size, (uint64_t)lba * SECTOR) != 0) { free(data); return 3; }
    int rc = 0;
    size_t pos = 0;
    const char* slash = strchr(target, '/');
    size_t seg = slash ? (size_t)(slash - target) : strlen(target);
    while (pos < size) {
        uint8_t len = data[pos];
        if (len == 0) { pos = ((pos / SECTOR) + 1) * SECTOR; continue; }
        if (len < 34 || pos + len > size) { rc = 4; break; }
        const uint8_t* rec = data + pos;
        uint8_t name_len = rec[32];
        if (33 + name_len > len) { rc = 4; break; }
        if (name_len == 1 && (rec[33] == 0 || rec[33] == 1)) { pos += len; continue; }
        char name[256];
        size_t n = name_len < sizeof name - 1 ? name_len : sizeof name - 1;
        for (size_t i = 0; i < n; i++) {
            char ch = (char)rec[33 + i];
            if (ch == '/' || ch == '\\') ch = '_';
            name[i] = ch;
        }
        name[n] = 0;
        char* semi = strchr(name, ';');
        if (semi) *semi = 0;
        uint32_t e_lba = rd32le(rec + 2);
        uint32_t e_size = rd32le(rec + 10);
        int is_dir = (rec[25] & 0x02) != 0;
        if (strlen(name) == seg && strncasecmp(name, target, seg) == 0) {
            if (!slash) {
                if (is_dir) { rc = 2; break; }
                *out_lba = e_lba; *out_size = e_size;
                free(data);
                return 0;
            }
            if (is_dir) {
                rc = find_rec(iso, e_lba, e_size, depth + 1, slash + 1, out_lba, out_size);
                free(data);
                return rc;
            }
            rc = 2;
            break;
        }
        pos += len;
    }
    free(data);
    return rc ? rc : 2;   /* not found */
}

/* Decrypt one extent of the ISO (fd) into an ELF file: the device path of
 * self-decrypt. keys_path is the scetool-format file the launcher writes. */
static int ia3_self_decrypt_extent(int fd, uint32_t lba, uint32_t size, int prx,
                                   const char* keys_path, const char* out_path) {
    uint8_t* d = (uint8_t*)malloc(size ? size : 1);
    if (!d) return 6;
    if (pread_full(fd, d, size, (uint64_t)lba * SECTOR) != 0) { free(d); return 3; }
    FILE* kf = fopen(keys_path, "rb");
    if (!kf) { free(d); return 15; }
    fseek(kf, 0, SEEK_END);
    long kn = ftell(kf);
    fseek(kf, 0, SEEK_SET);
    char* kt = (char*)malloc((size_t)kn + 1);
    if (!kt || fread(kt, 1, (size_t)kn, kf) != (size_t)kn) { fclose(kf); free(kt); free(d); return 15; }
    fclose(kf);
    kt[kn] = 0;
    int rc = 0;
    if (size >= 4 && memcmp(d, "\177ELF", 4) == 0) rc = 14;
    else {
        uint8_t* o = NULL; size_t olen = 0; const char* err = NULL;
        rc = ia3_self_decrypt_buffer(d, size, kt, &o, &olen, &err, NULL, 0);
        if (rc == 0) {
            int bad = ia3_check_elf(o, olen, prx);
            if (bad) rc = bad;
        }
        if (rc == 0) {
            char part[2048];
            snprintf(part, sizeof part, "%s.tmp", out_path);
            FILE* f = fopen(part, "wb");
            if (!f || fwrite(o, 1, olen, f) != olen) { if (f) fclose(f); unlink(part); rc = 6; }
            else {
                fclose(f);
                if (rename(part, out_path) != 0) { unlink(part); rc = 6; }
            }
        }
        free(o);
    }
    free(d); free(kt);
    return rc;
}

/* ------------------------------------------------------------------ */
/* JNI (Android) -- the launcher's Installer class calls these.         */
/* ------------------------------------------------------------------ */

#ifdef __ANDROID__
extern "C" JNIEXPORT jlong JNICALL
Java_kz_inurasi_iceage3_Installer_isoOpen(JNIEnv*, jclass, jint fd) {
    Iso* iso = (Iso*)malloc(sizeof(Iso));
    if (!iso) return 0;
    int rc = iso_open(iso, fd);
    if (rc) iso->phase = -rc;
    return (jlong)(uintptr_t)iso;
}

extern "C" JNIEXPORT void JNICALL
Java_kz_inurasi_iceage3_Installer_isoClose(JNIEnv*, jclass, jlong h) {
    free((void*)(uintptr_t)h);
}

extern "C" JNIEXPORT jint JNICALL
Java_kz_inurasi_iceage3_Installer_isoPhase(JNIEnv*, jclass, jlong h) {
    return h ? ((Iso*)(uintptr_t)h)->phase : 0;
}

extern "C" JNIEXPORT jintArray JNICALL
Java_kz_inurasi_iceage3_Installer_isoProgress(JNIEnv* env, jclass, jlong h) {
    jint r[4] = {0, 0, 0, 0};
    if (h) {
        Iso* iso = (Iso*)(uintptr_t)h;
        r[0] = (jint)iso->files_done; r[1] = (jint)iso->files_total;
        r[2] = (jint)(iso->bytes_done >> 20); r[3] = (jint)(iso->bytes_total >> 20);
    }
    jintArray a = env->NewIntArray(4);
    env->SetIntArrayRegion(a, 0, 4, r);
    return a;
}

/* Blocking: extract the whole disc tree into dest (files/game). */
extern "C" JNIEXPORT jint JNICALL
Java_kz_inurasi_iceage3_Installer_isoExtract(JNIEnv* env, jclass, jlong h,
                                             jstring destPath, jboolean movies) {
    if (!h) return 6;
    Iso* iso = (Iso*)(uintptr_t)h;
    const char* dest = env->GetStringUTFChars(destPath, NULL);
    if (!dest) return 6;
    int rc = iso_extract(iso, dest, movies ? 1 : 0);
    env->ReleaseStringUTFChars(destPath, dest);
    return (jint)rc;
}

/* Blocking: find PS3_GAME/USRDIR/EBOOT.BIN in the ISO, decrypt, write. */
extern "C" JNIEXPORT jint JNICALL
Java_kz_inurasi_iceage3_Installer_selfDecrypt(JNIEnv* env, jclass, jlong h,
                                              jstring inIsoPath, jstring outElfPath,
                                              jstring keysPath) {
    if (!h) return 6;
    Iso* iso = (Iso*)(uintptr_t)h;
    const char* in = env->GetStringUTFChars(inIsoPath, NULL);
    const char* outp = env->GetStringUTFChars(outElfPath, NULL);
    const char* keys = env->GetStringUTFChars(keysPath, NULL);
    int rc = 6;
    if (in && outp && keys) {
        const char* rel = in;
        while (*rel == '/') rel++;
        uint32_t lba = 0, size = 0;
        rc = find_rec(iso, iso->root_lba, iso->root_size, 0, rel, &lba, &size);
        if (rc == 0) {
            size_t rl = strlen(rel);
            int prx = rl > 5 && (strcasecmp(rel + rl - 5, ".sprx") == 0 ||
                                 strcasecmp(rel + rl - 4, ".prx") == 0);
            rc = ia3_self_decrypt_extent(iso->fd, lba, size, prx, keys, outp);
        }
    }
    if (in) env->ReleaseStringUTFChars(inIsoPath, in);
    if (outp) env->ReleaseStringUTFChars(outElfPath, outp);
    if (keys) env->ReleaseStringUTFChars(keysPath, keys);
    return (jint)rc;
}

/* Contrast (kz.inurasi.contrast): the D8 step -- decrypt the installed
 * game/PS3_GAME/USRDIR/EBOOT.BIN (an NPDRM SELF) into EBOOT.elf with the
 * owner's own .rap (decision D17: the licence file of the owner, nothing
 * else). keysText: the scetool-format public key constants; rap: exactly
 * 16 bytes or null. Returns 0, the ia3_self_decrypt_buffer code, or 13
 * (the decrypted ELF does not look right -- wrong licence/password). */
extern "C" JNIEXPORT jint JNICALL
Java_kz_inurasi_contrast_PkgInstaller_decryptSelfFile(JNIEnv* env, jclass,
    jstring inPath, jstring outPath, jstring keysText, jbyteArray rap) {
    if (!inPath || !outPath || !keysText) return 6;
    const char* in = env->GetStringUTFChars(inPath, NULL);
    const char* outp = env->GetStringUTFChars(outPath, NULL);
    const char* kt = env->GetStringUTFChars(keysText, NULL);
    uint8_t rapb[16];
    size_t rap_len = 0;
    if (rap && env->GetArrayLength(rap) == 16) {
        env->GetByteArrayRegion(rap, 0, 16, (jbyte*)rapb);
        rap_len = 16;
    }
    int rc = 6;
    if (in && outp && kt) {
        FILE* fi = fopen(in, "rb");
        if (!fi) {
            rc = 9;
        } else {
            uint8_t* d = NULL;
            size_t dlen = 0, cap = 0;
            for (;;) {
                if (dlen + (1u << 20) > cap) {
                    cap = cap ? cap * 2 : (1u << 20);
                    uint8_t* q = (uint8_t*)realloc(d, cap);
                    if (!q) { free(d); fclose(fi); d = NULL; break; }
                    d = q;
                }
                size_t got = fread(d + dlen, 1, cap - dlen, fi);
                dlen += got;
                if (got == 0) break;
            }
            fclose(fi);
            if (d) {
                uint8_t* o = NULL;
                size_t olen = 0;
                const char* err = NULL;
                rc = ia3_self_decrypt_buffer(d, dlen, kt, &o, &olen, &err,
                                             rap_len ? rapb : NULL, rap_len);
                if (rc == 0) {
                    rc = ia3_check_elf(o, olen, 0);
                    if (rc == 0) {
                        char tmp[4096];
                        snprintf(tmp, sizeof tmp, "%s.tmp", outp);
                        FILE* fo = fopen(tmp, "wb");
                        if (!fo || fwrite(o, 1, olen, fo) != olen) {
                            rc = 6;
                            if (fo) { fclose(fo); unlink(tmp); }
                        } else {
                            fclose(fo);
                            if (rename(tmp, outp) != 0) { unlink(tmp); rc = 6; }
                        }
                    }
                }
                free(o);
                free(d);
            }
        }
    }
    if (in) env->ReleaseStringUTFChars(inPath, in);
    if (outp) env->ReleaseStringUTFChars(outPath, outp);
    if (kt) env->ReleaseStringUTFChars(keysText, kt);
    return (jint)rc;
}

/* Contrast (D21): derive the RIF key of the owner's own .rap (rap_to_rif,
 * the public RPCS3 conversion) and write it as 16 raw bytes -- the runtime's
 * EDAT layer takes it from $PS3_RIF_KEY (libmain reads <files>/exdata) to
 * decrypt the game's license-type-2 EDATs. Returns 0 or an ia3 code. */
extern "C" JNIEXPORT jint JNICALL
Java_kz_inurasi_contrast_PkgInstaller_writeRifkeyFile(JNIEnv* env, jclass,
    jstring keysText, jbyteArray rap, jstring outPath) {
    if (!keysText || !outPath) return 6;
    const char* kt = env->GetStringUTFChars(keysText, NULL);
    const char* outp = env->GetStringUTFChars(outPath, NULL);
    int rc = 6;
    if (kt && outp && rap && env->GetArrayLength(rap) == 16) {
        uint8_t rapb[16], rif[16];
        env->GetByteArrayRegion(rap, 0, 16, (jbyte*)rapb);
        KeyFile kf;
        keyfile_parse(&kf, kt);
        const NamedKey* rk = keyfile_named(&kf, "rap_key");
        if (!rk || rk->len != 16) {
            rc = 17;
        } else {
            rap_to_rif(rapb, rk->val, rif);
            FILE* f = fopen(outp, "wb");
            if (!f || fwrite(rif, 1, 16, f) != 16) {
                rc = 6;
                if (f) { fclose(f); unlink(outp); }
            } else {
                fclose(f);
                chmod(outp, 0600);
                rc = 0;
            }
        }
    }
    if (kt) env->ReleaseStringUTFChars(keysText, kt);
    if (outp) env->ReleaseStringUTFChars(outPath, outp);
    return (jint)rc;
}
#endif /* __ANDROID__ */


/* ------------------------------------------------------------------ */
/* Host/CI CLI + selftests                                              */
/* ------------------------------------------------------------------ */

#ifdef IA3_INSTALL_TOOL

static void put_be(uint8_t* p, uint64_t v, int n) {
    for (int i = n - 1; i >= 0; i--) { p[i] = (uint8_t)v; v >>= 8; }
}
static uint32_t s_rnd_state = 1;
static uint8_t rnd8(void) {   /* deterministic xorshift, like rnd(1) */
    s_rnd_state ^= s_rnd_state << 13;
    s_rnd_state ^= s_rnd_state >> 17;
    s_rnd_state ^= s_rnd_state << 5;
    return (uint8_t)(s_rnd_state & 0xff);
}

/* Build the tiny ELF of decrypt_self.py's selftest_elf() and its expected
 * decrypted bytes; then encrypt it into a synthetic SELF the way a signer
 * would (_fake_self): AES-256-CBC metadata info, AES-128-CTR header and
 * segments, first segment zlib-compressed. */
static int build_fake_self(uint8_t** self_out, size_t* self_len,
                           uint8_t** want_out, size_t* want_len,
                           char* keytext, size_t keytext_cap) {
    size_t code_len = 8 + 2048, data_len = 19 * 300;
    size_t shoff = 0x200 + code_len + data_len;
    size_t elf_len = shoff + 0x40;
    uint8_t* eh = (uint8_t*)calloc(1, 0x40);
    uint8_t* ph = (uint8_t*)calloc(1, 2 * 0x38);
    uint8_t* code = (uint8_t*)calloc(1, code_len);
    uint8_t* data = (uint8_t*)calloc(1, data_len);
    uint8_t* sh = (uint8_t*)calloc(1, 0x40);
    code[1] = 0x01; code[2] = 0x02; code[3] = 0x08;   /* >II(0x10208, 0x18000) */
    code[5] = 0x01; code[6] = 0x80;
    for (size_t i = 8; i < code_len; i++) code[i] = (uint8_t)((i - 8) & 0xff);
    strcpy((char*)data, "inFAMOUS-2-selftest");
    for (size_t i = strlen((char*)data); i < data_len; i++) data[i] = (uint8_t)('A' + (i % 23));
    memcpy(eh, "\177ELF\002\002\001\066", 8);
    put_be(eh + 16, 2, 2);          /* e_type EXEC */
    put_be(eh + 18, 0x15, 2);       /* e_machine PPC64 */
    put_be(eh + 20, 1, 4);          /* e_version */
    put_be(eh + 24, 0x10000, 8);    /* e_entry = start of segment 0: an OPD */
    put_be(eh + 32, 0x40, 8);       /* e_phoff */
    put_be(eh + 40, shoff, 8);      /* e_shoff */
    put_be(eh + 52, 0x40, 2);
    put_be(eh + 54, 0x38, 2);
    put_be(eh + 56, 2, 2);          /* e_phnum */
    put_be(eh + 58, 0x40, 2);
    put_be(eh + 60, 1, 2);          /* e_shnum */
    put_be(ph + 0, 1, 4); put_be(ph + 4, 5, 4);
    put_be(ph + 8, 0x200, 8); put_be(ph + 16, 0x10000, 8); put_be(ph + 24, 0x10000, 8);
    put_be(ph + 32, code_len, 8); put_be(ph + 40, code_len, 8); put_be(ph + 48, 0x10000, 8);
    put_be(ph + 0x38 + 0, 1, 4); put_be(ph + 0x38 + 4, 6, 4);
    put_be(ph + 0x38 + 8, 0x200 + code_len, 8);
    put_be(ph + 0x38 + 16, 0x20000, 8);
    put_be(ph + 0x38 + 24, 0x20000, 8);
    put_be(ph + 0x38 + 32, data_len, 8);
    put_be(ph + 0x38 + 40, data_len + 0x100, 8);
    put_be(ph + 0x38 + 48, 0x10000, 8);
    put_be(sh + 0, 1, 4);           /* PROGBITS */
    put_be(sh + 16, 0x10000, 8);
    put_be(sh + 24, 0x200, 8);
    put_be(sh + 32, code_len, 8);

    uint8_t erk[32], riv[16];
    for (int i = 0; i < 32; i++) erk[i] = (uint8_t)i;
    for (int i = 0; i < 16; i++) riv[i] = (uint8_t)(16 + i);
    char erk_hex[65], riv_hex[33];
    for (int i = 0; i < 32; i++) sprintf(erk_hex + 2*i, "%02X", erk[i]);
    for (int i = 0; i < 16; i++) sprintf(riv_hex + 2*i, "%02X", riv[i]);
    snprintf(keytext, keytext_cap,
             "[appldr]\ntype=SELF\nrevision=001C\nself_type=APP\nerk=%s\nriv=%s\n",
             erk_hex, riv_hex);

    s_rnd_state = 1;
    uint8_t mkey[16], miv[16];
    for (int i = 0; i < 16; i++) { mkey[i] = rnd8(); miv[i] = rnd8(); }
    uLongf clen = compressBound((uLong)code_len);
    uint8_t* ccode = (uint8_t*)malloc(clen);
    compress2(ccode, &clen, code, (uLong)code_len, 9);
    size_t seg0_len = (size_t)clen, seg1_len = data_len;
    uint8_t dk[4][16];
    for (int i = 0; i < 4; i++) for (int j = 0; j < 16; j++) dk[i][j] = rnd8();

    size_t app_off = 0x70, elf_off = 0x90, phdr_off = elf_off + 0x40;
    size_t shdr_off = phdr_off + 2 * 0x38;
    size_t ctrl_off = shdr_off + 0x40;
    size_t meta_off = ctrl_off;                       /* ctrl empty */
    size_t hdr_len = meta_off + 0x40 + 0x20 + 2 * 0x30 + 4 * 0x10;
    size_t pos = hdr_len;
    uint8_t sec0[0x30], sec1[0x30];
    memset(sec0, 0, 0x30); memset(sec1, 0, 0x30);
    put_be(sec0 + 0, pos, 8); put_be(sec0 + 8, seg0_len, 8);
    put_be(sec0 + 16, 2, 4); put_be(sec0 + 20, 0, 4);
    put_be(sec0 + 32, 3, 4); put_be(sec0 + 36, 0, 4); put_be(sec0 + 40, 1, 4);
    put_be(sec0 + 44, 2, 4);                          /* compressed */
    pos += seg0_len;
    put_be(sec1 + 0, pos, 8); put_be(sec1 + 8, seg1_len, 8);
    put_be(sec1 + 16, 2, 4); put_be(sec1 + 20, 1, 4);
    put_be(sec1 + 32, 3, 4); put_be(sec1 + 36, 2, 4); put_be(sec1 + 40, 3, 4);
    put_be(sec1 + 44, 1, 4);

    size_t mhdr_len = 0x20 + 2 * 0x30 + 4 * 0x10;
    uint8_t* m = (uint8_t*)calloc(1, mhdr_len);
    put_be(m + 12, 2, 4); put_be(m + 16, 4, 4);
    memcpy(m + 0x20, sec0, 0x30);
    memcpy(m + 0x20 + 0x30, sec1, 0x30);
    memcpy(m + 0x20 + 2 * 0x30, dk, 4 * 0x10);
    uint8_t* mh = (uint8_t*)malloc(mhdr_len);
    AesCtx c;
    aes_key_setup(&c, mkey, 128);
    aes_ctr(&c, miv, m, mhdr_len, mh);
    uint8_t info[64];
    memcpy(info, mkey, 16); memset(info + 16, 0, 16);
    memcpy(info + 32, miv, 16); memset(info + 48, 0, 16);
    uint8_t enc_info[64];
    aes_key_setup(&c, erk, 256);
    aes_cbc(&c, riv, info, 64, enc_info, 0);

    uint8_t* eseg0 = (uint8_t*)malloc(seg0_len);
    uint8_t* eseg1 = (uint8_t*)malloc(seg1_len);
    aes_key_setup(&c, dk[0], 128);
    aes_ctr(&c, dk[1], ccode, seg0_len, eseg0);
    aes_key_setup(&c, dk[2], 128);
    aes_ctr(&c, dk[3], data, seg1_len, eseg1);

    size_t self_len_ = hdr_len + seg0_len + seg1_len;
    uint8_t* blob = (uint8_t*)calloc(1, self_len_);
    memcpy(blob, "SCE\0", 4);
    put_be(blob + 4, 2, 4);
    put_be(blob + 8, 0x1C, 2);
    put_be(blob + 10, 1, 2);
    put_be(blob + 12, (uint32_t)(meta_off - 0x20), 4);
    put_be(blob + 16, hdr_len, 8);
    uint8_t* ext = blob + 0x20;
    put_be(ext + 0, 3, 8);
    put_be(ext + 8, app_off, 8); put_be(ext + 16, elf_off, 8);
    put_be(ext + 24, phdr_off, 8); put_be(ext + 32, shdr_off, 8);
    put_be(ext + 48, 0, 8); put_be(ext + 56, ctrl_off, 8); put_be(ext + 64, 0, 8);
    uint8_t* app = blob + app_off;
    put_be(app + 0, 0x1010000001000003ULL, 8);
    put_be(app + 8, 0x01000002, 4);         /* vendor_id */
    put_be(app + 12, 4, 4);                 /* program type APP */
    put_be(app + 16, 0x0001000000000000ULL, 8);
    memcpy(blob + elf_off, eh, 0x40);
    memcpy(blob + phdr_off, ph, 2 * 0x38);
    memcpy(blob + shdr_off, sh, 0x40);
    memcpy(blob + meta_off, enc_info, 64);
    memcpy(blob + meta_off + 64, mh, mhdr_len);
    memcpy(blob + hdr_len, eseg0, seg0_len);
    memcpy(blob + hdr_len + seg0_len, eseg1, seg1_len);

    uint8_t* want = (uint8_t*)calloc(1, elf_len);
    memcpy(want, eh, 0x40);
    memcpy(want + 0x40, ph, 2 * 0x38);
    memcpy(want + 0x200, code, code_len);
    memcpy(want + 0x200 + code_len, data, data_len);
    memcpy(want + shoff, sh, 0x40);

    free(eh); free(ph); free(code); free(data); free(sh); free(ccode);
    free(m); free(mh); free(eseg0); free(eseg1);
    *self_out = blob; *self_len = self_len_;
    *want_out = want; *want_len = elf_len;
    return 0;
}

static uint8_t* read_all(const char* path, size_t* len) {
    FILE* f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t* buf = (uint8_t*)malloc(n ? (size_t)n : 1);
    if (!buf) { fclose(f); return NULL; }
    if (fread(buf, 1, (size_t)n, f) != (size_t)n) { fclose(f); free(buf); return NULL; }
    fclose(f);
    *len = (size_t)n;
    return buf;
}
static char* read_text(const char* path) {
    size_t n;
    uint8_t* b = read_all(path, &n);
    if (!b) return NULL;
    char* s = (char*)realloc(b, n + 1);
    s[n] = 0;
    return s;
}

static int selftest(void) {
    int fail = 0;
    AesCtx c;
    uint8_t key128[16] = {0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15};
    uint8_t pt[16] = {0x00,0x11,0x22,0x33,0x44,0x55,0x66,0x77,0x88,0x99,0xaa,0xbb,0xcc,0xdd,0xee,0xff};
    uint8_t ct[16], rt[16];
    aes_key_setup(&c, key128, 128);
    aes_encrypt_block(&c, pt, ct);
    const uint8_t want128[16] = {0x69,0xc4,0xe0,0xd8,0x6a,0x7b,0x04,0x30,0xd8,0xcd,0xb7,0x80,0x70,0xb4,0xc5,0x5a};
    if (memcmp(ct, want128, 16) != 0) { printf("FAIL: AES-128 ECB vector\n"); fail = 1; }
    aes_decrypt_block(&c, ct, rt);
    if (memcmp(rt, pt, 16) != 0) { printf("FAIL: AES-128 ECB round trip\n"); fail = 1; }
    uint8_t key256[32];
    {
        for (int i = 0; i < 32; i++) key256[i] = (uint8_t)i;
    }
    aes_key_setup(&c, key256, 256);
    aes_encrypt_block(&c, pt, ct);
    const uint8_t want256[16] = {0x8e,0xa2,0xb7,0xca,0x51,0x67,0x45,0xbf,0xea,0xfc,0x49,0x90,0x4b,0x49,0x60,0x89};
    if (memcmp(ct, want256, 16) != 0) { printf("FAIL: AES-256 ECB vector\n"); fail = 1; }
    aes_decrypt_block(&c, ct, rt);
    if (memcmp(rt, pt, 16) != 0) { printf("FAIL: AES-256 ECB round trip\n"); fail = 1; }
    {   /* rap_to_rif against rap2rifkey.py vectors (synthetic rap_key, not
         * the real RAP_KEY): rap / key / rif */
        static const uint8_t vecs[3][3][16] = {
            {{0x00,0x11,0x22,0x33,0x44,0x55,0x66,0x77,0x88,0x99,0xAA,0xBB,0xCC,0xDD,0xEE,0xFF},
             {0x00,0x01,0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0A,0x0B,0x0C,0x0D,0x0E,0x0F},
             {0x42,0x06,0x7C,0x36,0xD9,0x8D,0x24,0xA6,0x5A,0xB6,0xBD,0x9B,0xA4,0x6E,0xE0,0xC5}},
            {{0xFF,0xEE,0xDD,0xCC,0xBB,0xAA,0x99,0x88,0x77,0x66,0x55,0x44,0x33,0x22,0x11,0x00},
             {0x00,0x01,0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0A,0x0B,0x0C,0x0D,0x0E,0x0F},
             {0xDE,0x35,0x73,0x0E,0x3F,0xB3,0x4F,0xD2,0xEC,0x41,0x3E,0xF8,0x63,0x2C,0x4B,0x3D}},
            {{0x01,0x23,0x45,0x67,0x89,0xAB,0xCD,0xEF,0x01,0x23,0x45,0x67,0x89,0xAB,0xCD,0xEF},
             {0x00,0x01,0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0A,0x0B,0x0C,0x0D,0x0E,0x0F},
             {0xA4,0xFE,0xCE,0x8D,0xB4,0x50,0x99,0x11,0xC2,0xB6,0x29,0xFE,0x6B,0x7A,0xE8,0x3F}},
        };
        for (int v = 0; v < 3; v++) {
            uint8_t got[16];
            rap_to_rif(vecs[v][0], vecs[v][1], got);
            if (memcmp(got, vecs[v][2], 16) != 0) {
                printf("FAIL: rap_to_rif vector %d\n", v);
                fail = 1;
            }
        }
    }
    {
        /* NIST SP800-38A F.5.1 CTR-AES128.Encrypt, blocks 1-2 */
        uint8_t key[16] = {0x2b,0x7e,0x15,0x16,0x28,0xae,0xd2,0xa6,0xab,0xf7,0x15,0x88,0x09,0xcf,0x4f,0x3c};
        uint8_t iv[16] = {0xf0,0xf1,0xf2,0xf3,0xf4,0xf5,0xf6,0xf7,0xf8,0xf9,0xfa,0xfb,0xfc,0xfd,0xfe,0xff};
        uint8_t p2[32] = {0x6b,0xc1,0xbe,0xe2,0x2e,0x40,0x9f,0x96,0xe5,0x9d,0x81,0x57,0x8b,0x37,0x43,0xaf,
                          0xae,0x2d,0x8a,0x57,0x1e,0x03,0xac,0x9c,0x9e,0xb7,0x6f,0xac,0x45,0xaf,0x8e,0x51};
        uint8_t c2[32], r2[32];
        aes_key_setup(&c, key, 128);
        aes_ctr(&c, iv, p2, 32, c2);
        const uint8_t want[32] = {0x87,0x4d,0x61,0x91,0xb6,0x20,0xe3,0x26,0x17,0x4f,0x97,0x22,0x61,0xa9,0xe2,0x4b,
                                  0x98,0x06,0xf6,0x6b,0x79,0x70,0xfd,0xff,0x86,0x17,0x18,0x7b,0xb9,0xff,0xfd,0xff};
        if (memcmp(c2, want, 32) != 0) { printf("FAIL: CTR-AES128 vector\n"); fail = 1; }
        uint8_t iv2[16];
        memcpy(iv2, iv, 16);
        aes_ctr(&c, iv2, c2, 32, r2);
        if (memcmp(r2, p2, 32) != 0) { printf("FAIL: CTR round trip\n"); fail = 1; }
    }
    {
        uint8_t key[32], iv[16] = {0}, p3[80], c3[80], r3[80];
        for (int i = 0; i < 32; i++) key[i] = (uint8_t)(0x40 + i);
        for (int i = 0; i < 80; i++) p3[i] = (uint8_t)i;
        aes_key_setup(&c, key, 256);
        aes_cbc(&c, iv, p3, 80, c3, 0);
        aes_cbc(&c, iv, c3, 80, r3, 1);
        if (memcmp(r3, p3, 80) != 0) { printf("FAIL: CBC round trip\n"); fail = 1; }
    }
    {
        uint8_t* blob = NULL; size_t blob_len = 0, want_len = 0;
        uint8_t* want = NULL;
        char keytext[512];
        build_fake_self(&blob, &blob_len, &want, &want_len, keytext, sizeof keytext);
        uint8_t* got = NULL; size_t got_len = 0; const char* err = NULL;
        int rc = ia3_self_decrypt_buffer(blob, blob_len, keytext, &got, &got_len, &err, NULL, 0);
        if (rc != 0) { printf("FAIL: synthetic SELF decrypt: %s (rc=%d)\n", err, rc); fail = 1; }
        else if (got_len != want_len || memcmp(got, want, want_len) != 0) {
            printf("FAIL: synthetic SELF round trip differs (got %zu, want %zu)\n", got_len, want_len);
            fail = 1;
        } else if (ia3_check_elf(got, got_len, 0) != 0) {
            printf("FAIL: check_elf refused the round-trip ELF\n"); fail = 1;
        }
        free(blob); free(want); free(got);
    }
    printf(fail ? "selftest FAILED\n" : "selftest ok\n");
    return fail;
}

/* Synthetic ISO: build a valid image (PVD, three directory extents, file
 * extents), extract it with the same code the device uses, compare the
 * bytes, and decrypt the embedded synthetic SELF from the extracted copy. */
static void put_le(uint8_t* p, uint32_t v) {
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}
static void add_dir_record(uint8_t* dir, size_t* pos, uint32_t lba, uint32_t size,
                           const char* name, int is_dir) {
    uint8_t* r = dir + *pos;
    size_t nl = strlen(name);
    if (nl == 0) nl = 1;                 /* "." is a single 0x00 byte, ".." 0x01 */
    size_t rl = 33 + nl + ((nl & 1) ? 0 : 1);
    r[0] = (uint8_t)rl;
    put_le(r + 2, lba);                  /* ISO9660 fields are little-endian */
    put_le(r + 10, size);
    r[25] = (uint8_t)(is_dir ? 0x02 : 0x00);
    r[32] = (uint8_t)nl;
    if (nl == 1) r[33] = name[0];
    else memcpy(r + 33, name, nl);
    *pos += rl;
}

static int iso_selftest(void) {
    int fail = 0;
    const char* path = "/tmp/ia3-iso-selftest.iso";
    /* content */
    uint8_t* self = NULL, *want = NULL;
    size_t self_len = 0, want_len = 0;
    char keytext[512];
    build_fake_self(&self, &self_len, &want, &want_len, keytext, sizeof keytext);
    size_t data_bin_len = 5000;
    uint8_t* data_bin = (uint8_t*)malloc(data_bin_len);
    for (size_t i = 0; i < data_bin_len; i++) data_bin[i] = (uint8_t)(i * 7 + 3);
    size_t icon_len = 700;
    uint8_t* iconb = (uint8_t*)malloc(icon_len);
    for (size_t i = 0; i < icon_len; i++) iconb[i] = (uint8_t)(0x40 + (i % 50));

    /* layout (LBAs): EBOOT.BIN 6643 B -> sectors 40..43; DATA.BIN 5000 B ->
     * sectors 45..47; ICON0 700 B -> sector 49; INTRO.SFD 3000 B -> 51..52 */
    uint32_t lba_eboot = 40, lba_data = 45, lba_icon = 49, lba_movie = 54;
    uint32_t lba_usrdir = 56, lba_movies = 58, lba_ps3game = 60, lba_root = 62;
    uint32_t total = lba_root + 2;

    uint8_t* img = (uint8_t*)calloc(1, (size_t)total * SECTOR);
    uint8_t* pvd = img + 16 * SECTOR;
    pvd[0] = 1; memcpy(pvd + 1, "CD001", 5); pvd[6] = 1;
    put_be(pvd + 80, total, 4); memcpy(pvd + 84, pvd + 80, 4);
    /* root record at 156: extent 34 bytes with LBA/size of the root dir */
    uint8_t* rr = pvd + 156;
    rr[0] = 34;
    put_le(rr + 2, lba_root);
    put_le(rr + 10, 2 * SECTOR);
    rr[25] = 0x02;

    memcpy(img + (size_t)lba_eboot * SECTOR, self, self_len);
    memcpy(img + (size_t)lba_data * SECTOR, data_bin, data_bin_len);
    memcpy(img + (size_t)lba_icon * SECTOR, iconb, icon_len);
    memcpy(img + (size_t)lba_movie * SECTOR, "MOVIEBYTES", 10);

    size_t up = 0;
    add_dir_record(img + (size_t)lba_usrdir * SECTOR, &up, lba_usrdir, 1 * SECTOR, "\0", 1);
    add_dir_record(img + (size_t)lba_usrdir * SECTOR, &up, lba_usrdir, 1 * SECTOR, "\1", 1);
    add_dir_record(img + (size_t)lba_usrdir * SECTOR, &up, lba_eboot, (uint32_t)self_len, "EBOOT.BIN", 0);
    add_dir_record(img + (size_t)lba_usrdir * SECTOR, &up, lba_data, (uint32_t)data_bin_len, "DATA.BIN", 0);
    size_t mp = 0;
    add_dir_record(img + (size_t)lba_movies * SECTOR, &mp, lba_movies, 1 * SECTOR, "\0", 1);
    add_dir_record(img + (size_t)lba_movies * SECTOR, &mp, lba_movies, 1 * SECTOR, "\1", 1);
    add_dir_record(img + (size_t)lba_movies * SECTOR, &mp, lba_movie, 3000, "INTRO.SFD", 0);
    size_t gp = 0;
    add_dir_record(img + (size_t)lba_ps3game * SECTOR, &gp, lba_ps3game, 1 * SECTOR, "\0", 1);
    add_dir_record(img + (size_t)lba_ps3game * SECTOR, &gp, lba_ps3game, 1 * SECTOR, "\1", 1);
    add_dir_record(img + (size_t)lba_ps3game * SECTOR, &gp, lba_usrdir, 1 * SECTOR, "USRDIR", 1);
    add_dir_record(img + (size_t)lba_ps3game * SECTOR, &gp, lba_movies, 1 * SECTOR, "MOVIES", 1);
    add_dir_record(img + (size_t)lba_ps3game * SECTOR, &gp, lba_icon, (uint32_t)icon_len, "ICON0.PNG", 0);
    size_t rp = 0;
    add_dir_record(img + (size_t)lba_root * SECTOR, &rp, lba_root, 2 * SECTOR, "\0", 1);
    add_dir_record(img + (size_t)lba_root * SECTOR, &rp, lba_root, 2 * SECTOR, "\1", 1);
    add_dir_record(img + (size_t)lba_root * SECTOR, &rp, lba_ps3game, 1 * SECTOR, "PS3_GAME", 1);

    FILE* f = fopen(path, "wb");
    if (!f) { printf("FAIL: cannot write the fixture\n"); return 1; }
    fwrite(img, 1, (size_t)total * SECTOR, f);
    fclose(f);

    system("rm -rf /tmp/ia3-iso-extract && mkdir -p /tmp/ia3-iso-extract/game");
    int fd = open(path, O_RDONLY);
    Iso iso;
    int rc = iso_open(&iso, fd);
    if (rc) { printf("FAIL: iso_open: %s\n", iso_errstr(rc)); return 1; }
    rc = iso_extract(&iso, "/tmp/ia3-iso-extract/game", 0);
    if (rc) { printf("FAIL: iso_extract: %s\n", iso_errstr(rc)); return 1; }
    /* compare the three extracted files byte-for-byte */
    struct { const char* p; const uint8_t* b; size_t n; } want_files[] = {
        { "/tmp/ia3-iso-extract/game/PS3_GAME/USRDIR/EBOOT.BIN", self, self_len },
        { "/tmp/ia3-iso-extract/game/PS3_GAME/USRDIR/DATA.BIN", data_bin, data_bin_len },
        { "/tmp/ia3-iso-extract/game/PS3_GAME/ICON0.PNG", iconb, icon_len },
    };
    for (size_t i = 0; i < 3; i++) {
        size_t n; uint8_t* b = read_all(want_files[i].p, &n);
        if (!b) { printf("FAIL: %s missing\n", want_files[i].p); fail = 1; continue; }
        if (n != want_files[i].n || memcmp(b, want_files[i].b, n) != 0) {
            printf("FAIL: %s bytes differ (%zu vs %zu)\n", want_files[i].p, n, want_files[i].n);
            fail = 1;
        }
        free(b);
    }
    if (access("/tmp/ia3-iso-extract/game/PS3_GAME/MOVIES/INTRO.SFD", F_OK) == 0) {
        printf("FAIL: the movie file must be skipped by default\n"); fail = 1;
    }
    /* chain: decrypt the extracted EBOOT.BIN and compare with the ELF */
    uint8_t* eb = NULL; size_t eb_len = 0;
    eb = read_all("/tmp/ia3-iso-extract/game/PS3_GAME/USRDIR/EBOOT.BIN", &eb_len);
    if (!eb) { printf("FAIL: extracted EBOOT.BIN unreadable\n"); return 1; }
    uint8_t* got = NULL; size_t got_len = 0; const char* err = NULL;
    rc = ia3_self_decrypt_buffer(eb, eb_len, keytext, &got, &got_len, &err, NULL, 0);
    if (rc || got_len != want_len || memcmp(got, want, want_len) != 0) {
        printf("FAIL: extracted-SELF decrypt (%s, rc=%d)\n", err, rc); fail = 1;
    }
    free(eb); free(got);
    /* the device path: find the file inside the ISO and decrypt straight
     * from its extent (no full-file copy) via the key file on disk */
    {
        const char* keys_path = "/tmp/ia3-iso-selftest.keys";
        FILE* kf = fopen(keys_path, "wb");
        if (!kf) { printf("FAIL: cannot write the key file\n"); return 1; }
        fwrite(keytext, 1, strlen(keytext), kf);
        fclose(kf);
        uint32_t lba = 0, fsize = 0;
        rc = find_rec(&iso, iso.root_lba, iso.root_size, 0, "PS3_GAME/USRDIR/EBOOT.BIN", &lba, &fsize);
        if (rc) { printf("FAIL: find_rec: %s\n", iso_errstr(rc)); fail = 1; }
        else {
            rc = ia3_self_decrypt_extent(iso.fd, lba, fsize, 0, keys_path,
                                         "/tmp/ia3-iso-extract/eboot.elf");
            if (rc) { printf("FAIL: extent decrypt: %s\n", iso_errstr(rc)); fail = 1; }
            else {
                size_t n; uint8_t* b = read_all("/tmp/ia3-iso-extract/eboot.elf", &n);
                if (!b || n != want_len || memcmp(b, want, want_len) != 0) {
                    printf("FAIL: extent-decrypted ELF differs (%zu vs %zu)\n", n, want_len);
                    fail = 1;
                }
                free(b);
            }
        }
        unlink(keys_path);
    }
    close(fd);
    free(img); free(self); free(want); free(data_bin); free(iconb);
    printf(fail ? "iso-selftest FAILED\n" : "iso-selftest ok\n");
    return fail;
}

int main(int argc, char** argv) {
    if (argc < 2) {
        fprintf(stderr,
                "usage: ia3tool selftest | iso-selftest | self-decrypt IN -o OUT --keys FILE [--rap FILE] | "
                "iso-extract ISO DEST [--movies]\n");
        return 2;
    }
    if (strcmp(argv[1], "selftest") == 0) return selftest();
    if (strcmp(argv[1], "iso-selftest") == 0) return iso_selftest();
    if (strcmp(argv[1], "self-decrypt") == 0) {
        const char* in = NULL, *out = NULL, *keys = NULL, *rap_path = NULL;
        for (int i = 2; i < argc; i++) {
            if (!strcmp(argv[i], "-o") && i + 1 < argc) out = argv[++i];
            else if (!strcmp(argv[i], "--keys") && i + 1 < argc) keys = argv[++i];
            else if (!strcmp(argv[i], "--rap") && i + 1 < argc) rap_path = argv[++i];
            else if (!in) in = argv[i];
        }
        if (!in || !out || !keys) { fprintf(stderr, "self-decrypt needs IN, -o OUT, --keys FILE\n"); return 2; }
        size_t dlen;
        uint8_t* d = read_all(in, &dlen);
        if (!d) { fprintf(stderr, "error: cannot read %s\n", in); return 1; }
        char* kt = read_text(keys);
        if (!kt) { fprintf(stderr, "error: cannot read the key file %s\n", keys); return 1; }
        size_t rap_len = 0;
        uint8_t* rap = NULL;
        if (rap_path) {
            rap = read_all(rap_path, &rap_len);
            if (!rap || rap_len != 16) { fprintf(stderr, "error: --rap expects a 16-byte .rap file\n"); return 1; }
        }
        if (dlen >= 4 && memcmp(d, "\177ELF", 4) == 0) { fprintf(stderr, "error: already a plain ELF\n"); return 1; }
        uint8_t* o = NULL; size_t olen = 0; const char* err = NULL;
        int rc = ia3_self_decrypt_buffer(d, dlen, kt, &o, &olen, &err, rap, rap_len);
        if (rc) { fprintf(stderr, "error: %s\n", err ? err : iso_errstr(rc)); return 1; }
        int prx = strlen(in) > 5 && (strcasecmp(in + strlen(in) - 5, ".sprx") == 0 ||
                                     strcasecmp(in + strlen(in) - 4, ".prx") == 0);
        if (ia3_check_elf(o, olen, prx) != 0) { fprintf(stderr, "error: the decrypted ELF does not look right\n"); return 1; }
        char tmp[1024];
        snprintf(tmp, sizeof tmp, "%s.tmp", out);
        FILE* fo = fopen(tmp, "wb");
        if (!fo || fwrite(o, 1, olen, fo) != olen) { fprintf(stderr, "error: write failed\n"); return 1; }
        fclose(fo);
        if (rename(tmp, out) != 0) { fprintf(stderr, "error: rename failed\n"); return 1; }
        printf("%s  %zu bytes\n", out, olen);
        return 0;
    }
    if (strcmp(argv[1], "iso-extract") == 0) {
        const char* in = NULL, *dest = NULL;
        int movies = 0;
        for (int i = 2; i < argc; i++) {
            if (!strcmp(argv[i], "--movies")) movies = 1;
            else if (!in) in = argv[i];
            else if (!dest) dest = argv[i];
        }
        if (!in || !dest) { fprintf(stderr, "iso-extract needs ISO and DEST\n"); return 2; }
        int fd = open(in, O_RDONLY);
        if (fd < 0) { fprintf(stderr, "error: cannot open %s\n", in); return 1; }
        Iso iso;
        int rc = iso_open(&iso, fd);
        if (rc) { fprintf(stderr, "error: %s\n", iso_errstr(rc)); return 1; }
        rc = iso_extract(&iso, dest, movies);
        if (rc) { fprintf(stderr, "error: %s\n", iso_errstr(rc)); return 1; }
        printf("extracted %u files, %llu bytes -> %s\n", iso.files_done,
               (unsigned long long)iso.bytes_done, dest);
        close(fd);
        return 0;
    }
    fprintf(stderr, "unknown command: %s\n", argv[1]);
    return 2;
}
#endif /* IA3_INSTALL_TOOL */
