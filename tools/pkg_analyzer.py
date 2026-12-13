#!/usr/bin/env python3
"""pkg_analyzer.py — исследование PS3 PKG (Этап 1): Contrast NPUB31364 и другие PSN-титулы.

В отличие от iso_analyzer.py (дисковые ISO Ice Age 3), источник Contrast — PSN
PKG-контейнер, который пользователь выбирает на устройстве через SAF. Инструмент
разбирает контейнер, расшифровывает таблицу файлов и содержимое, сверяет Title ID /
Content ID / размер / MD5 с ожиданиями игры (config/contrast.json) и извлекает
модули для Этапа 2 (PARAM.SFO, EBOOT.BIN, PRX, SPU-кандидаты).

Формат (по публичной документации psdevwiki «PKG» и закреплённому
tools/pkg_extract.py из sp00nznet/ps3recomp @e85647a3 — authority по keystream):
- заголовок 0x80 байт: magic 7F "PKG", revision, тип, item_count, data-область;
- таблица записей (0x20 байт/запись) и имена лежат в data-области ЗАШИФРОВАННЫМИ;
- retail («finalized»): AES-128-CTR с публичной константой контейнера PS3_GPKG_KEY,
  счётчик = big-endian RIV из заголовка + номер 16-байтового блока (keystream
  seekable по блокам — можно читать диапазоны без расшифровки всего файла);
- non-finalized («debug»): SHA-1-keystream из QA-digest заголовка (как RPCS3 PKGLoader);
- PSP/PS1-Classic пакеты (pkg_type=2) в этой версии не поддерживаются — явный отказ.

Юридические границы (D14): инструмент открывает контейнер ФАЙЛА, КОТОРЫЙ
ПРЕДОСТАВИЛ ПОЛЬЗОВАТЕЛЬ. Никаких RAP/RIF, подделки лицензий, обхода активации
или сетевой авторизации здесь нет: PS3_GPKG_KEY — публичная константа формата
контейнера, а не DRM-ключ титула. Расшифровка SELF/NPDRM-исполняемых файлов —
отдельный закреплённый инструмент Этапа 2 (D8), не эта утилита.

Пример:
    python3 tools/pkg_analyzer.py contrast.pkg --expect-config config/contrast.json \\
        --out docs/PKG_ANALYSIS.md --json-out pkg-report.json --extract-dir /tmp/pkg --md5
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

from iso_analyzer import (
    MAX_SFO_BYTES,
    _binary_kind,
    _is_spu_elf,
    _region_from_title_id,
    parse_param_sfo,
    sha256_file,
)

# Публичная константа контейнера retail PS3 PKG (keystream «finalized»).
# Источник: tools/pkg_extract.py закреплённого ps3recomp @e85647a3 (MIT).
PS3_GPKG_KEY = bytes.fromhex("2e7b71d7c9c9a14ea3221f188828b8f8")

CHUNK_SIZE = 4 * 1024 * 1024
MAX_ITEM_COUNT = 65536
MAX_NAME_BYTES = 4096
HEADER_SIZE = 0x80
ENTRY_SIZE = 0x20
TABLE_NAME_WINDOW = 1 << 20  # сколько data-области читать поверх таблицы записей

try:  # быстрый C AES (есть в CI/venv); ниже — чистый-python fallback
    from Crypto.Cipher import AES as _AES

    _HAVE_PYCRYPTO = True
except ImportError:  # pragma: no cover - зависит от окружения
    _AES = None
    _HAVE_PYCRYPTO = False


# --- AES-128 (только encrypt) для keystream; алгоритм — FIPS-197 ---------------

def _init_sbox() -> bytes:
    """Построить S-box вычислением (без транскрипции 256-байтовой таблицы)."""
    p = q = 1
    sbox = [0] * 256
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = (q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) ^
             ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4)))
        sbox[p] = (x ^ 0x63) & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    return bytes(sbox)


_SBOX = _init_sbox()


def _xtime(value: int) -> int:
    return ((value << 1) ^ 0x1B) & 0xFF if value & 0x80 else (value << 1) & 0xFF


def _key_expand(key: bytes) -> list[list[int]]:
    words = [list(key[i * 4:i * 4 + 4]) for i in range(4)]
    rcon = 1
    for i in range(4, 44):
        temp = list(words[i - 1])
        if i % 4 == 0:
            temp = temp[1:] + temp[:1]
            temp = [_SBOX[b] for b in temp]
            temp[0] ^= rcon
            rcon = _xtime(rcon)
        words.append([words[i - 4][j] ^ temp[j] for j in range(4)])
    return words


def aes128_encrypt_block(key: bytes, block: bytes) -> bytes:
    """Один блок AES-128-ECB (encrypt). Только для keystream CTR."""
    if len(block) != 16:
        raise ValueError("AES-блок должен быть 16 байт")
    if _HAVE_PYCRYPTO:
        return _AES.new(key, _AES.MODE_ECB).encrypt(block)
    words = _key_expand(key)
    state = list(block)

    def add_round_key(rnd: int) -> None:
        for col in range(4):
            for row in range(4):
                state[row + 4 * col] ^= words[rnd * 4 + col][row]

    add_round_key(0)
    for rnd in range(1, 11):
        for i in range(16):
            state[i] = _SBOX[state[i]]
        # ShiftRows: строка r сдвигается влево на r
        state[1], state[5], state[9], state[13] = state[5], state[9], state[13], state[1]
        state[2], state[6], state[10], state[14] = state[10], state[14], state[2], state[6]
        state[3], state[7], state[11], state[15] = state[15], state[3], state[7], state[11]
        if rnd < 10:  # MixColumns
            for col in range(4):
                i = 4 * col
                a, b, c, d = state[i:i + 4]
                state[i + 0] = _xtime(a) ^ (_xtime(b) ^ b) ^ c ^ d
                state[i + 1] = a ^ _xtime(b) ^ (_xtime(c) ^ c) ^ d
                state[i + 2] = a ^ b ^ _xtime(c) ^ (_xtime(d) ^ d)
                state[i + 3] = (_xtime(a) ^ a) ^ b ^ c ^ _xtime(d)
        add_round_key(rnd)
    return bytes(state)


def _ecb_encrypt(key: bytes, blocks: bytes) -> bytes:
    if len(blocks) % 16:
        raise ValueError("ECB-вход должен быть кратен 16")
    if _HAVE_PYCRYPTO:
        return _AES.new(key, _AES.MODE_ECB).encrypt(blocks)
    out = bytearray()
    for i in range(0, len(blocks), 16):
        out += aes128_encrypt_block(key, blocks[i:i + 16])
    return bytes(out)


def generate_keystream(kind: str, riv: bytes, qa_digest: bytes,
                       start_block: int, nblocks: int, key: bytes = PS3_GPKG_KEY) -> bytes:
    """Keystream блоков [start_block, start_block+nblocks) — seekable по блокам.

    «finalized»: AES-128-ECB по счётчикам (big-endian RIV + номер блока).
    «debug»: SHA-1 по 0x40-байтовому блоку из QA-digest (как RPCS3 PKGLoader).
    """
    if nblocks <= 0:
        return b""
    if kind == "finalized":
        base = int.from_bytes(riv, "big")
        counters = b"".join(
            ((base + start_block + i) & ((1 << 128) - 1)).to_bytes(16, "big")
            for i in range(nblocks))
        return _ecb_encrypt(key, counters)
    if kind == "debug":
        if len(qa_digest) != 16:
            raise ValueError("QA-digest должен быть 16 байт")
        out = bytearray()
        for i in range(nblocks):
            block = bytearray(0x40)
            block[0x00:0x08] = qa_digest[0:8]
            block[0x08:0x10] = qa_digest[0:8]
            block[0x10:0x18] = qa_digest[8:16]
            block[0x18:0x20] = qa_digest[8:16]
            block[0x38:0x40] = ((start_block + i) & ((1 << 64) - 1)).to_bytes(8, "big")
            out += hashlib.sha1(bytes(block)).digest()[:16]
        return bytes(out)
    raise ValueError(f"неизвестный keystream: {kind!r}")


# --- Контейнер PKG --------------------------------------------------------------

@dataclass
class PkgEntry:
    name: str
    name_offset: int
    name_size: int
    file_offset: int
    file_size: int
    content_type: int
    flags: int

    @property
    def is_file(self) -> bool:
        return self.file_size > 0


def _ensure_dir(path: Path) -> None:
    """Создаёт каталог, разрешая конфликт с файлом-маркером.

    Реальные PS3 PKG содержат записи-каталоги (например ``USRDIR`` нулевого
    размера). При последовательном извлечении такая запись могла быть создана
    как пустой файл раньше дочерних файлов — каталог создаётся принудительно.
    """
    if path.is_dir():
        return
    if path.exists() or path.is_symlink():
        path.unlink()
    if path.parent != path:
        _ensure_dir(path.parent)
    path.mkdir(exist_ok=True)


def safe_entry_parts(name: str) -> list[str] | None:
    """Нормализовать имя записи PKG до безопасных компонент пути.

    Возвращает None для враждебных или пустых имён (компоненты «..», абсолютные
    пути, буквы дисков): такие записи не извлекаются вообще и считаются в
    unsafe_names — лучше пропустить файл, чем записать его не туда.
    """
    raw = name.replace("\\", "/")
    if raw.startswith("/") or ".." in raw.split("/"):
        return None
    parts = []
    for part in raw.split("/"):
        part = part.strip()
        if not part or part == ".":
            continue
        if ":" in part:
            return None
        parts.append(part)
    return parts or None


class PkgReader:
    """Чтение PS3 PKG: заголовок, таблица записей, расшифровка диапазонов."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._stream = self.path.open("rb")
        header = self._stream.read(HEADER_SIZE)
        if len(header) < HEADER_SIZE or header[:4] != b"\x7fPKG":
            raise ValueError("файл не является PS3 PKG (нет магии 7F 'PKG' в заголовке)")
        self.revision = struct.unpack(">H", header[4:6])[0]
        self.pkg_type = struct.unpack(">H", header[6:8])[0]
        if self.pkg_type == 2:
            raise ValueError("PSP/PS1-Classic PKG (pkg_type=2) не поддерживаются")
        self.item_count = struct.unpack(">I", header[0x14:0x18])[0]
        self.total_size = struct.unpack(">Q", header[0x18:0x20])[0]
        self.data_offset = struct.unpack(">Q", header[0x20:0x28])[0]
        self.data_size = struct.unpack(">Q", header[0x28:0x30])[0]
        self.content_id = header[0x30:0x60].split(b"\x00", 1)[0].decode("ascii", "replace")
        self.qa_digest = header[0x60:0x70]
        self.riv = header[0x70:0x80]
        self.file_size = self.path.stat().st_size
        if self.item_count == 0 or self.item_count > MAX_ITEM_COUNT:
            raise ValueError(f"подозрительное число записей PKG: {self.item_count}")
        if self.data_offset < HEADER_SIZE or self.data_size < self.item_count * ENTRY_SIZE:
            raise ValueError("data-область PKG меньше таблицы записей")
        if self.file_size < self.data_offset + self.data_size:
            raise ValueError(
                f"PKG обрезан: файл {self.file_size} байт, data-область требует "
                f"{self.data_offset + self.data_size} (не докачан?)")
        self.keystream_kind: str | None = None
        self.entries: list[PkgEntry] = []

    def close(self) -> None:
        self._stream.close()

    def _raw(self, offset: int, length: int) -> bytes:
        self._stream.seek(self.data_offset + offset)
        return self._stream.read(length)

    def decrypt_range(self, kind: str, start: int, length: int) -> bytes:
        """Расшифровать диапазон data-области (смещения от data_offset)."""
        if length <= 0:
            return b""
        block = start // 16
        inner = start - block * 16
        nblocks = (inner + length + 15) // 16
        chunk = self._raw(block * 16, nblocks * 16)
        if len(chunk) < inner + length:
            raise ValueError("PKG обрезан внутри запрошенного диапазона")
        ks = generate_keystream(kind, self.riv, self.qa_digest, block, nblocks)
        plain = bytes(a ^ b for a, b in zip(chunk, ks))
        return plain[inner:inner + length]

    def parse_table(self) -> list[PkgEntry]:
        """Расшифровать таблицу записей; keystream определяется автоматически.

        Кандидаты перебираются как в закреплённом pkg_extract.py: имена должны
        получиться печатным ASCII — иначе это не тот ключ/тип keystream.
        Окно чтения растёт ступенями: сначала имена укладываются в 1 МБ поверх
        таблицы (как у authority), при нехватке — 16 МБ.
        """
        windows = []
        for extra in (TABLE_NAME_WINDOW, TABLE_NAME_WINDOW * 16):
            window = min(self.data_size, self.item_count * ENTRY_SIZE + extra)
            if window not in windows:
                windows.append(window)
        primary = "debug" if self.revision == 0 else "finalized"
        for kind in dict.fromkeys([primary, "finalized", "debug"]):
            for window in windows:
                entries = self._try_parse_table(kind, window)
                if entries is not None:
                    self.keystream_kind = kind
                    self.entries = entries
                    return entries
        raise ValueError("таблица файлов PKG не расшифровалась ни одним известным keystream")

    def _try_parse_table(self, kind: str, window: int) -> list[PkgEntry] | None:
        try:
            blob = self.decrypt_range(kind, 0, window)
        except ValueError:
            return None
        entries: list[PkgEntry] = []
        for index in range(self.item_count):
            row = blob[index * ENTRY_SIZE:(index + 1) * ENTRY_SIZE]
            if len(row) < ENTRY_SIZE:
                return None
            name_offset, name_size = struct.unpack(">II", row[:8])
            file_offset, file_size = struct.unpack(">QQ", row[8:0x18])
            content_type, flags = struct.unpack(">II", row[0x18:0x20])
            if name_size == 0 or name_size > MAX_NAME_BYTES:
                return None
            if name_offset + name_size > len(blob):
                return None
            if file_size and file_offset + file_size > self.data_size:
                return None
            raw_name = blob[name_offset:name_offset + name_size]
            if any(byte < 0x20 or byte > 0x7E for byte in raw_name):
                return None
            name = raw_name.decode("ascii")
            if not name.strip():
                return None
            entries.append(PkgEntry(name, name_offset, name_size,
                                    file_offset, file_size, content_type, flags))
        return entries

    def read_entry(self, entry: PkgEntry, length: int | None = None) -> bytes:
        if self.keystream_kind is None:
            raise ValueError("таблица записей ещё не разобрана")
        want = entry.file_size if length is None else min(length, entry.file_size)
        return self.decrypt_range(self.keystream_kind, entry.file_offset, want)

    def hash_entry(self, entry: PkgEntry, algorithm: str = "sha256") -> str:
        digest = hashlib.new(algorithm)
        block = 0
        while block < entry.file_size:
            step = min(CHUNK_SIZE, entry.file_size - block)
            digest.update(self.read_entry_range(entry, block, step))
            block += step
        return digest.hexdigest()

    def read_entry_range(self, entry: PkgEntry, offset: int, length: int) -> bytes:
        if self.keystream_kind is None:
            raise ValueError("таблица записей ещё не разобрана")
        return self.decrypt_range(self.keystream_kind, entry.file_offset + offset, length)

    def copy_entry(self, entry: PkgEntry, destination: Path) -> bool:
        """Копирует запись в файл. Возвращает False для маркера-каталога,
        который уже существует как каталог (создан дочерними файлами).
        Запись-каталог, созданная раньше как пустой файл, заменяется
        каталогом через _ensure_dir."""
        _ensure_dir(destination.parent)
        if destination.is_dir():
            if entry.file_size == 0:
                return False
            raise ValueError(f"файл перекрывает каталог: {entry.name!r}")
        with destination.open("wb") as out:
            block = 0
            while block < entry.file_size:
                step = min(CHUNK_SIZE, entry.file_size - block)
                out.write(self.read_entry_range(entry, block, step))
                block += step
        return True

    def md5_file(self) -> str:
        """MD5 всего файла PKG (как в ожиданиях игры)."""
        digest = hashlib.md5()
        self._stream.seek(0)
        for chunk in iter(lambda: self._stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
        return digest.hexdigest().upper()


# --- Анализ ----------------------------------------------------------------------

def load_expectations(config_path: Path) -> dict:
    """Ожидания игры из config/contrast.json-подобного файла."""
    raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
    expected = {
        "title_id": raw.get("title_id"),
        "content_id": raw.get("content_id"),
        "pkg_size": raw.get("pkg_size_bytes"),
        "pkg_md5": raw.get("pkg_md5"),
    }
    return {key: value for key, value in expected.items() if value is not None}


def analyze_pkg(path: Path, extract_dir: Path | None = None,
                expected: dict | None = None, want_md5: bool = False,
                extract_all: bool = False,
                allow_md5_mismatch: bool = False,
                rap_hex: str | None = None) -> dict:
    reader = PkgReader(path)
    try:
        reader.parse_table()
        report: dict = {
            "pkg": path.name,
            "pkg_size": reader.file_size,
            "pkg_sha256": sha256_file(path),
            "filesystem": f"PS3 PKG (keystream: {reader.keystream_kind})",
            "keystream": reader.keystream_kind,
            "pkg_revision": f"0x{reader.revision:04X}",
            "pkg_type": reader.pkg_type,
            "content_id": reader.content_id,
            "item_count": reader.item_count,
            "file_count": len(reader.entries),
            "param_sfo": {},
            "param_sfo_path": None,
            "eboot": None,
            "prx": [],
            "spu_candidates": [],
            "files": [],
            "unsafe_names": 0,
        }
        extract_targets: set[str] = set()
        for entry in reader.entries:
            parts = safe_entry_parts(entry.name)
            if parts is None:
                report["unsafe_names"] += 1
                report["files"].append({"path": entry.name, "size": entry.file_size,
                                        "sha256": None, "kind": None, "spu_elf": False,
                                        "unsafe": True})
                continue
            relative = "/".join(parts)
            upper = relative.upper()
            is_sfo = upper.endswith("PARAM.SFO")
            is_eboot = upper.endswith("EBOOT.BIN")
            is_prx = upper.endswith((".PRX", ".SPRX"))
            relevant = is_sfo or is_eboot or is_prx
            prefix = reader.read_entry(entry, 64) if entry.file_size else b""
            spu_elf = _is_spu_elf(prefix)
            relevant = relevant or spu_elf or upper.endswith(".SPU")
            if relevant:
                if is_sfo and entry.file_size > MAX_SFO_BYTES:
                    raise ValueError(
                        f"PARAM.SFO превышает защитный лимит: {entry.file_size} байт")
                digest = reader.hash_entry(entry)
            else:
                digest = None
            kind = _binary_kind(prefix) if relevant else None
            info = {"path": relative, "size": entry.file_size, "sha256": digest,
                    "kind": kind, "spu_elf": spu_elf, "unsafe": False}
            report["files"].append(info)

            if is_sfo:
                parsed_sfo = parse_param_sfo(reader.read_entry(entry))
                preferred = relative.upper() == "PARAM.SFO"
                if parsed_sfo and (not report["param_sfo"] or preferred):
                    report["param_sfo"] = parsed_sfo
                    report["param_sfo_path"] = relative
                if parsed_sfo:
                    extract_targets.add(relative)
            if is_eboot:
                if report["eboot"] is None or upper == "USRDIR/EBOOT.BIN":
                    report["eboot"] = info
                extract_targets.add(relative)
            if is_prx:
                report["prx"].append(info)
                extract_targets.add(relative)
            if spu_elf or upper.endswith(".SPU"):
                report["spu_candidates"].append(info)
                extract_targets.add(relative)

        report["title_id"] = report["param_sfo"].get("TITLE_ID")
        report["title"] = report["param_sfo"].get("TITLE")
        report["disc_version"] = report["param_sfo"].get("APP_VER")
        report["region"] = _region_from_title_id(report["title_id"])

        title_id_valid = (isinstance(report["title_id"], str) and
                          re.fullmatch(r"[A-Z]{4}[0-9]{5}",
                                       report["title_id"].upper()) is not None)
        title_valid = isinstance(report["title"], str) and bool(report["title"].strip())
        version_valid = isinstance(report["disc_version"], str) and bool(report["disc_version"].strip())
        region_valid = report["region"] is not None
        eboot = report["eboot"]
        eboot_format_valid = False
        if eboot is not None:
            eboot_format_valid = (isinstance(eboot.get("kind"), str) and
                                  (eboot["kind"].startswith("PS3 SELF/SCE") or
                                   "ELF64 big-endian (PowerPC64" in eboot["kind"]))

        report["expected"] = dict(expected) if expected else None
        verification = {
            "title_id_ok": None,
            "content_id_ok": None,
            "pkg_size_ok": None,
            "pkg_md5_ok": None,
            "pkg_md5_actual": None,
        }
        blockers: list[str] = []
        if not report["param_sfo"]:
            blockers.append("PARAM.SFO не найден или повреждён")
        if not title_id_valid:
            blockers.append("Title ID отсутствует или не соответствует формату PS3")
        if not title_valid:
            blockers.append("название TITLE отсутствует в PARAM.SFO")
        if not version_valid:
            blockers.append("APP_VER отсутствует в PARAM.SFO")
        if not region_valid:
            blockers.append("регион не удалось определить по Title ID")
        if eboot is None:
            blockers.append("EBOOT.BIN не найден")
        elif not eboot_format_valid:
            blockers.append(f"EBOOT имеет неподтверждённый формат: {eboot.get('kind') or 'неизвестно'}")

        if expected:
            if expected.get("title_id"):
                verification["title_id_ok"] = (
                    isinstance(report["title_id"], str) and
                    report["title_id"].upper() == str(expected["title_id"]).upper())
                if not verification["title_id_ok"]:
                    blockers.append(
                        f"Title ID {report['title_id']!r} не совпадает с ожидаемым "
                        f"{expected['title_id']!r} — это не тот титул")
            if expected.get("content_id"):
                verification["content_id_ok"] = (
                    report["content_id"] == expected["content_id"])
                if not verification["content_id_ok"]:
                    blockers.append(
                        f"Content ID {report['content_id']!r} не совпадает с ожидаемым "
                        f"{expected['content_id']!r}")
            if expected.get("pkg_size") is not None:
                verification["pkg_size_ok"] = (reader.file_size == int(expected["pkg_size"]))
                if not verification["pkg_size_ok"]:
                    blockers.append(
                        f"размер PKG {reader.file_size} байт не совпадает с ожидаемым "
                        f"{expected['pkg_size']} (обрезан или другая версия)")
        if want_md5 or (expected and expected.get("pkg_md5")):
            actual_md5 = reader.md5_file()
            verification["pkg_md5_actual"] = actual_md5
            if expected and expected.get("pkg_md5"):
                expected_md5 = str(expected["pkg_md5"]).upper()
                if rap_hex is not None:
                    # «МД5» прошлой версии — это пароль лицензии (.rap),
                    # запрошенный в виде md5 (просьба пользователя: сверка
                    # должна быть точь-в-точь как в прошлой версии). Сверяем
                    # пароль с эталоном; дайджест самого PKG — наблюдение
                    # (фиксируется, но воротом не является).
                    verification["pkg_md5_kind"] = "rap-password"
                    verification["pkg_file_md5"] = actual_md5
                    verification["pkg_md5_ok"] = (rap_hex.upper() == expected_md5)
                    if not verification["pkg_md5_ok"]:
                        if allow_md5_mismatch:
                            report["file_variant"] = {
                                "digest_variant": True,
                                "expected_md5": expected_md5,
                                "actual_md5": actual_md5,
                            }
                        else:
                            blockers.append(
                                "МД5 (пароль лицензии) не совпадает с эталоном "
                                "прошлой версии — не та лицензия")
                else:
                    verification["pkg_md5_ok"] = (actual_md5 == expected_md5)
                    if not verification["pkg_md5_ok"]:
                        if allow_md5_mismatch:
                            # Режим «вариант» (прецедент B-017): файл с
                            # подтверждённой идентичностью, иной дайджест
                            # фиксируется как наблюдение, эталон не меняется.
                            report["file_variant"] = {
                                "digest_variant": True,
                                "expected_md5": expected_md5,
                                "actual_md5": actual_md5,
                            }
                        else:
                            blockers.append(
                                f"MD5 PKG {actual_md5} не совпадает с ожидаемым "
                                f"{expected_md5} — файл повреждён или не тот")

        report["verification"] = verification
        report["analysis_complete"] = bool(
            title_id_valid and title_valid and version_valid and region_valid and
            eboot is not None and eboot_format_valid and not blockers)
        report["analysis_blockers"] = blockers
        report["extraction"] = {"requested": extract_dir is not None, "files": 0}

        if extract_dir is not None:
            root = extract_dir.resolve()
            all_names = [e.name for e in reader.entries]
            dir_markers = {
                e.name for e in reader.entries
                if e.file_size == 0 and any(
                    n != e.name and n.startswith(e.name + "/")
                    for n in all_names)
            }
            for entry in reader.entries:
                parts = safe_entry_parts(entry.name)
                if parts is None:
                    continue
                if entry.name in dir_markers:
                    continue  # запись-каталог: создаётся дочерними файлами
                relative = "/".join(parts)
                if relative not in extract_targets and not extract_all:
                    continue
                destination = (root / Path(*parts)).resolve()
                if destination != root and root not in destination.parents:
                    raise ValueError(f"путь извлечения выходит за каталог назначения: {entry.name!r}")
                if reader.copy_entry(entry, destination):
                    report["extraction"]["files"] += 1
        return report
    finally:
        reader.close()


def write_markdown(reports: list[dict], out: Path) -> None:
    lines = ["# Отчёт исследования PS3 PKG (Этап 1)", "",
             "> Хеши — фактически рассчитанные значения. Сверка с ожиданиями игры — "
             "по config-файлу; расхождения перечислены как блокеры.", ""]
    for index, report in enumerate(reports, 1):
        if len(reports) > 1:
            lines.extend([f"## Пакет {index}: `{report['pkg']}`", ""])
        lines.extend([
            "### Контрольная сумма контейнера",
            f"- Файл: `{report['pkg']}`",
            f"- Размер: {report['pkg_size']} байт",
            f"- SHA-256: `{report['pkg_sha256']}`",
            f"- Content ID: `{report.get('content_id') or 'не найден'}`",
            f"- Ревизия PKG: `{report.get('pkg_revision')}`; keystream: `{report.get('keystream')}`",
            f"- Записей в контейнере: {report['item_count']}",
            f"- Статус анализа Stage 1: {'полный' if report['analysis_complete'] else 'неполный'}",
            *[f"- Блокер: {item}" for item in report["analysis_blockers"]],
            "",
            "### Идентификация из PARAM.SFO",
            f"- Title ID: `{report.get('title_id') or 'не найден'}`",
            f"- Название: {report.get('title') or 'не найдено'}",
            f"- Версия (APP_VER): `{report.get('disc_version') or 'не найдена'}`",
            f"- Регион: {(report.get('region') or {}).get('value', 'не определён')}",
            f"- PARAM.SFO: `{report.get('param_sfo_path') or 'не найден'}`",
            "",
            "### Исполняемые модули и хеши",
            "| Тип | Путь | Размер (байт) | Формат | SHA-256 |",
            "|---|---|---:|---|---|",
        ])
        if report.get("eboot"):
            module = report["eboot"]
            lines.append(f"| EBOOT | `{module['path']}` | {module['size']} | {module['kind']} | `{module['sha256']}` |")
        else:
            lines.append("| EBOOT | — | — | не найден | — |")
        for module in report["prx"]:
            lines.append(f"| PRX | `{module['path']}` | {module['size']} | {module['kind']} | `{module['sha256']}` |")
        for module in report["spu_candidates"]:
            lines.append(f"| SPU-кандидат | `{module['path']}` | {module['size']} | {module['kind']} | `{module['sha256']}` |")
        verification = report.get("verification", {})
        lines.extend([
            "",
            f"- Самостоятельных SPU ELF-кандидатов в PKG: {len(report['spu_candidates'])}",
            f"- Небезопасных имён записей (пропущены): {report['unsafe_names']}",
            f"- Извлечено модулей для анализа: {report['extraction']['files']}"
            if report["extraction"]["requested"] else "- Извлечение модулей не запрашивалось.",
            "- Важно: SPU ELF, встроенные в EBOOT/PRX, выявляются отдельным сканером Этапа 2.",
            "",
            "### Сверка с ожиданиями игры",
            f"- Title ID: {verification.get('title_id_ok')}",
            f"- Content ID: {verification.get('content_id_ok')}",
            f"- Размер PKG: {verification.get('pkg_size_ok')}",
            (f"- МД5 (пароль лицензии, как в прошлой версии): {verification.get('pkg_md5_ok')}"
             f"; дайджест PKG (наблюдение): `{verification.get('pkg_file_md5')}`"
             if verification.get("pkg_md5_kind") == "rap-password" else
             f"- MD5 PKG: {verification.get('pkg_md5_ok')}"
             + (f" (факт: `{verification.get('pkg_md5_actual')}`)"
                if verification.get("pkg_md5_actual") else "")),
            "",
            "### Содержимое PKG",
            "| Путь | Размер (байт) | SHA-256 |",
            "|---|---:|---|",
        ])
        for entry in report["files"]:
            digest = f"`{entry['sha256']}`" if entry["sha256"] else "не рассчитан (не модуль)"
            marker = " **[небезопасное имя]**" if entry.get("unsafe") else ""
            lines.append(f"| `{entry['path']}`{marker} | {entry['size']} | {digest} |")
        lines.append("")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Исследование PS3 PKG (Stage 1)")
    parser.add_argument("pkg", nargs="+", help="Путь к PS3 PKG-контейнеру")
    parser.add_argument("--out", default="docs/PKG_ANALYSIS.md", help="Markdown-отчёт")
    parser.add_argument("--json-out", default="pkg-report.json", help="JSON-отчёт")
    parser.add_argument("--extract-dir",
                        help="Извлечь PARAM.SFO, EBOOT, PRX и standalone SPU-кандидаты")
    parser.add_argument("--allow-md5-mismatch", action="store_true",
                        help="режим вариант: идентичность строго, иной MD5 "
                             "фиксируется в file_variant (эталон не меняется)")
    parser.add_argument("--extract-all", action="store_true",
                        help="Извлечь ВСЕ безопасные записи PKG (не только модули)")
    parser.add_argument("--expect-config",
                        help="JSON с ожиданиями игры (config/contrast.json)")
    parser.add_argument("--md5", action="store_true",
                        help="Посчитать MD5 всего PKG даже без --expect-config")
    parser.add_argument("--rap",
                        help="Файл .rap (16 байт) или текстовых 32 hex-символа: "
                             "пароль лицензии для проверки «МД5» прошлой версии "
                             "(значение не логируется)")
    args = parser.parse_args(argv)

    expected = load_expectations(Path(args.expect_config)) if args.expect_config else None
    extract_dir = Path(args.extract_dir) if args.extract_dir else None
    rap_hex = None
    if args.rap:
        rap_path = Path(args.rap)
        data = rap_path.read_bytes()
        text = data.decode("ascii", errors="ignore").strip()
        if len(text) == 32 and all(c in "0123456789abcdefABCDEF" for c in text):
            rap_hex = text
        elif len(data) == 16:
            rap_hex = data.hex()
        else:
            print("[pkg] Ошибка: .rap должен быть 16 байт или 32 hex-символа",
                  file=sys.stderr)
            return 2
        print("[pkg] пароль лицензии (.rap) принят для проверки МД5 "
              "(значение не логируется)")
    reports = []
    try:
        for value in args.pkg:
            source = Path(value)
            if not source.is_file():
                raise FileNotFoundError(f"файл PKG не найден: {source}")
            print(f"[pkg] Исследование {source.name} ({source.stat().st_size} байт)")
            reports.append(analyze_pkg(source, extract_dir, expected, args.md5,
                                       extract_all=args.extract_all,
                                       allow_md5_mismatch=args.allow_md5_mismatch,
                                       rap_hex=rap_hex))
    except (OSError, ValueError, struct.error) as exc:
        print(f"[pkg] Ошибка: {exc}", file=sys.stderr)
        return 2

    markdown = Path(args.out)
    json_path = Path(args.json_out)
    write_markdown(reports, markdown)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(reports, indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8")
    print(f"[pkg] Отчёт: {markdown}; JSON: {json_path}")
    incomplete = [report for report in reports if not report.get("analysis_complete")]
    if incomplete:
        for report in incomplete:
            print(f"[pkg] Анализ неполный для {report['pkg']}: " +
                  "; ".join(report.get("analysis_blockers", [])), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
