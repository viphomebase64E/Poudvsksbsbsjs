#!/usr/bin/env python3
"""Provenance for one shipped APK: what went in, what was measured, what it proves.

The port is built by a 35-step CI job whose result is a 244 MB APK and a device log
that comes back days later. Three questions have already cost runs this session, and
none of them can be answered from an APK alone:

  * is the game image the one we think it is? (the channel is plain HTTP -- run
    52289475684 died mid-download, and "мы скачали Contrast" was an assumption until
    the analysis step measured it)
  * which commit produced the binary that wrote this log? (device logs carry
    "[build] libmain.so from commit 8c99a26"; matching that to a tree has been manual)
  * which diagnostics does this build even contain? (a log with no [rsx-census] line
  meant the census was not in the build -- not that the RSX was silent)

So this tool writes a manifest next to the APK, and verifies a returned device log
against it. Stdlib only, no network: the CI writes it after signing, the reports
artifact carries it, the release attaches it.

Usage:
  build_manifest.py write --out build-manifest.json [--apk F --libmain F --pkg F --eboot F]
                          [--evidence key=value ...]
  build_manifest.py verify-log --manifest build-manifest.json --log last_run_err.txt
  build_manifest.py show --manifest build-manifest.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA = "contrast-build-manifest/1"

# The env the APK sets for itself. android_main.cpp's def() is setenv(overwrite=0) and
# files/contrast.ini is applied BEFORE these defaults, so this lists what a device sees
# when the user changed nothing -- which is exactly what a log has to be read against.
ANDROID_MAIN = "android/android_main.cpp"
OVERLAYS = "tools/hle_overlays.py"
GAME_CONFIG = "config/contrast.json"

# What the build must contain for the standing gates to say anything, each entry either
# a log marker compiled in (searched in the overlay chain) or a workspace tool. A log
# without [rsx-census] once read as "the RSX was silent"; it had meant "the census is not
# in this build" -- the manifest is what stops that confusion from happening again.
PROBES = {
    "rsx_census": ("marker", "[rsx-census]"),    # D57: words reaching rsx_dispatch_method
    "ld_ingress": ("marker", "[ld-ingress]"),    # D67: ingress/drops at the live-draw funnel
    "eng_ingress": ("marker", "[eng-ingress]"),  # D71: walker->dispatcher funnel, the Android path
    "waitprof": ("marker", "[waitprof]"),        # D59: parked vs polling, per guest site
    "guest_threads": ("file", "tools/guest_threads.py"),
    "device_fps": ("file", "tools/device_fps.py"),
    "guest_anchor_dump": ("file", "tools/guest_anchor_dump.py"),
    "boot_fork": ("file", "tools/boot_gate.sh"),
}


# A probe can be compiled into the binary and still be structurally unable to speak.
# D67's [ld-ingress] sits in rsx_live_draw_method, and rsx_live_draw.c is D3D12-only
# (HWND / ID3D12Device / LoadD3DLibrary) and gated on RSX_LIVE_DRAW, which Android never
# sets -- so on a device log its absence is a fact about the platform, not a broken build.
# Saying "the log should have printed it" would be the same class of error as the D67
# reading of the frozen census, so the note travels with the manifest.
PROBE_NOTES = {
    "ld_ingress": "compiled, but inert on Android: rsx_live_draw.c is D3D12-only and "
                  "RSX_LIVE_DRAW is never set (D69); the live funnel on device is "
                  "[eng-ingress] (D71)",
}


def _digests(path: Path) -> dict:
    h5, md5 = hashlib.sha256(), hashlib.md5()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            size += len(chunk)
            h5.update(chunk)
            md5.update(chunk)
    return {"size": size, "sha256": h5.hexdigest(), "md5": md5.hexdigest()}


def _file_field(path: str | None) -> dict:
    if not path:
        return {"path": None, "measured": False}
    p = Path(path)
    if not p.is_file():
        return {"path": str(p), "measured": False, "note": "file not present"}
    return {"path": str(p), "measured": True, **_digests(p)}


def _runtime_defaults(root: Path) -> dict:
    """Every literal def("KEY", "VALUE") in the launcher's env block."""
    src = (root / ANDROID_MAIN).read_text(encoding="utf-8", errors="replace")
    return dict(re.findall(r'def\("([A-Z0-9_]+)",\s*"([^"]*)"\)', src))


def _probe_state(root: Path) -> dict:
    ov = (root / OVERLAYS).read_text(encoding="utf-8", errors="replace")
    state = {}
    for name, (kind, what) in PROBES.items():
        state[name] = (what in ov) if kind == "marker" else (root / what).is_file()
    return state


def cmd_write(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    env = {}
    for pair in args.env or []:
        k, _, v = pair.partition("=")
        env[k] = v
    manifest = {
        "schema": SCHEMA,
        "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repo": {
            "commit": env.get("GITHUB_SHA", ""),
            "branch": env.get("GITHUB_REF_NAME", ""),
            "run_id": env.get("GITHUB_RUN_ID", ""),
            "repository": env.get("GITHUB_REPOSITORY", ""),
            "tag": env.get("MANIFEST_TAG", ""),
        },
        "pins": {
            "ps3recomp_toolkit": env.get("PS3RECOMP_REF", ""),
            "runtime_sdk_fork": env.get("RUNTIME_SDK_REF", ""),
            "decrypt_tools": env.get("DECRYPT_TOOLS_REF", ""),
        },
        "game": {},
        "artifacts": {
            "pkg": _file_field(args.pkg),
            "eboot": _file_field(args.eboot),
            "libmain_so": _file_field(args.libmain),
            "apk": _file_field(args.apk),
        },
        "runtime_defaults": _runtime_defaults(root),
        "probes": _probe_state(root),
        "probe_notes": {k: v for k, v in PROBE_NOTES.items()},
        "evidence": dict(pair.split("=", 1) for pair in (args.evidence or []) if "=" in pair),
    }
    cfg = root / GAME_CONFIG
    if cfg.is_file():
        want = json.loads(cfg.read_text(encoding="utf-8"))
        got = manifest["artifacts"]["pkg"]
        integrity = "not-measured"
        if got.get("measured"):
            size_ok = want.get("pkg_size_bytes") == got["size"]
            # D75: config/contrast.json's "pkg_md5" is the LICENSE RAP the user supplied
            # (test_md5_gate_uses_rap_password_semantics says so outright: "«МД5» прошлой
            # версии — пароль лицензии в hex-виде"), and pkg_analyzer.py compares the
            # dispatch input against it exactly. D68 compared it to the file's MD5 and so
            # reported a MISMATCH on a perfectly good image -- my confusion, and a bad
            # kind: it made the true anchor look violated. A digest may only be compared
            # to a recorded digest; here that is pkg_md5_observed, measured from the same
            # CDN image once its size matched.
            want_md5 = str(want.get("pkg_md5_observed", "")).lower()
            md5_ok = bool(want_md5) and want_md5 == got["md5"]
            if not size_ok:
                integrity = "SIZE-MISMATCH"
            elif not want_md5:
                integrity = "size-only"      # right length, no recorded digest to check
            elif md5_ok:
                integrity = "match"
            else:
                integrity = "MISMATCH"
        rap = str(want.get("pkg_md5", "")).lower()
        confused = bool(got.get("measured")) and rap and rap == str(got.get("md5", "")).lower()
        manifest["game"] = {
            "title_id": want.get("title_id", ""),
            "region": want.get("region", ""),
            "content_id": want.get("content_id", ""),
            "expected_size": want.get("pkg_size_bytes"),
            # the license RAP, under its real name: pkg_analyzer's rap-password funnel
            # compares the dispatch input to config's "pkg_md5", which IS this value
            "license_rap_hex": want.get("license_rap_hex", want.get("pkg_md5", "")).lower(),
            "expected_md5": want.get("pkg_md5_observed", "").lower(),
            "actual_size": got.get("size"),
            "actual_md5": got.get("md5"),
            "integrity": integrity,
            "rap_equals_pkg_digest": confused,
            "note_md5": ("config's pkg_md5 is the license RAP, not a digest; the digest "
                         "anchor is pkg_md5_observed (D75)"),
            "note": "the distribution channel is plain HTTP; the MD5 above is the "
                    "anchor, not the transport",
        }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    art = manifest["artifacts"]["apk"]
    print(f"manifest|game={manifest['game'].get('integrity', 'n/a')} "
          f"commit={manifest['repo']['commit'][:10]} "
          f"apk_bytes={art.get('size', '-')} apk_sha256={str(art.get('sha256'))[:16]} "
          f"probes={','.join(k for k, v in manifest['probes'].items() if v)}")
    if integrity_required(args):
        status = manifest["game"].get("integrity")
        if status == "not-measured":
            # --require-pkg means the caller swore the reference image is here. If
            # it cannot be measured, there is no provenance to publish at all.
            print("::error::--require-pkg: the reference PKG could not be measured "
                  f"({args.pkg!r})", file=sys.stderr)
            return 3
        if status != "match":
            # D69: run 129 lost its APK over this branch. A mismatch is not a reason
            # to withhold the manifest -- it IS the provenance. The manifest exists to
            # answer "which image did this APK get built against", and if the answer is
            # "not the documented one", burying the file loses both the APK and the
            # finding. Record it, shout about it, exit 0 and let the build ship.
            game = manifest["game"]
            print(f"::error::PKG integrity is {status}: this APK was built against an "
                  f"image that is not the documented one "
                  f"(expected {game.get('expected_size')}/{game.get('expected_md5')}, "
                  f"got {game.get('actual_size')}/{game.get('actual_md5')})", file=sys.stderr)
    return 0


def integrity_required(args: argparse.Namespace) -> bool:
    return bool(args.require_pkg) and bool(args.pkg)


BUILD_LINE_RE = re.compile(r"libmain\.so from commit ([0-9a-fA-F]{4,40})")


def cmd_verify_log(args: argparse.Namespace) -> int:
    """Does this device log belong to this build, and does it carry the probes?"""
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    raw = Path(args.log).read_bytes()
    text = raw.decode("latin-1", "replace")
    commit = str(manifest.get("repo", {}).get("commit", ""))
    found = BUILD_LINE_RE.search(text)
    problems: list[str] = []
    if not found:
        problems.append("the log has no '[build] libmain.so from commit' line -- "
                        "it cannot be attributed to this build")
    elif commit and not commit.lower().startswith(found.group(1).lower()):
        problems.append(f"log says libmain.so from commit {found.group(1)}, manifest says "
                        f"{commit[:10]} -- different builds, do not compare their numbers")
    # Probe expectations only make sense once the log is attributed to this build: an
    # older commit legitimately lacks lines this tree added (the run-125 build has no
    # [ld-ingress]), and reporting that as a PROBLEM would bury the finding that matters
    # -- the commit mismatch itself.
    attributed = not any("different builds" in p or "cannot be attributed" in p
                         for p in problems)
    markers = {k: v for k, (kind, v) in PROBES.items() if kind == "marker"}
    for name in (manifest.get("probes") or {}):
        marker = markers.get(name)
        if attributed and manifest["probes"][name] and marker:
            if marker not in text:
                if name in PROBE_NOTES:
                    # not a problem: this probe cannot fire on this platform
                    print(f"verify-log|NOTE: {marker} absent by design -- "
                          f"{PROBE_NOTES[name]}")
                    continue
                problems.append(f"the build compiles {marker} (manifest probes.{name}) but "
                                "this log never printed it")
    print(f"verify-log|build_commit={found.group(1) if found else '-'} "
          f"manifest_commit={commit[:10] or '-'} log_bytes={len(raw)} "
          f"lines={text.count(chr(10))} problems={len(problems)}")
    for p in problems:
        print(f"verify-log|PROBLEM: {p}", file=sys.stderr)
    return 1 if problems else 0


def cmd_show(args: argparse.Namespace) -> int:
    m = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    print(json.dumps(m, indent=1, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write", help="collect provenance into JSON")
    w.add_argument("--out", required=True)
    w.add_argument("--root", default=".", help="repository checkout (defaults/probes/config)")
    w.add_argument("--pkg"); w.add_argument("--eboot"); w.add_argument("--libmain")
    w.add_argument("--apk")
    w.add_argument("--env", action="append", default=[],
                   help="KEY=VALUE, repeated: the CI variables to record")
    w.add_argument("--evidence", action="append", default=[],
                   help="key=value, repeated: measured gate results to carry along")
    w.add_argument("--require-pkg", action="store_true",
                   help="fail closed unless the PKG matches config/contrast.json")
    w.set_defaults(fn=cmd_write)
    v = sub.add_parser("verify-log", help="attribute a device log to this build")
    v.add_argument("--manifest", required=True)
    v.add_argument("--log", required=True)
    v.set_defaults(fn=cmd_verify_log)
    s = sub.add_parser("show", help="print a manifest")
    s.add_argument("--manifest", required=True)
    s.set_defaults(fn=cmd_show)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
