"""Сверка дайджестов чтений устройства с эталонными хэшами ISO (B-022, раунд 17).

Левая сторона: строки вида
    [fs] sha256 fd=3 path='/dev_bdvd/PS3_GAME/USRDIR/DATA/FILELIST.BIN' bytes=26144 digest=<hex64>
из err-лога устройства (runtime/ppu/ppu_fs.cpp, AUDIO_FS_DIGEST, beta r17+).

Правая сторона: файл iso-bank-sha256.txt из прогона Recompilation (recomp.yml):
    <hex64>  <size>  <relpath-от-USRDIR>

Вердикты по каждому чтению устройства:
    OK        — имя найдено, размер совпадает, дайджест совпадает;
    CORRUPT   — размер совпадает, дайджест РАЗЛИЧАЕТСЯ (файл устройства битый);
    PARTIAL   — прочитано меньше размера ISO (дайджест префикса; сверять оффлайн);
    UNKNOWN   — имя не найдено в списке ISO (другая версия/путь).
Итоговый код выхода: 0 — нет CORRUPT; 1 — есть CORRUPT; 2 — ошибка пользования.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DEVICE_LINE = re.compile(
    r"\[fs\] sha256 fd=(\d+) path='([^']*)' bytes=(\d+) digest=([0-9a-f]{64})"
)
ISO_LINE = re.compile(r"^([0-9a-f]{64})\s+(\d+)\s+(.+)$")


@dataclass
class DeviceDigest:
    fd: int
    path: str
    bytes: int
    digest: str


@dataclass
class IsoFile:
    digest: str
    size: int
    relpath: str


def parse_device_log(text: str) -> list[DeviceDigest]:
    out = []
    for m in DEVICE_LINE.finditer(text):
        out.append(DeviceDigest(int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)))
    return out


def parse_digest_list(text: str) -> list[DeviceDigest]:
    """The device's own filelist-sha256.txt («Проверка файлов» row) — the same
    format the ISO list uses. Each line becomes a digest entry whose path is
    the USRDIR-relative name, so compare() matches it one-to-one."""
    out = []
    for line in text.splitlines():
        m = ISO_LINE.match(line.strip())
        if m:
            out.append(DeviceDigest(-1, m.group(3).strip(), int(m.group(2)), m.group(1)))
    return out


def parse_iso_list(text: str) -> list[IsoFile]:
    out = []
    for line in text.splitlines():
        m = ISO_LINE.match(line.strip())
        if m:
            out.append(IsoFile(m.group(1), int(m.group(2)), m.group(3).strip()))
    return out


def _usrdir_suffix(path: str) -> str:
    """'/dev_bdvd/PS3_GAME/USRDIR/DATA/X.BIN' -> 'DATA/X.BIN' (как в списке ISO)."""
    i = path.find("USRDIR/")
    if i < 0:
        return path.lstrip("/")
    return path[i + len("USRDIR/"):]


def compare(
    iso: list[IsoFile],
    device: list[DeviceDigest],
) -> tuple[list[dict], int]:
    by_name = {f.relpath: f for f in iso}
    rows = []
    corrupt = 0
    for d in device:
        rel = _usrdir_suffix(d.path)
        ref = by_name.get(rel)
        if ref is None:
            # файл мог быть открыт по другому дереву (dev_hdd0 и т.п.) — ищем по хвосту
            cand = [f for name, f in by_name.items() if name.endswith("/" + rel) or rel.endswith("/" + name)]
            ref = cand[0] if len(cand) == 1 else None
        if ref is None:
            verdict = "UNKNOWN"
        elif d.bytes < ref.size:
            verdict = "PARTIAL"
        elif d.bytes > ref.size:
            verdict = "SIZE-MISMATCH"
        elif d.digest == ref.digest:
            verdict = "OK"
        else:
            verdict = "CORRUPT"
            corrupt += 1
        rows.append({
            "verdict": verdict,
            "fd": d.fd,
            "path": d.path,
            "bytes": d.bytes,
            "device_digest": d.digest,
            "iso_relpath": ref.relpath if ref else None,
            "iso_size": ref.size if ref else None,
            "iso_digest": ref.digest if ref else None,
        })
    return rows, corrupt


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--iso", required=True, help="iso-bank-sha256.txt из прогона Recompilation")
    p.add_argument("--device-log", nargs="*", default=[],
                   help="err-лог(и) устройства со строками [fs] sha256")
    p.add_argument("--device-list", nargs="*", default=[],
                   help="файл(ы) filelist-sha256.txt с устройства («Проверка файлов», "
                        "тот же формат, что и список ISO)")
    p.add_argument("--json-out", help="путь для JSON-отчёта")
    args = p.parse_args(argv)

    if not args.device_log and not args.device_list:
        p.error("нужен хотя бы один из --device-log / --device-list")
    iso_text = Path(args.iso).read_text(encoding="utf-8", errors="replace")
    device = []
    for p_ in args.device_log:
        device.extend(parse_device_log(Path(p_).read_text(encoding="utf-8", errors="replace")))
    for p_ in args.device_list:
        device.extend(parse_digest_list(Path(p_).read_text(encoding="utf-8", errors="replace")))
    iso = parse_iso_list(iso_text)
    if not iso:
        print("В списке ISO не найдено ни одной строки — проверьте формат", file=sys.stderr)
        return 2
    rows, corrupt = compare(iso, device)

    counts: dict[str, int] = {}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    for r in rows:
        print(f"{r['verdict']:<14} {r['path']}  bytes={r['bytes']}")
        if r["verdict"] in ("CORRUPT", "PARTIAL", "SIZE-MISMATCH"):
            print(f"               iso: {r['iso_relpath']} size={r['iso_size']} "
                  f"digest={r['iso_digest']}")
    print("Итог:", {k: v for k, v in sorted(counts.items())} or "нет строк устройства")
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps({"rows": rows, "counts": counts}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return 1 if corrupt else 0


if __name__ == "__main__":
    raise SystemExit(main())
