#!/usr/bin/env python3
"""Скачать пользовательский файл по публичной ссылке MEGA.

Приоритет: MEGAcmd (если установлен) → библиотека mega.py с проверкой
встроенного MAC MEGA. Ссылка и ключ не записываются в манифест/логи. Полный
файл дополнительно проверяется по размеру (если задан) и SHA-256.

Использование:
    python3 tools/mega_download.py --url '<MEGA_URL>' --out /tmp/game \
        --filename 'game.iso'
    python3 tools/mega_download.py --url '<MEGA_URL>' --dry-run

Для GitHub Actions предпочтителен `mega.py`: MEGA API возвращает шифрованные
данные, поэтому сохранять прямой HTTP-ответ как ISO нельзя.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from pathlib import Path
from urllib.parse import urlsplit


def parse_mega_url(url: str) -> dict[str, str]:
    """Разобрать file/folder-ссылку MEGA, не раскрывая ключ в диагностике."""
    value = url.strip()
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.hostname not in {"mega.nz", "www.mega.nz"}:
        raise ValueError("ожидалась HTTPS-ссылка на mega.nz")
    if parsed.query or parsed.username or parsed.password or parsed.port:
        raise ValueError("параметры URL, учётные данные и нестандартный порт не поддерживаются")

    m = re.fullmatch(r"/(file|folder)/([A-Za-z0-9_-]+)", parsed.path)
    if m and re.fullmatch(r"[A-Za-z0-9_-]+", parsed.fragment):
        return {"kind": m.group(1), "id": m.group(2), "key": parsed.fragment}

    # Совместимость со старым форматом ссылок: mega.nz/#!ID!KEY и mega.nz/#F!ID!KEY.
    frag = parsed.fragment
    m = re.fullmatch(r"(!|F!)([A-Za-z0-9_-]+)!([A-Za-z0-9_-]+)", frag)
    if m:
        return {"kind": "folder" if m.group(1) == "F!" else "file",
                "id": m.group(2), "key": m.group(3)}
    raise ValueError("неподдерживаемый формат ссылки MEGA (нужен file/folder URL с ключом)")


def sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_manifest(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_manifest(path: Path, manifest: dict) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    temp.replace(path)


def _already_verified(out: Path, name: str, manifest: dict,
                      expected_size: int | None) -> bool:
    entries = manifest.get("files")
    if not isinstance(entries, dict):
        return False
    entry = entries.get(name)
    target = out / name
    if not isinstance(entry, dict) or not target.is_file() or not entry.get("sha256"):
        return False
    actual_size = target.stat().st_size
    if actual_size != entry.get("size") or (expected_size is not None and actual_size != expected_size):
        return False
    return sha256_file(target) == entry["sha256"]


def _run_megacmd(url: str, out: Path) -> bool:
    """MEGAcmd handles MEGA's link-key decryption and its own transfer resume."""
    executable = shutil.which("mega-get")
    if not executable:
        return False
    result = subprocess.run([executable, url, str(out)], capture_output=True, text=True)
    if result.returncode == 0:
        print("[mega] MEGAcmd: загрузка завершена")
        return True
    # Do not echo the raw error: some MEGAcmd versions include the share key in it.
    print(f"[mega] MEGAcmd завершился с кодом {result.returncode}; пробую библиотеку mega.py",
          file=sys.stderr)
    return False


def _safe_exception_details(exc: Exception) -> str:
    """Return numeric transport diagnostics only; never include MEGA URL/key or exception text."""
    details = [type(exc).__name__]
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if not isinstance(status, int) or isinstance(status, bool):
        status = getattr(exc, "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool):
        details.append(f"http_status={status}")
    for attribute in ("code", "errno"):
        value = getattr(exc, attribute, None)
        if isinstance(value, int) and not isinstance(value, bool):
            details.append(f"{attribute}={value}")
    frames = traceback.extract_tb(exc.__traceback__)
    if frames:
        frame = frames[-1]
        function = frame.name if re.fullmatch(r"[A-Za-z0-9_<>]+", frame.name) else "unknown"
        details.append(f"frame={Path(frame.filename).name}:{frame.lineno}:{function}")
    attribute_name = getattr(exc, "name", None)
    if isinstance(attribute_name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", attribute_name):
        details.append(f"attribute={attribute_name}")
    return ", ".join(details)


def _run_mega_py(url: str, out: Path, filename: str) -> Path:
    """Скачать file-ссылку через mega.py (API + AES-CTR + проверка MAC MEGA)."""
    try:
        from mega import Mega  # package: mega.py; NOT the unrelated Arduino package `megapy`
    except ImportError as exc:
        details = _safe_exception_details(exc)
        if getattr(exc, "name", None) == "mega":
            raise RuntimeError(
                f"библиотека mega.py отсутствует или не экспортирует Mega ({details})"
            ) from None
        raise RuntimeError(f"ошибка импорта mega.py ({details})") from None
    except Exception as exc:  # importing old crypto/network dependencies can fail before download_url
        details = _safe_exception_details(exc)
        raise RuntimeError(f"ошибка инициализации модуля mega.py ({details})") from None
    try:
        result = Mega().download_url(url, dest_path=str(out), dest_filename=filename)
    except Exception as exc:  # library exceptions include HTTP and MEGA API errors
        details = _safe_exception_details(exc)
        raise RuntimeError(f"mega.py не смог загрузить/проверить файл ({details})") from None
    downloaded = Path(result) if result else out / filename
    if not downloaded.is_file():
        raise RuntimeError("mega.py завершился без созданного файла")
    return downloaded


def _safe_filename(value: str) -> str:
    name = Path(value).name
    if not name or name in {".", ".."} or "\x00" in name:
        raise ValueError("некорректное имя файла")
    return name


def main() -> int:
    parser = argparse.ArgumentParser(description="Скачать ISO игры с MEGA")
    parser.add_argument("--url", default=os.environ.get("MEGA_LINK", ""),
                        help="Публичная ссылка MEGA (или переменная MEGA_LINK)")
    parser.add_argument("--out", default="game", help="Каталог назначения")
    parser.add_argument("--filename", default="game.iso",
                        help="Безопасное имя выходного файла (по умолчанию: game.iso)")
    parser.add_argument("--expected-size", type=int, default=None,
                        help="Необязательная точная ожидаемая длина в байтах")
    parser.add_argument("--dry-run", action="store_true",
                        help="Проверить формат ссылки, не обращаясь к сети")
    args = parser.parse_args()
    if not args.url:
        print("Ошибка: укажите --url или MEGA_LINK", file=sys.stderr)
        return 2
    if args.expected_size is not None and args.expected_size <= 0:
        print("Ошибка: --expected-size должен быть положительным", file=sys.stderr)
        return 2
    try:
        parsed = parse_mega_url(args.url)
        filename = _safe_filename(args.filename)
    except ValueError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2

    print(f"[mega] Ссылка распознана: kind={parsed['kind']}, ключ=присутствует")
    if args.dry_run:
        print("[mega] dry-run: сетевой запрос не выполнялся")
        return 0
    if parsed["kind"] != "file":
        print("Ошибка: для folder-ссылки требуется MEGAcmd; поддержка папок библиотекой не используется",
              file=sys.stderr)
        if not shutil.which("mega-get"):
            print("Установите MEGAcmd или используйте публичную file-ссылку.", file=sys.stderr)
            return 2

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / filename
    manifest_path = out / "manifest.json"
    manifest = _load_manifest(manifest_path)
    if not isinstance(manifest.get("files"), dict):
        manifest = {"schema_version": 1, "files": {}}
    if _already_verified(out, filename, manifest, args.expected_size):
        print(f"[mega] {filename} уже скачан и проверен — пропускаю")
        return 0

    try:
        used_megacmd = _run_megacmd(args.url, out)
        if not used_megacmd or not target.is_file():
            if parsed["kind"] != "file":
                raise RuntimeError("MEGAcmd не скачал folder-ссылку")
            downloaded = _run_mega_py(args.url, out, filename)
            if downloaded != target:
                if target.exists():
                    target.unlink()
                downloaded.replace(target)
        if not target.is_file() or target.stat().st_size == 0:
            raise RuntimeError("после загрузки файл отсутствует или пуст")
        size = target.stat().st_size
        if args.expected_size is not None and size != args.expected_size:
            raise RuntimeError(f"размер не совпал: получено {size}, ожидалось {args.expected_size}")
        digest = sha256_file(target)
        manifest.setdefault("schema_version", 1)
        manifest.setdefault("files", {})
        manifest["files"][filename] = {
            "size": size,
            "sha256": digest,
            "mega_id": parsed["id"],
            "integrity": "MEGA MAC verified by client; SHA-256 recorded",
        }
        _save_manifest(manifest_path, manifest)
        print(f"[mega] Готово: {filename}, {size} байт, SHA-256 {digest}")
        return 0
    except Exception as exc:  # noqa: BLE001 — never echo untrusted MEGA/library exception text
        if isinstance(exc, (RuntimeError, ValueError)):
            diagnostic = str(exc)
        else:
            diagnostic = type(exc).__name__
        # The workflow-command annotation is useful even when runner log storage is unavailable.
        print(f"::error title=MEGA download::{diagnostic}")
        print(f"[mega] Ошибка: {diagnostic}", file=sys.stderr)
        print("[mega] Проверьте формат ссылки, доступность файла и квоту MEGA; ключ не выводится.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
