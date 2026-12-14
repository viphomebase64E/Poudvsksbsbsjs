#!/usr/bin/env python3
"""Парный тест NPDRM-дешифровки: ia3tool (C++-порт) против decrypt_self.py.

Собирает синтетический NPDRM SELF (made-up ключи, «личный» .rap из 16 байт,
лицензия 2, сегменты простой + сжатый) через helpers эталонного
decrypt_self.py и сверяет результат ia3tool `self-decrypt --rap` с выводом
decrypt_self.py `--rap` и с ожидаемым ELF — байт-в-байт. Неверный .rap
должен быть отклонён (fail-closed), а не дать молча неверный файл.

Настоящих ключей и чужих .rap здесь нет: rap_key — публичная константа
RPCS3, переданная через PS3_RAP_KEY (как в rap2rifkey.py; сверяется по
RAP_KEY_SHA256 эталона); .rap и NP-ключи — синтетические.

Запуск (нужны распакованные MIT-инструменты D8 и собранный ia3tool):

    PS3_RAP_KEY=<hex> python tools/test_self_npdrm.py \
        --ia3tool /path/ia3tool --decrypt-tool /path/decrypt_self.py
"""
import argparse
import hashlib
import os
import subprocess
import sys
import tempfile


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--ia3tool', required=True, help='собранный ia3tool (install_iso.cpp, -DIA3_INSTALL_TOOL)')
    ap.add_argument('--decrypt-tool', required=True, help='путь к decrypt_self.py (эталон)')
    ap.add_argument('--rap-key', default=os.environ.get('PS3_RAP_KEY'),
                    help='RAP_KEY, 32 hex digits (default: $PS3_RAP_KEY)')
    a = ap.parse_args()

    sys.path.insert(0, os.path.dirname(os.path.abspath(a.decrypt_tool)))
    import decrypt_self as D                                   # noqa: E402
    try:
        from rap2rifkey import rap_to_rif, RAP_KEY_SHA256       # noqa: E402
    except ImportError:
        rap_to_rif, RAP_KEY_SHA256 = None, None

    if rap_to_rif is None:
        print('SKIP: rap2rifkey.py не найден рядом с decrypt_self.py')
        return 0
    if not a.rap_key:
        print('SKIP: нет PS3_RAP_KEY (публичная константа; без неё эталон NPDRM не запускается)')
        return 0
    rap_key = bytes.fromhex(a.rap_key.replace('0x', '').replace(',', '').replace(' ', ''))
    if hashlib.sha256(rap_key).hexdigest() != RAP_KEY_SHA256:
        print('FAIL: RAP_KEY не совпал с RAP_KEY_SHA256 эталона')
        return 1

    eh, phdrs, code, data, shdrs, want = D.selftest_elf()
    erk, riv = bytes(range(32)), bytes(range(16, 32))            # synthetic
    klic_key = bytes([0xA5] * 16)                                # synthetic
    rap = bytes(range(0x40, 0x50))                               # synthetic
    klic = rap_to_rif(rap, rap_key)

    blob = D._fake_self(eh, phdrs, [(code, False), (data, True)], shdrs, erk, riv, 0x10, 8,
                        npd=(2, 'UP0001-NPUB31364_00-SYNTHETICTEST'),
                        klic=klic, klic_key=klic_key)
    with tempfile.TemporaryDirectory(prefix='npdrm-pair-') as base:
        self_path = os.path.join(base, 'npdrm.self')
        rap_path = os.path.join(base, 'test.rap')
        bad_path = os.path.join(base, 'bad.rap')
        keys_path = os.path.join(base, 'keys.txt')
        out_py = os.path.join(base, 'out_py.elf')
        out_cc = os.path.join(base, 'out_cc.elf')
        with open(self_path, 'wb') as f:
            f.write(blob)
        with open(rap_path, 'wb') as f:
            f.write(rap)
        with open(bad_path, 'wb') as f:
            f.write(bytes([rap[0] ^ 0xFF]) + rap[1:])
        with open(keys_path, 'w') as f:
            f.write('[npdrm_0010]\ntype=SELF\nrevision=0010\nself_type=NPDRM\n'
                    'erk=%s\nriv=%s\n[NP_klic_key]\nkey=%s\n[rap_key]\nkey=%s\n'
                    % (erk.hex(), riv.hex(), klic_key.hex(), rap_key.hex()))

        r1 = subprocess.run([sys.executable, a.decrypt_tool, self_path, '-o', out_py,
                             '--keys', keys_path, '--rap', rap_path],
                            capture_output=True, text=True)
        if r1.returncode != 0:
            print('FAIL: decrypt_self.py не прошёл:', r1.stderr.strip())
            return 1
        r2 = subprocess.run([a.ia3tool, 'self-decrypt', self_path, '-o', out_cc,
                             '--keys', keys_path, '--rap', rap_path],
                            capture_output=True, text=True)
        if r2.returncode != 0:
            print('FAIL: ia3tool не прошёл:', r2.stderr.strip())
            return 1
        with open(out_py, 'rb') as f:
            got_py = f.read()
        with open(out_cc, 'rb') as f:
            got_cc = f.read()
        if got_py != got_cc:
            print('FAIL: ia3tool и decrypt_self.py дали разные байты')
            return 1
        if got_py != want:
            print('FAIL: расшифрованный ELF не совпал с ожидаемым')
            return 1
        r3 = subprocess.run([a.ia3tool, 'self-decrypt', self_path, '-o', os.path.join(base, 'x.elf'),
                             '--keys', keys_path, '--rap', bad_path],
                            capture_output=True, text=True)
        if r3.returncode == 0:
            print('FAIL: неверный .rap не отклонён')
            return 1

    print('ok: ia3tool == decrypt_self.py == ожидаемый ELF (%d байт); неверный .rap отклонён'
          % len(want))
    return 0


if __name__ == '__main__':
    sys.exit(main())
