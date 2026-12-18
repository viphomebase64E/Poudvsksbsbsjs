#!/usr/bin/env python3
"""Dump the SPURS task reader code regions of the lifted SPU images.

Run #10 (D34) proved the wake chain reaches the Contrast shader-cache task
(image 418550864) and that the task still never consumes the queue element:
its round is [POLL link=0x032D4 -> WAIT_SIGNAL link=0x09580] and the work
body in between finds nothing. Every producer-side guess (W1, presence bytes,
object+0x30 event words) has now been delivered and ignored, so the reader's
own contract must be read from its code instead of inferred.

This tool prints the disassembly around the syscall call sites the device
logs name (the link addresses), so the queue-pop decision is visible without
a device run. The full SPU ELFs travel alongside as a CI artifact; anything
not in the printed window can be disassembled offline with
deps/ps3recomp/tools/spu_disasm.py.

Usage:
    python tools/spu_reader_dump.py --recompiled <recompiled dir> [--sys-links 0x32D4,0x9580]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def _disasm(disasm_tool: Path, elf: Path, start: int, length: int) -> str:
    try:
        out = subprocess.run(
            [sys.executable, str(disasm_tool), str(elf),
             "--offset", hex(start), "--length", hex(length)],
            capture_output=True, text=True, timeout=120,
        )
    except Exception as exc:  # noqa: BLE001 - diagnostics must not die
        return f"[disasm failed: {exc}]"
    if out.returncode != 0:
        return f"[disasm exit {out.returncode}: {out.stderr.strip()[:200]}]"
    return out.stdout


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recompiled", required=True, type=Path,
                        help="the recompile_game.py output root (contains spu/ and modules/)")
    parser.add_argument("--sys-links", default="0x32D4,0x9580",
                        help="comma-separated syscall link addresses to dump around")
    parser.add_argument("--window", type=lambda v: int(v, 0), default=0x160,
                        help="bytes to dump on each side of a link address")
    parser.add_argument("--ps3recomp", type=Path, default=Path("deps/ps3recomp"),
                        help="ps3recomp checkout holding tools/spu_disasm.py")
    args = parser.parse_args()

    disasm_tool = args.ps3recomp / "tools" / "spu_disasm.py"
    if not disasm_tool.is_file():
        print(f"::error::spu_disasm.py not found at {disasm_tool}")
        return 2

    inventory_path = args.recompiled / "spu" / "inventory.json"
    programs = []
    if inventory_path.is_file():
        try:
            inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
            programs = inventory.get("programs") or []
        except Exception as exc:  # noqa: BLE001
            print(f"::warning::inventory.json unreadable: {exc}")

    elfs = sorted((args.recompiled / "modules").glob("*/source/*.elf"))
    if not elfs:
        elfs = sorted((args.recompiled / "spu").glob("**/*.elf"))
    if not elfs:
        print("::error::no SPU ELFs found under the recompiled dir")
        return 2

    print(f"== spu_reader_dump: {len(elfs)} SPU ELF(s), {len(programs)} inventory program(s)")
    for program in programs[:16]:
        if isinstance(program, dict):
            keep = {k: program.get(k) for k in
                    ("image_id", "id", "name", "entry", "ls_size", "size", "source")
                    if program.get(k) is not None}
            print(f"-- inventory: {keep}")

    links = [int(x, 0) for x in args.sys_links.split(",") if x.strip()]
    window = args.window

    report: list[str] = []
    for elf in elfs:
        size = elf.stat().st_size
        head = f"\n== ELF {elf} ({size} bytes)"
        print(head)
        report.append(head)
        for link in links:
            start = max(0, link - window)
            length = 2 * window
            block = (f"\n---- disassembly around link 0x{link:X} "
                     f"(LS 0x{start:X}..0x{start + length:X}) ----")
            print(block)
            report.append(block)
            text = _disasm(disasm_tool, elf, start, length)
            text = text if text.strip() else "[empty]"
            print(text)
            report.append(text)

    # GitHub job logs redirect to blob storage (unreachable from some
    # sandboxes), but workflow annotations come back through the API -- so the
    # report is also emitted as chunked ::notice annotations (each < 4 KB),
    # and written to the step summary (rendered on the run page).
    blob = "\n".join(report)
    summary_path = __import__("os").environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write("\n## SPU reader dump (D35)\n\n```\n" + blob + "\n```\n")
    chunk = 3000
    parts = [blob[i:i + chunk] for i in range(0, len(blob), chunk)] or ["[empty]"]

    def _esc(s: str) -> str:
        return (s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"))

    for i, part in enumerate(parts, 1):
        print(f"::notice title=spu-reader dump {i}/{len(parts)}::{_esc(part)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
