#!/usr/bin/env python3
"""Name the guest threads in a device log: who exists, who is parked, on what.

The runtime prints three separate things that only make sense together, and a
black screen is answered from them:

  [SYS] sys_ppu_thread_create tid=6 name="fios mediathread 2" entry=0x00FB26F8
  [waitprof] parked: tid  6 fios mediathread 2  in sys_lwcond_wait  guest PC 008BA0B0
  [GSTACK:hle#0 tid=6 nid=0x2A6D9D51] chain: func_008AD00C+0xF8 func_008B93FC+0x30

The `nid=` in the stack dump is the HLE call the thread is INSIDE, and
tools/hle_nid_symbols.py turns it back into a name by hash preimage -- so this
resolves the park site without symbols from the title.  last_run_err-12.txt read
this way: the title runs ten threads, `FlipPump` keeps flipping at 30 fps, and
nothing is waiting to draw -- which is why the FIFO carried no SET_BEGIN_END
(docs/black-screen.md).

    python3 tools/guest_threads.py docs/run-logs/last_run_err-12.txt
    python3 tools/guest_threads.py docs/run-logs/last_run_err-*.txt --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hle_nid_symbols import load_hle_symbol_candidates  # noqa: E402

THREAD_CREATE_RE = re.compile(
    r"sys_ppu_thread_create tid=(?P<tid>\d+) name=\"(?P<name>[^\"]*)\""
    r"(?: entry=(?P<entry>0x[0-9A-Fa-f]+))?(?: arg=(?P<arg>0x[0-9A-Fa-f]+))?")
PARKED_RE = re.compile(
    r"\[waitprof\] parked: tid\s+(?P<tid>\d+)\s+(?P<name>.*?)\s+in\s+(?P<func>\S+)"
    r"\s+guest PC (?P<pc>[0-9A-Fa-f]+)")
GSTACK_RE = re.compile(
    r"\[GSTACK:(?P<tag>[^\]]*)\] chain: (?P<chain>.*)")
TID_RE = re.compile(r"tid=(?P<tid>\d+)")
NID_RE = re.compile(r"nid=(?P<nid>0x[0-9A-Fa-f]{8})")
CALLS_RE = re.compile(
    r"\[waitprof\] calls: tid\s+(?P<tid>\d+)\s+(?P<name>.*?)\s+(?P<func>sys_\w+|cell\w+)\s+"
    r"site (?P<site>[0-9A-F]+)\s+(?P<rate>\d+) calls/s\s+(?P<avg>[\d.]+) us")


def read_lines(paths: list[Path]) -> list[str]:
    """Device logs are captured with NULs between records; split on both."""
    lines: list[str] = []
    for path in paths:
        for chunk in path.read_bytes().replace(b"\x00", b"\n").split(b"\n"):
            text = chunk.decode("utf-8", "replace").strip()
            if text:
                lines.append(text)
    return lines


def nid_index() -> dict[str, set[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for (_library, nid), row in load_hle_symbol_candidates().items():
        # NOT .lstrip("0X") -- that eats a leading zero of a real hex NID.
        out[nid.removeprefix("0x").removeprefix("0X").upper()].add(row["symbol"])
    return out


def census(lines: list[str]) -> dict:
    names: dict[int, str] = {}
    entry: dict[int, str] = {}
    for line in lines:
        m = THREAD_CREATE_RE.search(line)
        if m:
            tid = int(m.group("tid"))
            names[tid] = m.group("name")
            if m.group("entry"):
                entry[tid] = m.group("entry")
    parked: dict[int, Counter] = defaultdict(Counter)
    for line in lines:
        m = PARKED_RE.search(line)
        if m:
            tid = int(m.group("tid"))
            names.setdefault(tid, m.group("name").strip())
            parked[tid][(m.group("func"), m.group("pc"))] += 1
    stacks: dict[int, Counter] = defaultdict(Counter)
    nids: set[str] = set()
    for line in lines:
        g = GSTACK_RE.match(line)
        if not g:
            continue
        t, n = TID_RE.search(g.group("tag")), NID_RE.search(g.group("tag"))
        if not t:
            continue                      # host-side dump with no guest tid
        tid = int(t.group("tid"))
        nid = n.group("nid")[2:].upper() if n else ""
        if nid:
            nids.add(nid)
        stacks[tid][(nid, g.group("chain").strip())] += 1
    busy: dict[int, list] = defaultdict(list)
    for line in lines:
        m = CALLS_RE.search(line)
        if m:
            busy[int(m.group("tid"))].append(
                (m.group("func"), int(m.group("rate")), float(m.group("avg"))))
    idx = nid_index()
    return {
        "threads": {
            tid: {
                "name": names.get(tid, f"tid{tid}"),
                "entry": entry.get(tid),
                "parked": [{"func": f, "guest_pc": pc, "seen": c}
                           for (f, pc), c in parked.get(tid, Counter()).most_common()],
                "in_hle": [{"nid": nid,
                            "symbol": "/".join(sorted(idx.get(nid, []))) or None,
                            "chain": chain, "seen": c}
                           for (nid, chain), c in stacks.get(tid, Counter()).most_common()],
                "calls_per_s": busy.get(tid, []),
            }
            for tid in sorted(set(names) | set(parked) | set(stacks) | set(busy))
        },
        "unresolved_nids": sorted(n for n in nids if n not in idx),
    }


def report(logs: list[Path]) -> dict:
    return census(read_lines(logs))


def print_table(result: dict) -> None:
    print(f"{'tid':>4}  {'thread':24s} {'parked in':26s} {'inside HLE call':30s} seen")
    for tid, info in result["threads"].items():
        park = info["parked"][0]["func"] if info["parked"] else "-"
        seen = info["parked"][0]["seen"] if info["parked"] else 0
        in_hle = ""
        for h in info["in_hle"]:
            in_hle = h["symbol"] or f"nid=0x{h['nid']}"
            seen = seen or h["seen"]
            break
        print(f"{tid:>4}  {info['name'][:24]:24s} {park[:26]:26s} {in_hle[:30]:30s} {seen}")
    busy = [f"tid{t}({info['calls_per_s'][0][0]} {info['calls_per_s'][0][1]}/s)"
            for t, info in result["threads"].items()
            if info["calls_per_s"] and not (info["parked"] or info["in_hle"])]
    if busy:
        print("busy (not parked, working): " + " ".join(busy[:8]))
    if result["unresolved_nids"]:
        print("unresolved nids: " + " ".join("0x" + n for n in result["unresolved_nids"]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("logs", nargs="+", type=Path)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    result = report(args.logs)
    if args.json:
        print(json.dumps(result, indent=1, ensure_ascii=False))
    else:
        print_table(result)
    return 0 if result["threads"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
