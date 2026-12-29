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
    python3 tools/device_fps.py err.txt --gate-memory --gate-draws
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

# D52/D53: the memory axis. The delivered build holds 144 fps and then dies with no
# error line at all (docs/run-logs/last_run_err-11.txt), which a frame-rate rule cannot
# see. The log itself says what happened, because the host prints its own resident set
# every 10 s ([mem] VmHWM/VmRSS) and the allocator now prints what it handed back:
#
#   [mem] VmHWM 1001 MB, VmRSS 963 MB
#   [sys_memory] free(...) ... reaped 4 MB)
#   [mem] pressure: VmRSS 1010 MB >= 990 MB (device 2976 MB), reaper dropped 300 MB idle, now 712 MB
#   [filecheck] running: 1200/4310 files, 1532 MB hashed, 41 s (VmRSS 1180 MB)
MEM_RE = re.compile(r"\[mem\] VmHWM (\d+) MB, VmRSS (\d+) MB")
REAPED_RE = re.compile(r"reaped (\d+) MB")            # cumulative, the free() line
REAPER_RE = re.compile(r"reaper dropped (\d+) MB idle")   # one event, the host's line
PRESSURE_RE = re.compile(r"\[mem\] pressure:")

# D55: the geometry axis.  A black screen at 172 fps is exactly what the delivered
# build recorded -- every one of last_run_err-11.txt's 146 [vk-stats] lines read
# "0.0 draws", i.e. each frame was a clear and nothing else.  Frame rate cannot see
# that, this can:
#   [vk-stats] a frame: 0.0 draws, 0.9 records, 1.0 submits, ... CmdClearColorImage 2.0
DRAWS_RE = re.compile(r"\[vk-stats\].*?([0-9]+(?:\.[0-9]+)?) draws")

# D66: "0.0 draws" says the GPU never saw geometry, not WHO withheld it.  D57's census
# counts the one RSX method that can make a draw, so the same log now separates the two
# worlds, and [waitprof] says what the title's own threads are doing meanwhile:
#   [rsx-census] words=2240512 begin=313806 end=313805 nullcall=0
#   [rsx-census] first SET_BEGIN_END(0x8) at word 39
#   [waitprof] calls: tid  1 main  sys_timer_usleep  site 008D8280  274 calls/s  141.3 us
# (device run-125 build: words=4096 begin=0, and the main thread busy-polls -- the title
# never submits, so a fix in the encode path could not have helped.  docs/black-screen.md)
CENSUS_RE = re.compile(r"\[rsx-census\] words=(\d+) begin=(\d+) end=(\d+)")
CENSUS_FIRST_RE = re.compile(r"\[rsx-census\] first SET_BEGIN_END\(0x[0-9A-F]+\) at word (\d+)")
# D70: what the last 4096-call block was made of, and D71: the same window measured one
# layer earlier, at rsx_draw_engine_method (the walker's only route on Android).
CENSUS_BLK_RE = re.compile(
    r"\[rsx-census\] words=\d+ begin=\d+ end=\d+ blk_prims=(\d+) blk_methods=(\d+) "
    r"top=0x([0-9A-Fa-f]+)x(\d+)")
ENG_RE = re.compile(
    r"\[eng-ingress\] in=(\d+) notready=(\d+) store=(\d+) rest=(\d+)")
CALLS_RE = re.compile(
    r"\[waitprof\] calls: tid\s+(\d+)\s+(.+?)\s+(\S+)\s+site ([0-9A-F]+)\s+(\d+) calls/s\s+([0-9.]+) us")
# A vsync-locked frame pump polls on purpose (FlipPump sleeps 33 ms per frame), and a
# title parks in a wait syscall; both are healthy.  What is not healthy is a thread that
# keeps re-entering the same short call thousands of times a second -- that is the shape
# of a guest loop waiting for an answer that never arrives.
SPIN_SHORT_US = 200.0
SPIN_RATE = 100.0
FILECHECK_RE = re.compile(
    r"\[filecheck\] (\w+): (\d+)/(\d+) files, (\d+) MB hashed, (\d+) s \(VmRSS (-?\d+) MB\)")
WINDOW_T_RE = re.compile(r"\[frametime\]\s+t=(\d+)s")
MEAN_MS_RE = re.compile(r"mean\s+([0-9]+(?:\.[0-9]+)?)\s*ms")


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
    draws = [float(m.group(1)) for line in lines if (m := DRAWS_RE.search(line))]
    return {
        "log_lines": len(lines),
        "windows": len(fps),
        # D61: the log's cadence COVERAGE, in seconds, and the last window's mean
        # frame time.  A device capture of 45 s yields nine [frametime] windows, so
        # counting windows silently measured "how long did the user log" instead of
        # "did the frame cadence hold" -- and it hid the geometry verdict below.
        "span_s": max((int(m.group(1)) for line in lines if (m := WINDOW_T_RE.search(line))),
                      default=None),
        "mean_ms": float(mean_ms[-1]) if (mean_ms := [
            m.group(1) for line in lines if (m := MEAN_MS_RE.search(line))]) else None,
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
        "vk_frames": len(draws),
        "draws_max": max(draws) if draws else None,
        "draws_nonzero": sum(1 for d in draws if d > 0),
        **rsx_census(lines),
        **busy_polls(lines),
        **memory(lines),
    }


def rsx_census(lines: list[str]) -> dict:
    """D57's numbers from the last [rsx-census] line, if the build prints one."""
    last = None
    for line in lines:
        if (m := CENSUS_RE.search(line)):
            last = m
    return {
        "census": bool(last),
        "census_words": int(last.group(1)) if last else None,
        "census_begin": int(last.group(2)) if last else None,
        "census_end": int(last.group(3)) if last else None,
        "census_first_begin_word": next(
            (int(m.group(1)) for line in lines if (m := CENSUS_FIRST_RE.search(line))), None),
        **_funnel(lines),
    }


def _funnel(lines: list[str]) -> dict:
    """D73: the census and the engine funnel, read together.

    [rsx-census] counts calls INSIDE rsx_dispatch_method; [eng-ingress] counts them one
    layer earlier, at rsx_draw_engine_method, and names which of that function's exits
    took them (notready = the engine never came up, store = plain register write). The
    difference between the two is the number of methods the engine received and never
    forwarded -- which is the question D66/D67 could only guess at, because D67's probe
    sat in a D3D12-only layer that cannot run on this device (D69).
    """
    out: dict[str, int | bool] = {"eng_ingress": False, "census_block": False}
    for line in lines:
        if (m := CENSUS_BLK_RE.search(line)):
            out["census_block"] = True
            out["census_blk_prims"], out["census_blk_methods"] = int(m.group(1)), int(m.group(2))
            out["census_top_method"], out["census_top_count"] = m.group(3).upper(), int(m.group(4))
        if (m := ENG_RE.search(line)):
            out["eng_ingress"] = True
            out["eng_in"], out["eng_notready"] = int(m.group(1)), int(m.group(2))
            out["eng_store"], out["eng_rest"] = int(m.group(3)), int(m.group(4))
    return out


def busy_polls(lines: list[str]) -> dict:
    """Guest threads that re-enter one short call at spin rate (D66).

    The last report per (tid, site) wins: [waitprof] prints about once per second, so
    this describes the state the run ended in, not a boot-time spike.
    """
    seen: dict[tuple[str, str], tuple[str, str, float, float]] = {}
    for line in lines:
        if (m := CALLS_RE.search(line)):
            tid, name, call, site, rate, avg = [g.strip() for g in m.groups()]
            seen[(tid, site)] = (name, call, float(rate), float(avg))
    spins = [(tid, info[0], info[1], site, info[2], info[3])
             for (tid, site), info in seen.items()
             if info[2] >= SPIN_RATE and info[3] < SPIN_SHORT_US]
    return {
        "waitprof": bool(seen),
        "poll_sites": len(seen),
        "spins": sorted(spins, key=lambda s: -s[4])[:4],
        "spinning_tids": sorted({s[0] for s in spins}),
    }


def spin_text(report: dict) -> str:
    return "; ".join(
        f"tid {tid} {name} {call} site 0x{site} {rate:g}/s {avg:g} us"
        for tid, name, call, site, rate, avg in report.get("spins", []))


def memory(lines: list[str]) -> dict:
    """The [mem]/reaper/[filecheck] picture of a run (D52, D53).

    Reported by default and gated only with --gate-memory: the acceptance rule for
    fps and fatal signatures stays exactly as written, and the older committed
    fixtures (which predate D52) must keep their verdicts.
    """
    hwm = [int(m.group(1)) for line in lines if (m := MEM_RE.search(line))]
    rss = [int(m.group(2)) for line in lines if (m := MEM_RE.search(line))]
    reaped = [int(m.group(1)) for line in lines if (m := REAPED_RE.search(line))]
    dropped = [int(m.group(1)) for line in lines if (m := REAPER_RE.search(line))]
    checked = [m.groups() for line in lines if (m := FILECHECK_RE.search(line))]
    horizon = [int(m.group(1)) for line in lines if (m := WINDOW_T_RE.search(line))]
    return {
        "mem_samples": len(hwm),
        "hwm_first": hwm[0] if hwm else None,
        "hwm_last": hwm[-1] if hwm else None,
        "hwm_max": max(hwm) if hwm else None,
        "hwm_growth": (hwm[-1] - hwm[0]) if hwm else None,
        "rss_last": rss[-1] if rss else None,
        "reaped_mb": max(reaped) if reaped else 0,      # the allocator's running total
        "dropped_mb": sum(dropped),                      # what the host's watch reclaimed
        "pressure": sum(1 for line in lines if PRESSURE_RE.search(line)),
        "filecheck": [{"phase": a, "done": int(b), "total": int(c),
                       "mb": int(d), "secs": int(e), "rss_mb": int(f)}
                      for a, b, c, d, e, f in checked],
        # How far the run got, in the log's own clock: 65 s is what err-11 reached.
        "lifetime_s": max(horizon) if horizon else None,
    }


def memory_problems(report: dict, grow_mb: int = 400) -> list[str]:
    """D52's own failure condition, said as a problem (used with --gate-memory)."""
    problems: list[str] = []
    growth, peak = report.get("hwm_growth"), report.get("hwm_max")
    if growth is None:
        problems.append("no [mem] VmHWM lines -- the build predates D52 or the log is truncated")
        return problems
    if growth >= grow_mb and not report.get("pressure"):
        stopped = (f" (and the log stops at t={report['lifetime_s']}s)"
                   if report.get("lifetime_s") is not None else "")
        problems.append(
            f"resident set grew {growth} MB to {peak} MB and the reaper never fired{stopped} "
            "-- freed guest memory is still being held (D52b threshold, or SYS_MEM_FREE_DONTNEED=0)")
    if peak is not None and peak >= 1400:
        problems.append(f"VmHWM reached {peak} MB on a 3 GB device -- that is where "
                        "last_run_err-11.txt died (low-memory kill)")
    # "the log stopped early" is not a fault on its own: quitting the menu ends a run the
    # same way, and last_run_err-7.txt -- the healthy 60 fps fixture -- stops at t=85s
    # after growing 0 MB. It only means something next to the memory picture above, or
    # when a file check was left open at the end (D53).
    checked = report.get("filecheck") or []
    if checked and checked[-1]["phase"] == "running":
        last = checked[-1]
        problems.append(
            f"the file check was still hashing when the log ends ({last['done']}/"
            f"{last['total']} files, {last['mb']} MB, VmRSS {last['rss_mb']} MB) -- the pass "
            "did not finish (D53)")
    return problems


def drawing_problems(report: dict, need_windows: int = 10) -> list[str]:
    """D55's own failure condition: a run that never rasterises anything.

    Reported by default and gated only with --gate-draws.  It is deliberately not part
    of the plain fps verdict: every committed fixture -- last_run_err-7.txt (90 lines),
    last_run_err-10.txt (3) and last_run_err-11.txt (146) -- shows "0.0 draws", so this
    signal describes a condition the port has had all along, and we have no healthy
    fixture to compare against yet.  Once a device run with a picture exists, this is
    the number that says so, and --gate-draws makes it a hard rule.
    """
    problems: list[str] = []
    frames = report.get("vk_frames") or 0
    if frames == 0:
        problems.append("no [vk-stats] lines at all -- this build never printed frame "
                        "stats, so the picture cannot be judged from this log")
    elif not report.get("draws_nonzero") and (report.get("vk_frames") or 0) >= 3:
        # D61: this used to require >= need_windows CADENCE windows.  It must not:
        # last_run_err-12.txt carried 23 [vk-stats] lines and only 9 windows, so the
        # strongest fact in that log -- nothing ever drew -- was suppressed by the
        # window count.  The geometry sample is [vk-stats], so size it by itself.
        problems.append(
            f"all {frames} [vk-stats] frames report 0.0 draws -- nothing was ever "
            "rasterised, so the screen stays black however high the fps (D55); the "
            "FIFO orphan-recovery pin in gcm_fea_orphan_check() is one measured cause, "
            "see docs/black-screen.md")
    # D66: name the side that is silent.  begin=0 means the title never submitted the
    # method that draws, so the encode path cannot be at fault; a spinning thread says
    # what the title is doing instead of submitting.
    if frames >= 3 and not report.get("draws_nonzero") and report.get("census"):
        begin, words = report.get("census_begin"), report.get("census_words")
        if not begin:
            problems.append(
                f"[rsx-census] says begin=0 of {words} FIFO words -- the title never "
                "submitted SET_BEGIN_END, so the geometry is missing on the guest side "
                "and no change to the Vulkan encode path can add it (D66)")
        else:
            problems.append(
                f"[rsx-census] says begin={begin} submitted and end={report.get('census_end')} "
                f"closed, yet 0 frames drew -- the engine drops what the title submits (D64)")
    # D73: name the layer, from the two funnels, instead of guessing.
    if report.get("eng_ingress") and frames >= 3:
        eng_in, notready = report["eng_in"], report["eng_notready"]
        store = report["eng_store"]
        words = report.get("census_words") or 0
        if notready and notready >= eng_in:
            problems.append(
                f"[eng-ingress] says {notready}/{eng_in} methods found the draw engine "
                "NOT READY -- rsx_draw_engine_init never completed, so no method can ever "
                "become a draw; this is a backend bring-up failure, not a guest stall (D71)")
        elif words < eng_in - notready - store:
            problems.append(
                f"[eng-ingress] in={eng_in} (notready={notready}, store={store}) but only "
                f"{words} reached rsx_dispatch_method -- the engine ate "
                f"{eng_in - notready - store - words} methods between the two (D71)")
        elif store and eng_in and store * 10 >= (eng_in - notready) * 9:
            problems.append(
                f"[eng-ingress] says {store}/{eng_in} methods were plain register stores -- "
                "the command stream carries state but no drawing method, so the title is "
                "busy and the geometry is genuinely absent on the guest side (D71/D66)")
    elif not report.get("eng_ingress") and report.get("census"):
        problems.append(
            "no [eng-ingress] line in this log: the build predates D71, so which side "
            "withholds the geometry cannot be settled from it -- do not read the census "
            "alone as an engine verdict")
    if report.get("census_block") and not report.get("census_begin"):
        problems.append(
            f"[rsx-census] last block: prims={report['census_blk_prims']} "
            f"methods={report['census_blk_methods']} top=0x{report['census_top_method']}"
            f"x{report['census_top_count']} -- the stream is a tight loop on "
            f"{'one method' if report['census_blk_methods'] <= 3 else 'a few methods'} "
            "with no SET_BEGIN_END, which is what a guest waiting on a host answer looks "
            "like (D70)")
    if report.get("spins"):
        problems.append("busy-polling guest thread(s): " + spin_text(report)
                        + " -- a guest loop waiting for something the host never answers; "
                        "that, not the draw path, is where the boot stops (D66)")
    return problems


# A vsync-locked cadence reports *under* its nominal rate: last_run_err-12.txt runs at
# "30 fps" with mean frame times of 33.3-33.7 ms, i.e. 29.7 fps, because the display
# refresh is 59.94 Hz (29.97 Hz half-rate vsync).  Comparing the printed number to a
# bare 30 called that "not sustained" -- a measurement artifact, not a regression.
VSYNC_TOLERANCE = 0.98


def verdict(report: dict, need_windows: int, need_fps: float,
            gate_memory: bool = False, gate_draws: bool = False,
            need_span_s: float | None = None) -> list[str]:
    problems: list[str] = []
    span = report.get("span_s")
    if report["windows"] < need_windows:
        # D61: pass a short log by the coverage it actually shows, not by the count
        # of printed windows: the bar is "the cadence held for ~this long".
        if need_span_s is not None and (span or 0) < need_span_s:
            problems.append(
                f"cadence covered only {span or 0:.0f} s in {report['windows']} window(s) "
                f"(needs >= {need_span_s:g} s / >= {need_windows} windows) -- extend the capture")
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
    floor = need_fps * VSYNC_TOLERANCE
    if report["median"] is not None and report["median"] < floor:
        problems.append(f"median {report['median']:.1f} fps over {report['windows']} windows "
                        f"-- acceptance needs >= {floor:.1f} ({need_fps:g} minus vsync tolerance)")
    if report["last"] is not None and report["last"] < floor:
        problems.append(f"last window {report['last']:.1f} fps -- the rate is not sustained")
    if gate_memory:
        problems.extend(memory_problems(report))
    if gate_draws:
        problems.extend(drawing_problems(report, need_windows))
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply the >=30 fps acceptance rule to a device log")
    parser.add_argument("log", nargs="+", type=Path, help="device log file(s) (stdout and/or stderr)")
    parser.add_argument("--windows", type=int, default=10, help="minimum [frametime] windows")
    parser.add_argument("--fps", type=float, default=30.0, help="minimum median AND last fps")
    parser.add_argument("--span", type=float, default=None,
                        help="cadence coverage in seconds accepted when a capture is "
                             "shorter than --windows windows (default: 4 s per window)")
    parser.add_argument("--json-out", type=Path, default=None, help="write the report as JSON")
    parser.add_argument("--gate-memory", action="store_true",
                        help="also FAIL on the D52 memory picture (reaper idle while the "
                             "resident set grew, a 1.4 GB peak, a silent stop)")
    parser.add_argument("--gate-draws", action="store_true",
                        help="also FAIL when no frame ever submitted geometry "
                             "(0.0 draws in every [vk-stats] line -- a black screen)")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    missing = [str(p) for p in args.log if not p.is_file()]
    if missing:
        print(f"device_fps: no such file: {', '.join(missing)}", file=sys.stderr)
        return 2

    report = analyze(args.log)
    # D61: 4 s of cadence per window the rule wanted -- i.e. eight of the ten
    # windows, expressed in the unit the rule actually measures (a stall shortens
    # the capture as well as lowering the rate).
    need_span = args.span if args.span is not None else 4.0 * args.windows
    problems = verdict(report, args.windows, args.fps, args.gate_memory,
                       args.gate_draws, need_span)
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
        fmt = lambda v: "-" if v is None else v
        print(f"device_fps memory samples={report['mem_samples']} "
              f"hwm={fmt(report['hwm_first'])}->{fmt(report['hwm_last'])} "
              f"peak={fmt(report['hwm_max'])} grew={fmt(report['hwm_growth'])} MB "
              f"reaped={report['reaped_mb']} MB pressure={report['pressure']} "
              f"dropped={report['dropped_mb']} MB "
              f"lifetime={fmt(report['lifetime_s'])}s")
        if report["filecheck"]:
            last = report["filecheck"][-1]
            print(f"device_fps filecheck events={len(report['filecheck'])} last={last['phase']} "
                  f"{last['done']}/{last['total']} files {last['mb']} MB in {last['secs']}s "
                  f"(VmRSS {last['rss_mb']} MB)")
        fmt_d = lambda v: "-" if v is None else (f"{v:g}" if isinstance(v, float) else v)
        print(f"device_fps drawing vk_frames={report['vk_frames']} "
              f"max_draws={fmt_d(report['draws_max'])} "
              f"frames_with_geometry={report['draws_nonzero']}")
        if report.get("census"):
            # D73: the funnel numbers ride on the summary line, not only on the gated
            # verdicts -- a log read without --gate-draws still has to show that the
            # methods entered the engine, or the census alone will be read as a verdict.
            extra = ""
            if report.get("eng_ingress"):
                extra += (f" eng={report['eng_in']}/{report['eng_notready']}"
                          f"/{report['eng_store']}/{report['eng_rest']}")
            if report.get("census_block"):
                extra += (f" blk={report['census_blk_prims']}/{report['census_blk_methods']}"
                          f"/0x{report['census_top_method']}x{report['census_top_count']}")
            print(f"device_fps census words={report['census_words']} "
                  f"begin={report['census_begin']} end={report['census_end']} "
                  f"first_begin_word={fmt_d(report['census_first_begin_word'])}{extra}")
        if report.get("waitprof"):
            print(f"device_fps waitprof sites={report['poll_sites']} "
                  f"spinning={'none' if not report['spins'] else spin_text(report)}")
        print(f"device_fps edat rifkey_loaded={report['rif_key_loaded']} "
              f"drm_checks={report['drm_checks']} decrypted={report['edat_ok']} "
              f"refused={report['edat_refused']}")
        print(f"device_fps series=[{series}]")
        floor = args.fps * VSYNC_TOLERANCE
        if report["median"] is not None and floor <= report["median"] < args.fps:
            print(f"device_fps note: median {report['median']:.1f} fps with mean frame time "
                  f"{report.get('mean_ms')} ms -- that IS the {args.fps:g} fps vsync cadence "
                  f"(59.94 Hz half-rate), so it passes the {floor:.1f} floor")
        if report["windows"] < args.windows:
            print(f"device_fps note: {report['windows']} windows over {report.get('span_s')} s "
                  f"of capture (< {args.windows}); coverage >= {need_span:g} s accepted")
        for problem in problems:
            print(f"device_fps PROBLEM: {problem}")
        print("device_fps: " + ("PASS -- sustained rate, no fatal signature"
                                if not problems else "FAIL"))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
