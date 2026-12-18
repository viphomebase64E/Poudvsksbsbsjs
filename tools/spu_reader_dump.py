#!/usr/bin/env python3
"""Dump the SPURS task reader code regions of the lifted SPU images.

Run #10 (D34) proved the wake chain reaches the Contrast shader-cache task
and the task still never consumes the queue element: its round is
[POLL link=0x032D4 -> WAIT_SIGNAL link=0x09580] and the work body in between
finds nothing. Every producer-side guess (W1, presence bytes, object+0x30
event words) has been delivered and ignored, so the reader's own contract is
read from its code here instead of inferred.

Job logs redirect to blob storage (unreachable from some sandboxes), so the
report is emitted as chunked workflow annotations (readable through the
checks API) and as the step summary.

The SPU images live at <recompiled>/spu/<image>/image.elf with their function
bounds in functions.json (build_spu_workloads/spu_program_pipeline). The dump
covers, for every link address the device logs name: the enclosing function
(bounded) and a window around the link itself.

Usage:
    python tools/spu_reader_dump.py --recompiled <dir> [--sys-links 0x32D4,0x9580]
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
from pathlib import Path


def _elf_load_segments(elf: Path) -> list[tuple[int, int, int]]:
    """Return (file_offset, vaddr, size) of PT_LOAD segments of an ELF32."""
    data = elf.read_bytes()
    if data[:4] != b"\x7fELF":
        return []
    be = data[5] == 2  # ELFDATA2MSB
    end = ">" if be else "<"
    e_phoff, = struct.unpack_from(end + "I", data, 0x1C)
    e_phentsize, e_phnum = struct.unpack_from(end + "HH", data, 0x2A)
    segs = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, p_offset, p_vaddr, _p_paddr, p_filesz, p_memsz = \
            struct.unpack_from(end + "IIIIII", data, off)
        if p_type == 1:  # PT_LOAD
            segs.append((p_offset, p_vaddr, max(p_filesz, p_memsz)))
    return segs


def _ls_to_file_offset(segs: list[tuple[int, int, int]], addr: int) -> int | None:
    for file_off, vaddr, size in segs:
        if vaddr <= addr < vaddr + size:
            return file_off + (addr - vaddr)
    return None


def _disasm(disasm_tool: Path, image: Path, start_ls: int, length: int,
            segs: list[tuple[int, int, int]]) -> str:
    file_off = _ls_to_file_offset(segs, start_ls)
    if file_off is None:
        return f"[LS 0x{start_ls:X} not inside any PT_LOAD]"
    try:
        out = subprocess.run(
            [sys.executable, str(disasm_tool), str(image),
             "--offset", hex(file_off), "--base", hex(start_ls),
             "--length", hex(length)],
            capture_output=True, text=True, timeout=120,
        )
    except Exception as exc:  # noqa: BLE001 - diagnostics must not die
        return f"[disasm failed: {exc}]"
    if out.returncode != 0:
        return f"[disasm exit {out.returncode}: {out.stderr.strip()[:200]}]"
    return out.stdout


def _disasm_json(disasm_tool: Path, image: Path, start_ls: int, length: int,
                 segs: list[tuple[int, int, int]]) -> list[dict]:
    file_off = _ls_to_file_offset(segs, start_ls)
    if file_off is None:
        return []
    try:
        out = subprocess.run(
            [sys.executable, str(disasm_tool), str(image),
             "--offset", hex(file_off), "--base", hex(start_ls),
             "--length", hex(length), "--json"],
            capture_output=True, text=True, timeout=300,
        )
        return json.loads(out.stdout) if out.returncode == 0 else []
    except Exception:  # noqa: BLE001
        return []


def _elf_entry(elf: Path) -> int:
    data = elf.read_bytes()[:0x20]
    if data[:4] != b"\x7fELF":
        return 0
    end = ">" if data[5] == 2 else "<"
    (entry,) = struct.unpack_from(end + "I", data, 0x18)
    return entry


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recompiled", required=True, type=Path)
    parser.add_argument("--sys-links", default="0x32D4,0x9580")
    parser.add_argument("--window", type=lambda v: int(v, 0), default=0x80)
    parser.add_argument("--fn-cap", type=lambda v: int(v, 0), default=0x400,
                        help="max bytes of a function to dump")
    parser.add_argument("--ps3recomp", type=Path, default=Path("deps/ps3recomp"))
    parser.add_argument("--regions", default="",
                        help="extra LS windows to dump: START:LEN[,...]")
    parser.add_argument("--find-calls", default="",
                        help="branch targets to hunt for; the enclosing +-0x60 "
                             "window of every call site is dumped")
    parser.add_argument("--image-filter", default="",
                        help="only process images whose dir contains this substring")
    parser.add_argument("--entry-window", type=lambda v: int(v, 0), default=0,
                        help="also dump N bytes from the ELF entry point")
    args = parser.parse_args()

    disasm_tool = args.ps3recomp / "tools" / "spu_disasm.py"
    if not disasm_tool.is_file():
        print(f"::error::spu_disasm.py not found at {disasm_tool}")
        return 2

    images = sorted((args.recompiled / "spu").glob("*/image.elf"))
    if not images:
        images = sorted((args.recompiled / "modules").glob("*/source/*.elf"))
    if args.image_filter:
        images = [i for i in images if args.image_filter in i.parent.name]
    if not images:
        print("::error::no SPU images found")
        return 2

    links = [int(x, 0) for x in args.sys_links.split(",") if x.strip()]
    report: list[str] = [f"== {len(images)} SPU image(s); links = "
                         + ", ".join(hex(x) for x in links)]

    for image in images:
        image_dir = image.parent
        functions: list[dict] = []
        fn_file = image_dir / "functions.json"
        if fn_file.is_file():
            try:
                functions = json.loads(fn_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                functions = []
        segs = _elf_load_segments(image)
        report.append(f"\n== {image_dir.name}: {image.name} "
                      f"({image.stat().st_size} bytes), {len(functions)} fn(s), "
                      f"{len(segs)} PT_LOAD")
        if not segs:
            report.append("[no PT_LOAD segments]")
            continue

        hit = [l for l in links
               if any(int(f.get("start", 0)) <= l < int(f.get("end", 0))
                      for f in functions)]
        if not hit:
            report.append("[none of the link addresses live in this image]")
            continue

        for link in links:
            enc = [f for f in functions
                   if int(f.get("start", 0)) <= link < int(f.get("end", 0))]
            for fn in enc:
                start = int(fn["start"])
                end = min(int(fn["end"]), start + args.fn_cap)
                block = (f"\n---- fn 0x{start:X}..0x{end:X} "
                         f"(contains link 0x{link:X}) ----")
                report.append(block)
                report.append(_disasm(disasm_tool, image, start, end - start, segs))
            if not enc:
                start = max(0, link - args.window)
                block = (f"\n---- window around link 0x{link:X} "
                         f"(LS 0x{start:X}..0x{link + args.window:X}, no fn bound) ----")
                report.append(block)
                report.append(_disasm(disasm_tool, image, start,
                                      2 * args.window, segs))

    extra_regions = []
    for part in (args.regions or "").split(","):
        part = part.strip()
        if not part:
            continue
        start_s, _, len_s = part.partition(":")
        extra_regions.append((int(start_s, 0), int(len_s or "0x100", 0)))

    find_targets = {int(x, 0) for x in (args.find_calls or "").split(",") if x.strip()}

    for image in images:
        segs = _elf_load_segments(image)
        if not segs:
            continue
        functions = []
        fn_file = image.parent / "functions.json"
        if fn_file.is_file():
            try:
                functions = json.loads(fn_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                functions = []
        if args.entry_window:
            entry = _elf_entry(image)
            start = max(0, entry - 0x20)
            report.append(f"\n== {image.name}: ELF entry 0x{entry:X}")
            report.append(f"\n---- entry window LS 0x{start:X}.."
                          f"0x{entry + args.entry_window:X} ----")
            report.append(_disasm(disasm_tool, image, start,
                                  args.entry_window + 0x20, segs))
        if extra_regions:
            report.append(f"\n== {image.name}: explicit regions")
            for start, length in extra_regions:
                block = f"\n---- region LS 0x{start:X}..0x{start + length:X} ----"
                report.append(block)
                report.append(_disasm(disasm_tool, image, start, length, segs))
        if find_targets:
            code_start = segs[0][1]
            code_len = sum(s[2] for s in segs)
            raw = _disasm_json(disasm_tool, image, code_start, code_len, segs)
            sites = []
            for insn in raw:
                mn = insn.get("mnemonic", "")
                if not mn.startswith("br"):
                    continue
                for tok in insn.get("operands", "").replace(",", " ").split():
                    if tok.startswith("0x"):
                        try:
                            target = int(tok, 16)
                        except ValueError:
                            continue
                        if target in find_targets:
                            sites.append((int(insn["addr"], 16), target))
            report.append(f"\n== {image.name}: {len(sites)} call site(s) to "
                          + ", ".join(hex(t) for t in sorted(find_targets)))
            for site, target in sites:
                fn = [f for f in functions
                      if int(f.get("start", 0)) <= site < int(f.get("end", 0))]
                start = int(fn[0]["start"]) if fn else max(0, site - 0x60)
                end = min(int(fn[0]["end"]), start + args.fn_cap) if fn \
                    else site + 0x60
                if end <= start:
                    continue
                block = (f"\n---- call 0x{site:X} -> 0x{target:X} "
                         f"(LS 0x{start:X}..0x{end:X}) ----")
                report.append(block)
                report.append(_disasm(disasm_tool, image, start, end - start, segs))

    blob = "\n".join(report)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write("\n## SPU reader dump (D35)\n\n```\n" + blob + "\n```\n")
    chunk = 3000
    parts = [blob[i:i + chunk] for i in range(0, len(blob), chunk)] or ["[empty]"]

    def _esc(s: str) -> str:
        return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")

    for i, part in enumerate(parts, 1):
        print(f"::notice title=spu-reader dump {i}/{len(parts)}::{_esc(part)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
