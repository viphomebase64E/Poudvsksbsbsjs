#!/usr/bin/env python3
"""Исследование ISO PS3 (Этап 1): структура, PARAM.SFO и исполняемые модули.

Читает ISO9660 без загрузки всего образа/файла в RAM, считает SHA-256 образа и
обнаруженных модулей, определяет SELF/ELF, извлекает PARAM.SFO, EBOOT.BIN, PRX и
самостоятельные SPU ELF. Исходный ISO и извлечённые игровые файлы не изменяет.

Пример:
    python3 tools/iso_analyzer.py game.iso --out docs/ISO_ANALYSIS.md \
        --json-out iso-report.json --extract-dir /tmp/game-extracted
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path, PurePosixPath

SECTOR = 2048
CHUNK_SIZE = 4 * 1024 * 1024
MAX_DIRECTORY_BYTES = 128 * 1024 * 1024
MAX_SFO_BYTES = 16 * 1024 * 1024


def sha256_file(path: Path, chunk_size: int = CHUNK_SIZE) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()


def _bounded_slice(data: bytes, start: int, length: int) -> bytes:
    if start < 0 or length < 0 or start > len(data) or length > len(data) - start:
        return b""
    return data[start:start + length]


def parse_param_sfo(data: bytes) -> dict[str, object]:
    """Разобрать PARAM.SFO по реальному 16-байтовому формату записей PSF."""
    if len(data) < 0x14 or data[:4] != b"\x00PSF":
        return {}
    _magic, _version, key_start, data_start, count = struct.unpack_from("<IIIII", data, 0)
    if key_start > len(data) or data_start > len(data):
        return {}
    max_entries = (len(data) - 0x14) // 0x10
    if count > max_entries:
        return {}

    result: dict[str, object] = {}
    for index in range(count):
        entry_off = 0x14 + index * 0x10
        key_off, data_type, value_len, _value_max, value_off = struct.unpack_from(
            "<HHIII", data, entry_off)
        key_pos = key_start + key_off
        if key_pos >= len(data):
            continue
        key_end = data.find(b"\x00", key_pos)
        if key_end < 0:
            continue
        key = data[key_pos:key_end].decode("ascii", "replace")
        raw = _bounded_slice(data, data_start + value_off, value_len)
        if not key or len(raw) != value_len:
            continue
        if data_type & 0x0200:  # PSF_TYPE_STRING
            value: object = raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
        elif data_type & 0x0400 and len(raw) == 4:  # PSF_TYPE_INT
            value = int.from_bytes(raw, "little", signed=False)
        else:
            value = raw.hex()
        result[key] = value
    return result


def _region_from_title_id(title_id: object) -> dict[str, str] | None:
    if not isinstance(title_id, str) or len(title_id) < 4:
        return None
    prefix = title_id[:4].upper()
    regions = {
        "BLES": "Europe", "BCES": "Europe", "NPEB": "Europe",
        "BLUS": "North America", "BCUS": "North America", "NPUB": "North America",
        "BLAS": "Asia", "BCAS": "Asia", "NPJB": "Japan/Asia",
        "BLJM": "Japan", "BCJS": "Japan", "NPJA": "Japan",
        "BLKS": "Korea", "BCKS": "Korea", "NPHK": "Hong Kong",
    }
    region = regions.get(prefix)
    if not region:
        return None
    return {"value": region, "method": f"heuristic from Title ID prefix {prefix}"}


def _binary_kind(prefix: bytes) -> str:
    if prefix.startswith(b"\x7fELF"):
        if len(prefix) >= 20:
            elf_class = {1: "ELF32", 2: "ELF64"}.get(prefix[4], "ELF")
            endian = {1: "little-endian", 2: "big-endian"}.get(prefix[5], "unknown-endian")
            machine = int.from_bytes(prefix[18:20], "big" if prefix[5] == 2 else "little")
            name = {0x0007: "SPU", 0x0015: "PowerPC64", 0x0014: "PowerPC"}.get(machine)
            return f"{elf_class} {endian}" + (f" ({name}, e_machine=0x{machine:04X})" if name else
                                                f" (e_machine=0x{machine:04X})")
        return "ELF (заголовок обрезан)"
    if prefix.startswith(b"SCE\x00"):
        return "PS3 SELF/SCE (зашифрованный или fSELF; требуется проверка key revision)"
    return "не ELF/SELF"


class IsoReader:
    """Потоковый минимальный ISO9660-ридер для Primary Volume Descriptor."""

    def __init__(self, path: Path):
        self.path = path
        self.size = path.stat().st_size
        self.stream = path.open("rb")
        try:
            self.stream.seek(16 * SECTOR)
            pvd = self.stream.read(SECTOR)
            if len(pvd) != SECTOR or pvd[0] != 1 or pvd[1:6] != b"CD001" or pvd[6] != 1:
                raise ValueError("не найден ISO9660 Primary Volume Descriptor (сектор 16)")
            root = pvd[156:190]
            if len(root) < 34 or root[0] < 34:
                raise ValueError("некорректная запись корневого каталога ISO9660")
            self.root_lba = struct.unpack_from("<I", root, 2)[0]
            self.root_size = struct.unpack_from("<I", root, 10)[0]
            self._check_extent(self.root_lba, self.root_size)
        except Exception:
            self.stream.close()
            raise

    def close(self) -> None:
        self.stream.close()

    def _check_extent(self, lba: int, size: int) -> None:
        start = lba * SECTOR
        if lba < 0 or size < 0 or start > self.size or size > self.size - start:
            raise ValueError(f"extent вне границ ISO: LBA={lba}, размер={size}")

    def read_extent(self, lba: int, size: int) -> bytes:
        self._check_extent(lba, size)
        self.stream.seek(lba * SECTOR)
        data = self.stream.read(size)
        if len(data) != size:
            raise ValueError(f"обрезанный extent ISO: LBA={lba}, ожидалось {size}, получено {len(data)}")
        return data

    def read_prefix(self, lba: int, size: int, amount: int = 64) -> bytes:
        self._check_extent(lba, size)
        self.stream.seek(lba * SECTOR)
        return self.stream.read(min(size, amount))

    def hash_extent(self, lba: int, size: int) -> str:
        self._check_extent(lba, size)
        self.stream.seek(lba * SECTOR)
        remaining = size
        digest = hashlib.sha256()
        while remaining:
            block = self.stream.read(min(CHUNK_SIZE, remaining))
            if not block:
                raise ValueError(f"обрезанный extent при SHA-256: LBA={lba}")
            digest.update(block)
            remaining -= len(block)
        return digest.hexdigest()

    def copy_extent(self, lba: int, size: int, destination: Path) -> None:
        self._check_extent(lba, size)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.with_suffix(destination.suffix + ".part")
        self.stream.seek(lba * SECTOR)
        remaining = size
        try:
            with temp.open("wb") as target:
                while remaining:
                    block = self.stream.read(min(CHUNK_SIZE, remaining))
                    if not block:
                        raise ValueError(f"обрезанный extent при извлечении: LBA={lba}")
                    target.write(block)
                    remaining -= len(block)
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)

    def list_dir(self, lba: int, size: int) -> list[dict]:
        if size > MAX_DIRECTORY_BYTES:
            raise ValueError(f"каталог ISO9660 слишком велик для безопасного разбора: {size} байт")
        data = self.read_extent(lba, size)
        entries = []
        pos = 0
        while pos < len(data):
            record_len = data[pos]
            if record_len == 0:
                pos = ((pos // SECTOR) + 1) * SECTOR
                continue
            if record_len < 34 or pos + record_len > len(data):
                raise ValueError(f"повреждённая запись каталога на LBA={lba}, offset={pos}")
            record = data[pos:pos + record_len]
            name_len = record[32]
            if 33 + name_len > record_len:
                raise ValueError(f"повреждённое имя записи ISO9660 на LBA={lba}, offset={pos}")
            raw_name = record[33:33 + name_len]
            if raw_name == b"\x00":
                name = "."
            elif raw_name == b"\x01":
                name = ".."
            else:
                name = raw_name.decode("ascii", "replace").split(";", 1)[0]
            extent_lba = struct.unpack_from("<I", record, 2)[0]
            data_size = struct.unpack_from("<I", record, 10)[0]
            is_dir = bool(record[25] & 0x02)
            self._check_extent(extent_lba, data_size)
            entries.append({"name": name, "lba": extent_lba, "size": data_size,
                            "dir": is_dir, "multi_extent": bool(record[25] & 0x80)})
            pos += record_len
        return entries

    def walk(self) -> list[dict]:
        files: list[dict] = []
        seen_dirs: set[tuple[int, int]] = set()

        def visit(lba: int, size: int, prefix: str, depth: int) -> None:
            if depth > 64:
                raise ValueError("превышена максимальная глубина каталогов ISO9660")
            key = (lba, size)
            if key in seen_dirs:
                return
            seen_dirs.add(key)
            for entry in self.list_dir(lba, size):
                if entry["name"] in {".", ".."}:
                    continue
                # ISO9660 path records cannot contain '/', but reject them rather
                # than allowing a malformed image to escape the extraction root.
                name = entry["name"].replace("/", "_").replace("\\", "_")
                relative = f"{prefix}{name}"
                if entry["dir"]:
                    visit(entry["lba"], entry["size"], relative + "/", depth + 1)
                else:
                    files.append({"path": relative, "lba": entry["lba"],
                                  "size": entry["size"], "multi_extent": entry["multi_extent"]})

        visit(self.root_lba, self.root_size, "", 0)
        return files


def _is_spu_elf(prefix: bytes) -> bool:
    return (len(prefix) >= 20 and prefix[:4] == b"\x7fELF" and prefix[4] == 1
            and prefix[5] == 2 and int.from_bytes(prefix[18:20], "big") == 0x17)


def analyze_iso(path: Path, extract_dir: Path | None = None) -> dict:
    reader = IsoReader(path)
    try:
        entries = reader.walk()
        report: dict = {
            "iso": path.name,
            "iso_size": path.stat().st_size,
            "iso_sha256": sha256_file(path),
            "filesystem": "ISO9660 (PVD)",
            "file_count": len(entries),
            "param_sfo": {},
            "param_sfo_path": None,
            "eboot": None,
            "prx": [],
            "spu_candidates": [],
            "files": [],
        }
        extract_targets: set[str] = set()
        for entry in entries:
            relative = entry["path"]
            upper = relative.upper()
            is_sfo = upper.endswith("PARAM.SFO")
            is_eboot = upper.endswith("EBOOT.BIN")
            is_prx = upper.endswith((".PRX", ".SPRX"))
            prefix = reader.read_prefix(entry["lba"], entry["size"], 64)
            kind = _binary_kind(prefix)
            spu_elf = _is_spu_elf(prefix)
            relevant = is_sfo or is_eboot or is_prx or spu_elf or upper.endswith(".SPU")
            digest = reader.hash_extent(entry["lba"], entry["size"]) if relevant else None
            info = {"path": relative, "size": entry["size"], "sha256": digest,
                    "kind": kind if relevant else None,
                    "spu_elf": spu_elf,
                    "multi_extent": entry["multi_extent"]}
            report["files"].append(info)

            if is_sfo:
                if entry["size"] > MAX_SFO_BYTES:
                    raise ValueError(f"PARAM.SFO превышает защитный лимит: {entry['size']} байт")
                data = reader.read_extent(entry["lba"], entry["size"])
                parsed_sfo = parse_param_sfo(data)
                preferred_sfo = upper == "PS3_GAME/PARAM.SFO"
                if parsed_sfo and (not report["param_sfo"] or preferred_sfo):
                    report["param_sfo"] = parsed_sfo
                    report["param_sfo_path"] = relative
                if parsed_sfo:
                    extract_targets.add(relative)
            if is_eboot:
                if (report["eboot"] is None or upper == "PS3_GAME/USRDIR/EBOOT.BIN"):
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
        relevant_modules = ([report["eboot"]] if report["eboot"] else []) + report["prx"] + report["spu_candidates"]
        multi_extent_paths = [module["path"] for module in relevant_modules if module.get("multi_extent")]
        title_id_valid = (isinstance(report["title_id"], str) and
                          re.fullmatch(r"[A-Z]{4}[0-9]{5}", report["title_id"].upper()) is not None)
        title_valid = isinstance(report["title"], str) and bool(report["title"].strip())
        version_valid = isinstance(report["disc_version"], str) and bool(report["disc_version"].strip())
        region_valid = report["region"] is not None
        sfo_path = report.get("param_sfo_path")
        sfo_path_valid = isinstance(sfo_path, str) and sfo_path.upper() == "PS3_GAME/PARAM.SFO"
        eboot_path_valid = (report["eboot"].get("path", "").upper() ==
                            "PS3_GAME/USRDIR/EBOOT.BIN") if report["eboot"] else False
        eboot_kind = report["eboot"].get("kind", "") if report["eboot"] else ""
        eboot_format_valid = (isinstance(eboot_kind, str) and
                              (eboot_kind.startswith("PS3 SELF/SCE") or
                               "ELF64 big-endian (PowerPC64" in eboot_kind))
        report["analysis_complete"] = bool(
            title_id_valid and title_valid and version_valid and region_valid and
            sfo_path_valid and eboot_path_valid and eboot_format_valid and not multi_extent_paths)
        report["analysis_blockers"] = []
        if not report["param_sfo"]:
            report["analysis_blockers"].append("PARAM.SFO не найден или повреждён")
        elif not sfo_path_valid:
            report["analysis_blockers"].append(
                f"основной PS3_GAME/PARAM.SFO не найден (прочитан {report.get('param_sfo_path')})")
        if not title_id_valid:
            report["analysis_blockers"].append("Title ID отсутствует или не соответствует формату PS3")
        if not title_valid:
            report["analysis_blockers"].append("название TITLE отсутствует в PARAM.SFO")
        if not version_valid:
            report["analysis_blockers"].append("APP_VER отсутствует в PARAM.SFO")
        if not region_valid:
            report["analysis_blockers"].append("регион не удалось определить по Title ID")
        if not report["eboot"]:
            report["analysis_blockers"].append("EBOOT.BIN не найден")
        else:
            if not eboot_path_valid:
                report["analysis_blockers"].append(
                    f"основной PS3_GAME/USRDIR/EBOOT.BIN не найден (обнаружен {report['eboot'].get('path')})")
            if not eboot_format_valid:
                report["analysis_blockers"].append(
                    f"EBOOT имеет неподтверждённый формат: {eboot_kind or 'неизвестно'}")
        if multi_extent_paths:
            report["analysis_blockers"].append(
                "multi-extent модуль(и) не объединены: " + ", ".join(multi_extent_paths))
        report["extraction"] = {"requested": extract_dir is not None, "files": 0}

        if extract_dir is not None:
            root = extract_dir.resolve()
            for info in report["files"]:
                if info["path"] not in extract_targets:
                    continue
                relative_path = PurePosixPath(info["path"])
                if relative_path.is_absolute() or ".." in relative_path.parts:
                    raise ValueError(f"небезопасный путь ISO9660 при извлечении: {info['path']!r}")
                destination = (root / Path(*relative_path.parts)).resolve()
                if destination != root and root not in destination.parents:
                    raise ValueError(f"путь извлечения выходит за каталог назначения: {info['path']!r}")
                entry = next(item for item in entries if item["path"] == info["path"])
                reader.copy_extent(entry["lba"], entry["size"], destination)
                report["extraction"]["files"] += 1
    finally:
        reader.close()
    return report


def _format_region(report: dict) -> str:
    region = report.get("region")
    if not region:
        return "не определён"
    return f"{region['value']} (эвристика: {region['method']})"


def write_markdown(reports: list[dict], out: Path) -> None:
    lines = ["# Отчёт исследования ISO PS3 (Этап 1)", "",
             "> Хеш ISO и хеши модулей — фактически рассчитанные значения. Регион по Title ID — эвристический вывод; он не заменяет проверку релиза.", ""]
    for index, report in enumerate(reports, 1):
        if len(reports) > 1:
            lines.extend([f"## Образ {index}: `{report['iso']}`", ""])
        lines.extend([
            "### Контрольная сумма образа",
            f"- Файл: `{report['iso']}`",
            f"- Размер: {report['iso_size']} байт",
            f"- SHA-256: `{report['iso_sha256']}`",
            f"- Файлов в ISO9660: {report['file_count']}",
            f"- Статус анализа Stage 1: {'полный' if report['analysis_complete'] else 'неполный'}",
            *[f"- Блокер: {item}" for item in report['analysis_blockers']],
            "",
            "### Идентификация из PARAM.SFO",
            f"- Title ID: `{report.get('title_id') or 'не найден'}`",
            f"- Название: {report.get('title') or 'не найдено'}",
            f"- Версия диска (APP_VER): `{report.get('disc_version') or 'не найдена'}`",
            f"- Регион: {_format_region(report)}",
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
        lines.extend([
            "",
            f"- Самостоятельных SPU ELF-кандидатов в ISO: {len(report['spu_candidates'])}",
            f"- Извлечено модулей для анализа: {report['extraction']['files']}" if report['extraction']['requested'] else "- Извлечение модулей не запрашивалось.",
            "- Важно: SPU ELF, встроенные в EBOOT/PRX, выявляются отдельным сканером Этапа 2.",
            "",
            "### Содержимое ISO9660",
            "| Путь | Размер (байт) | SHA-256 |",
            "|---|---:|---|",
        ])
        for entry in report["files"]:
            digest = f"`{entry['sha256']}`" if entry["sha256"] else "не рассчитан (не модуль)"
            lines.append(f"| `{entry['path']}` | {entry['size']} | {digest} |")
        lines.append("")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Исследование ISO PS3 (Stage 1)")
    parser.add_argument("iso", nargs="+", help="Путь к ISO9660-образу")
    parser.add_argument("--out", default="docs/ISO_ANALYSIS.md", help="Markdown-отчёт")
    parser.add_argument("--json-out", default="iso-report.json", help="JSON-отчёт")
    parser.add_argument("--extract-dir", help="Извлечь PARAM.SFO, EBOOT, PRX и standalone SPU-кандидаты")
    args = parser.parse_args()

    extract_dir = Path(args.extract_dir) if args.extract_dir else None
    reports = []
    try:
        for value in args.iso:
            source = Path(value)
            if not source.is_file():
                raise FileNotFoundError(f"файл ISO не найден: {source}")
            print(f"[iso] Исследование {source.name} ({source.stat().st_size} байт)")
            reports.append(analyze_iso(source, extract_dir))
    except (OSError, ValueError, struct.error) as exc:
        print(f"[iso] Ошибка: {exc}", file=sys.stderr)
        return 2

    markdown = Path(args.out)
    json_path = Path(args.json_out)
    write_markdown(reports, markdown)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(reports, indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8")
    print(f"[iso] Отчёт: {markdown}; JSON: {json_path}")
    incomplete = [report for report in reports if not report.get("analysis_complete")]
    if incomplete:
        for report in incomplete:
            print(f"[iso] Анализ неполный для {report['iso']}: " +
                  "; ".join(report.get("analysis_blockers", [])), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
