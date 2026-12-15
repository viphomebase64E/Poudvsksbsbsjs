/*
 * tools/test_edat_rifkey.c — сквозной тест D21: EDAT лицензии 1/2 (локальная
 * копия владельца) расшифровывается ТОЛЬКО личным RIF-ключом ($PS3_RIF_KEY,
 * 32 hex, или sidecar <file>.rifkey, 16 сырых байт) — ровно как требует слой
 * edat.c рантайма. Неверный ключ обязан отклоняться по block hash (fail-closed,
 * ничего не записывается), отсутствие ключа — отказом с внятной причиной.
 *
 * Всё синтетическое: ключи, content id и содержимое выдуманы; никаких
 * реальных ключей, лицензий и данных игры здесь нет и быть не может.
 *
 * Сборка (нужен исходник edat.c из дерева рантайма):
 *   cc -O1 -I<ps3recomp>/libs/filesystem -o /tmp/edat-rifkey \
 *      tools/test_edat_rifkey.c
 * Запуск:
 *   /tmp/edat-rifkey SCRATCH_DIR
 *
 * Покрытие: два режима раскладки — flags=0 (таблица мета + AES-CMAC) и
 * продовый flags=0x3C/v4 (HMAC-SHA1 0x14, обёрнутый ERK, мета 0x20 перед
 * блоком — как у реального COALESCED_INT.BIN.EDAT из лога устройства).
 */
#include "edat.c"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define BLOCK 0x400u
#define FSIZE 2500u /* 3 блока, последний 452 байта */

static const uint8_t KLIC[16] = { /* синтетический RIF-ключ владельца */
    0x5A, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77,
    0x88, 0x99, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0x01};
static const uint8_t WRONG[16] = { /* другой, столь же выдуманный */
    0xA5, 0x10, 0x20, 0x30, 0x40, 0x50, 0x60, 0x70,
    0x80, 0x90, 0xA0, 0xB0, 0xC0, 0xD0, 0xE0, 0xF0};

static void put32(uint8_t* p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);  p[3] = (uint8_t)v;
}

static void cbc_encrypt(const uint8_t key[16], const uint8_t iv[16],
                        const uint8_t* in, uint8_t* out, size_t len) {
    uint8_t rk[176], x[16];
    aes128_expand(key, rk);
    memcpy(x, iv, 16);
    for (size_t o = 0; o < len; o += 16) {
        for (int i = 0; i < 16; i++) x[i] ^= in[o + i];
        aes128_encrypt_block(rk, x, out + o);
        memcpy(x, out + o, 16);
    }
}

/* Общий заголовок NPD: версия, лицензия 2 (своя копия), флаги, dev_hash =
 * CMAC(klic ^ NP_OMAC_KEY_2) по 0x00..0x5F — как проверяет edat.c. */
static void build_hdr(uint8_t hdr[0x100], uint32_t version, uint32_t flags) {
    memset(hdr, 0, 0x100);
    memcpy(hdr, "NPD\0", 4);
    put32(hdr + 0x04, version);
    put32(hdr + 0x08, 2);   /* license type 2 — личная копия (D17) */
    put32(hdr + 0x0C, 0);
    memcpy(hdr + 0x10, "XX0000-TEST00000_00-SYNTHETICEDAT0001", 36);
    for (int i = 0; i < 16; i++) hdr[0x40 + i] = (uint8_t)(0x30 + i); /* digest */
    for (int i = 0; i < 16; i++) hdr[0x50 + i] = (uint8_t)(0x90 + i);
    uint8_t ck[16];
    for (int i = 0; i < 16; i++) ck[i] = (uint8_t)(KLIC[i] ^ NP_OMAC_KEY_2[i]);
    aes128_cmac(ck, hdr, 0x60, hdr + 0x60);
    put32(hdr + 0x80, flags);
    put32(hdr + 0x84, BLOCK);
    put32(hdr + 0x88, 0);
    put32(hdr + 0x8C, FSIZE);
}

/* flags=0, NPD v3: таблица 0x10-мета (AES-CMAC) при 0x100, данные после неё. */
static int build_simple(const char* path, const uint8_t* plain) {
    const uint32_t nblk = (FSIZE + BLOCK - 1) / BLOCK;
    uint8_t hdr[0x100];
    build_hdr(hdr, 3, 0);
    FILE* f = fopen(path, "wb");
    if (!f) return -1;
    fwrite(hdr, 1, sizeof hdr, f);
    uint8_t rk[176];
    aes128_expand(KLIC, rk);
    static uint8_t enc[3][BLOCK];
    uint8_t meta[3][16];
    for (uint32_t b = 0; b < nblk; b++) {
        uint32_t len = (b == nblk - 1 && FSIZE % BLOCK) ? FSIZE % BLOCK : BLOCK;
        uint32_t padded = (len + 15) & ~15u;
        uint8_t pt[BLOCK] = {0}, bk[16] = {0}, kres[16];
        memcpy(pt, plain + b * BLOCK, len);
        memcpy(bk, hdr + 0x60, 12);
        put32(bk + 12, b);
        aes128_encrypt_block(rk, bk, kres);
        cbc_encrypt(kres, hdr + 0x40, pt, enc[b], padded);
        aes128_cmac(kres, enc[b], padded, meta[b]);
    }
    for (uint32_t b = 0; b < nblk; b++) fwrite(meta[b], 1, 16, f);
    for (uint32_t b = 0; b < nblk; b++) {
        uint32_t len = (b == nblk - 1 && FSIZE % BLOCK) ? FSIZE % BLOCK : BLOCK;
        fwrite(enc[b], 1, (len + 15) & ~15u, f);
    }
    fclose(f);
    return 0;
}

/* flags=0x3C, NPD v4 — режим реального COALESCED_INT.BIN.EDAT: мета 0x20
 * перед каждым блоком (hash = xor половин), HMAC-SHA1 по шифротексту с
 * 0x14-байтовым ключом, ERK блока обёрнут под EDAT_KEY_1. */
static int build_prod(const char* path, const uint8_t* plain) {
    const uint32_t nblk = (FSIZE + BLOCK - 1) / BLOCK;
    uint8_t hdr[0x100];
    build_hdr(hdr, 4, 0x3C);
    FILE* f = fopen(path, "wb");
    if (!f) return -1;
    fwrite(hdr, 1, sizeof hdr, f);
    uint8_t rk[176];
    aes128_expand(KLIC, rk);
    for (uint32_t b = 0; b < nblk; b++) {
        uint32_t len = (b == nblk - 1 && FSIZE % BLOCK) ? FSIZE % BLOCK : BLOCK;
        uint32_t padded = (len + 15) & ~15u;
        uint8_t pt[BLOCK] = {0}, bk[16] = {0}, kres[16], hseed[16];
        memcpy(pt, plain + b * BLOCK, len);
        memcpy(bk, hdr + 0x60, 12);
        put32(bk + 12, b);
        aes128_encrypt_block(rk, bk, kres);
        aes128_encrypt_block(rk, kres, hseed);   /* 0x10: второй проход */
        /* Обёрнутый ERK: edat.c раскрывает его CBC-decrypt под EDAT_KEY_1 —
         * builder повторяет РОВНО это вычисление и шифрует данные тем
         * ckey/hkey, который получит расшифровщик. */
        uint8_t zero[16] = {0}, ckey[16], hkey[20] = {0};
        aes128_cbc_decrypt(EDAT_KEY_1, zero, kres, ckey, 16);
        aes128_cbc_decrypt(EDAT_KEY_1, zero, hseed, hkey, 16);
        uint8_t enc[BLOCK], mac[20], meta[0x20] = {0};
        cbc_encrypt(ckey, hdr + 0x40, pt, enc, padded);
        hmac_sha1(hkey, 20, enc, padded, mac);
        for (int i = 0; i < 16; i++) meta[i] = mac[i]; /* meta ^ 0 == mac */
        fwrite(meta, 1, 0x20, f);
        fwrite(enc, 1, padded, f);
    }
    fclose(f);
    return 0;
}

static int s_failed;
static void check(int ok, const char* what) {
    printf("%s: %s\n", ok ? "ok  " : "FAIL", what);
    if (!ok) s_failed++;
}

static int read_all_eq(const char* path, const uint8_t* want, size_t n) {
    FILE* f = fopen(path, "rb");
    if (!f) return 0;
    static uint8_t got[8192];
    size_t r = fread(got, 1, sizeof got, f);
    fclose(f);
    return r == n && memcmp(got, want, n) == 0;
}

static void hex16(const uint8_t in[16], char out[33]) {
    for (int i = 0; i < 16; i++) sprintf(out + i * 2, "%02x", in[i]);
}

int main(int argc, char** argv) {
    if (argc < 2) { printf("FAIL: нужен SCRATCH_DIR\n"); return 1; }
    if (edat_selftest() != 0) { printf("FAIL: edat_selftest\n"); return 1; }

    char p3[1024], p4[1024], out[1024], side[1100];
    snprintf(p3, sizeof p3, "%s/simple.edat", argv[1]);
    snprintf(p4, sizeof p4, "%s/prod.edat", argv[1]);
    snprintf(out, sizeof out, "%s/out.bin", argv[1]);
    uint8_t plain[FSIZE];
    for (size_t i = 0; i < FSIZE; i++) plain[i] = (uint8_t)(i * 7 + 3);
    if (build_simple(p3, plain) != 0) { printf("FAIL: build_simple\n"); return 1; }
    if (build_prod(p4, plain) != 0) { printf("FAIL: build_prod\n"); return 1; }

    unsetenv("PS3_RIF_KEY");
    unlink(out);
    check(edat_decrypt_file(p3, out) == -6, "нет ключа: flags=0 -> отказ (-6)");
    check(edat_decrypt_file(p4, out) == -6, "нет ключа: flags=0x3C -> отказ (-6)");

    char w[33];
    hex16(WRONG, w);
    setenv("PS3_RIF_KEY", w, 1);
    unlink(out);
    check(edat_decrypt_file(p3, out) == -11, "чужой ключ: flags=0 -> block hash (-11)");
    check(edat_decrypt_file(p4, out) == -11, "чужой ключ: flags=0x3C -> block hash (-11)");
    { FILE* f = fopen(out, "rb"); check(f == NULL, "чужой ключ: выход не оставлен"); if (f) fclose(f); }

    char k[33];
    hex16(KLIC, k);
    setenv("PS3_RIF_KEY", k, 1);
    unlink(out);
    check(edat_decrypt_file(p3, out) == 0, "PS3_RIF_KEY: flags=0 расшифрован");
    check(read_all_eq(out, plain, FSIZE), "PS3_RIF_KEY: flags=0 == исходный текст");
    unlink(out);
    check(edat_decrypt_file(p4, out) == 0, "PS3_RIF_KEY: flags=0x3C расшифрован");
    check(read_all_eq(out, plain, FSIZE), "PS3_RIF_KEY: flags=0x3C == исходный текст");

    unsetenv("PS3_RIF_KEY");
    snprintf(side, sizeof side, "%s.rifkey", p3);
    FILE* sf = fopen(side, "wb");
    if (sf) { fwrite(KLIC, 1, 16, sf); fclose(sf); }
    unlink(out);
    check(edat_decrypt_file(p3, out) == 0, "sidecar .rifkey: расшифрован");
    check(read_all_eq(out, plain, FSIZE), "sidecar .rifkey: == исходный текст");
    unlink(side);

    printf(s_failed ? "EDAT-RIFKEY TEST FAILED (%d)\n" : "edat-rifkey test ok (%d)\n", s_failed);
    return s_failed ? 1 : 0;
}
