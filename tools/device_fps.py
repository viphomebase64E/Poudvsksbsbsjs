#!/usr/bin/env python3
"""Gate a device log the way the acceptance rule is written.

The CI runner has no GPU and four software-emulated cores, so an absolute frame
rate measured there is a property of the runner, not of the port (measured across
runs 51665257779 / 51802905864 / 51815181211 of near-identical code: 5.3 .. 92.8 fps
and 3 .. 118 windows -- docs/run-logs/D48-ci-measurements.md).  The device is where
the rate has to be proven, and the device log already carries exactly that series:

    [frametime] t=5s 60.2 fps, mean 16.6 ms, worst 35.6 ms, 1 of 302 frames over 34 ms

This tool applies the acceptance rule to such a log:

  * at least --windows (default 10) [frametime] windows;
  * median AND last window at least --fps (default 30);
  * no `OOM ` print from the game (the UE3 allocator giving up);
  * no `[sys_memory] allocate(...) -> ENOMEM: window exhausted` (the runtime's side
    of the same failure, D48);
  * no `sys_process_exit` (the guest quit by itself -- what a crash looks like here);
  * report the EDAT layer state, because a refused/never-opened EDAT is the D21
    failure family and must not be confused with the D48 one.

Device logs are dumped through Android's log pipeline and contain NULs, so the
input is read as bytes and split the way `strings` would.

Usage:
    python3 tools/device_fps.py docs/run-logs/last_run_err-7.txt
    python3 tools/device_fps.py out.log err.log --json-out device-fps.json
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

FRAME_RE = re.compile(r"\[frametime\]\s+t=\d+s\s+([0-9][0-9.]*)\s*fps")
OOM_RE = re.compile(r"OOM\s+\d+")
ENOMEM_RE = re.compile(r"ENOMEM: window exhausted")
RESERVE_RE = re.compile(r"RESERVATION window")
EXIT_RE = re.compile(r"sys_process_exit\(code=(-?\d+)\)")
EDAT_REFUSE_RE = re.compile(r"\[edat\].*(refus|REFUS|wrong key|block hash mismatch)", re.I)
EDAT_OK_RE = re.compile(r"\[edat\].*decrypted\s+\d+\s+bytes|\[edat\].*klicensee #\d+ registered")
FRAMES_IN_WINDOW_RE = re.compile(r"of (\d+) frames over \d+ ms")


def read_lines(paths: list[Path]) -> list[str]:
    lines: list[str] = []
    for path in paths:
        data = path.read_bytes()
        for chunk in data.replace(b"\x00", b"\n").split(b"\n"):
            try:
                lines.append(chunk.decode("utf-8", "replace").strip())
            except UnicodeDecodeError:          # pragma: no cover - replace above
                continue
    return lines


def analyze(paths: list[Path]) -> dict:
    lines = read_lines(paths)
    fps = [float(m.group(1)) for line in lines if (m := FRAME_RE.search(line))]
    per_window_frames = [int(m.group(1)) for line in lines if (m := FRAMES_IN_WINDOW_RE.search(line))]
    exits = [int(m.group(1)) for line in lines if (m := EXIT_RE.search(line))]
    return {
        "log_lines": len(lines),
        "windows": len(fps),
        "fps": fps,
        "median": statistics.median(fps) if fps else None,
        "last": fps[-1] if fps else None,
        "best": max(fps) if fps else None,
        "frames_sampled": sum(per_window_frames),
        "oom": sum(1 for line in lines if OOM_RE.search(line)),
        "enomem": sum(1 for line in lines if ENOMEM_RE.search(line)),
        "reservation": sum(1 for line in lines if RESERVE_RE.search(line)),
        "process_exit": exits,
        "edat_refused": sum(1 for line in lines if EDAT_REFUSE_RE.search(line)),
        "edat_ok": sum(1 for line in lines if EDAT_OK_RE.search(line)),
        "rif_key_loaded": sum(1 for line in lines if "RIF key loaded" in line),
        "drm_checks": sum(1 for line in lines if "DRM availability check" in line),
        "segv": sum(1 for line in lines if "SIGSEGV" in line or "Segmentation fault" in line),
        "asserts": sum(1 for line in lines if re.search(r"Assertion .* failed", line)),
    }


def verdict(report: dict, need_windows: int, need_fps: float) -> list[str]:
    problems: list[str] = []
    if report["windows"] < need_windows:
        problems.append(f"only {report['windows']} [frametime] windows (needs >= {need_windows})")
    if report["oom"]:
        problems.append(f"the game printed OOM {report['oom']} time(s) -- its allocator gave up (D48)")
    if report["enomem"]:
        problems.append(f"sys_memory refused {report['enomem']} allocation(s) with ENOMEM")
    if report["process_exit"]:
        problems.append(f"the guest exited by itself: sys_process_exit(code={report['process_exit'][0]})")
    if report["edat_refused"]:
        problems.append(f"the EDAT layer refused {report['edat_refused']} file(s) (check the .rap -> RIF key)")
    if report["segv"]:
        problems.append(f"SIGSEGV seen {report['segv']} time(s)")
    if report["asserts"]:
        problems.append(f"assertion failures seen {report['asserts']} time(s)")
    if report["median"] is not None and report["median"] < need_fps:
        problems.append(f"median {report['median']:.1f} fps over {report['windows']} windows "
                        f"-- acceptance needs >= {need_fps:g}")
    if report["last"] is not None and report["last"] < need_fps:
        problems.append(f"last window {report['last']:.1f} fps -- the rate is not sustained")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply the >=30 fps acceptance rule to a device log")
    parser.add_argument("log", nargs="+", type=Path, help="device log file(s) (stdout and/or stderr)")
    parser.add_argument("--windows", type=int, default=10, help="minimum [frametime] windows")
    parser.add_argument("--fps", type=float, default=30.0, help="minimum median AND last fps")
    parser.add_argument("--json-out", type=Path, default=None, help="write the report as JSON")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    missing = [str(p) for p in args.log if not p.is_file()]
    if missing:
        print(f"device_fps: no such file: {', '.join(missing)}", file=sys.stderr)
        return 2

    report = analyze(args.log)
    problems = verdict(report, args.windows, args.fps)
    if args.json_out:
        args.json_out.write_text(json.dumps({**report, "problems": problems}, indent=2) + "\n",
                                 encoding="utf-8")
    if not args.quiet:
        series = ",".join(f"{v:g}" for v in report["fps"][:40])
        print(f"device_fps windows={report['windows']} median={report['median']} "
              f"last={report['last']} best={report['best']} frames={report['frames_sampled']} "
              f"log_lines={report['log_lines']}")
        print(f"device_fps fatal oom={report['oom']} enomem={report['enomem']} "
              f"reservation={report['reservation']} exit={report['process_exit'][:3]} "
              f"segv={report['segv']} asserts={report['asserts']}")
        print(f"device_fps edat rifkey_loaded={report['rif_key_loaded']} "
              f"drm_checks={report['drm_checks']} decrypted={report['edat_ok']} "
              f"refused={report['edat_refused']}")
        print(f"device_fps series=[{series}]")
        for problem in problems:
            print(f"device_fps PROBLEM: {problem}")
        print("device_fps: " + ("PASS -- sustained rate, no fatal signature"
                                if not problems else "FAIL"))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
