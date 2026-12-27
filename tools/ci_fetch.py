#!/usr/bin/env python3
"""Fetch one file pinned to a GitHub commit, through three independent routes.

D59. Three builds have been lost to a single flaky host: run 51858646804 (D51c),
run 51937113327 (D54) and run 52150117631 all died in the MIT-tooling steps with
`curl rc=22` from raw.githubusercontent.com -- an HTTP >= 400 for a blob that
api.github.com serves without trouble (checked the same minute:
`GET /repos/SamiEnazi/infamous2-port/contents/...?ref=bb088e18` -> 4312 bytes,
while the runner had retried that URL 5 times and given up). Retrying harder does
not help when one CDN edge is broken, so this fetcher walks three different
pieces of infrastructure for the SAME pinned commit and validates the content
before it accepts anything.

Routes, in order:
  1. raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>
  2. api.github.com/repos/<owner>/<repo>/contents/<path>?ref=<ref>
     (Accept: application/vnd.github.raw+json; $GH_TOKEN when present, which also
     lifts the 60-requests/hour unauthenticated cap that shared runner IPs hit)
  3. cd.jsdelivr.net/gh/<owner>/<repo>@<ref>/<path>

Trust boundary unchanged: the caller pins a commit and (optionally) a SHA-256, and
this tool never follows a URL it was not given. Validation happens before writing:
minimum size, an optional marker substring, and an optional SHA-256 -- so a 200 OK
carrying an HTML error page or a truncated file cannot enter the build (the failure
mode D51c saw).

    python3 tools/ci_fetch.py \\
        --url https://raw.githubusercontent.com/RPCS3/rpcs3/<sha>/rpcs3/Crypto/key_vault.h \\
        --dest "$RUNNER_TEMP/key_vault.h" --min 2000 --marker 'RAP_KEY[0x10]'

Exit codes: 0 fetched and verified (prints the route on stdout), 1 every route
failed, 2 bad arguments. With --fallback-file, a missing/unreachable upstream is
not an error: the given in-repo file is copied instead and the reason is printed
(exit 0, `route=vendored`), because --marker/--sha256 are then checked against the
substitute and a mismatch there still exits 1.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

RAW = "https://raw.githubusercontent.com/"
UA = "ci-fetch/1 (pinned-commit fetch; no cookies sent)"


def routes_for(raw_url: str) -> list[tuple[str, str, dict[str, str]]]:
    """The three ways to ask for one pinned blob, given its raw URL."""
    if not raw_url.startswith(RAW):
        raise ValueError(f"not a raw.githubusercontent URL: {raw_url}")
    rest = raw_url[len(RAW):].strip("/")
    parts = rest.split("/", 2)
    if len(parts) != 3:
        raise ValueError(f"expected raw/<owner>/<repo>/<ref>/<path>, got: {raw_url}")
    owner, repo, tail = parts
    ref, _, path = tail.partition("/")
    if not (owner and repo and ref and path):
        raise ValueError(f"incomplete raw URL: {raw_url}")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    api = (f"https://api.github.com/repos/{owner}/{repo}/contents/{path}"
           f"?ref={urllib.parse.quote(ref)}")
    js = f"https://cdn.jsdelivr.net/gh/{owner}/{repo}@{ref}/{path}"
    out = [("raw", raw_url, {})]
    hdr = {"Accept": "application/vnd.github.raw+json"}
    if token:
        hdr["Authorization"] = "Bearer " + token
    out.append(("api", api, hdr))
    out.append(("jsdelivr", js, {}))
    return out


def _get(url: str, headers: dict[str, str], timeout: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed hosts
        return r.read()


def verify(data: bytes, *, min_bytes: int, marker: str, sha256: str) -> str | None:
    """None when the payload is acceptable, otherwise the reason it is not."""
    if len(data) < min_bytes:
        return f"only {len(data)} bytes (<{min_bytes})"
    if marker and marker.encode("utf-8", "surrogateescape") not in data:
        return f"marker {marker!r} absent"
    if sha256 and hashlib.sha256(data).hexdigest() != sha256.lower():
        return "sha256 mismatch"
    return None


def fetch(raw_url: str, *, min_bytes: int = 1, marker: str = "",
          sha256: str = "", timeout: int = 60, retries: int = 2,
          opener=None) -> tuple[bytes, str]:
    """Try every route, with a short retry each; return (payload, route).

    `opener` defaults to the module attribute _get *at call time* -- not the value
    bound at definition time -- so a test (or a caller wanting a proxy) can replace
    ci_fetch._get and have it take effect.
    """
    get = opener or _get
    problems: list[str] = []
    for name, url, hdr in routes_for(raw_url):
        for attempt in range(1, retries + 1):
            try:
                data = get(url, hdr, timeout)
            except (urllib.error.URLError, OSError, ValueError) as exc:  # noqa: BLE001
                problems.append(f"{name}#{attempt}: {getattr(exc, 'reason', exc)}")
                continue
            bad = verify(data, min_bytes=min_bytes, marker=marker, sha256=sha256)
            if bad:
                problems.append(f"{name}: {bad}")
                break                       # content wrong: another route may be right
            return data, name
    raise RuntimeError("; ".join(problems) or "no route attempted")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", required=True, help="pinned raw.githubusercontent URL")
    ap.add_argument("--dest", required=True)
    ap.add_argument("--min", type=int, default=1, dest="min_bytes")
    ap.add_argument("--marker", default="", help="substring the file must contain")
    ap.add_argument("--sha256", default="", help="exact hash, if the caller pins one")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--retries", type=int, default=2, help="attempts per route")
    ap.add_argument("--fallback-file", default="",
                    help="in-repo substitute to use when no route works")
    ap.add_argument("--fallback-marker", default="",
                    help="marker the substitute is expected to carry instead (the "
                         "vendored tool has its own API, so --marker may not fit it)")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    reason = ""
    try:
        data, route = fetch(a.url, min_bytes=a.min_bytes, marker=a.marker,
                            sha256=a.sha256, timeout=a.timeout, retries=a.retries)
    except ValueError as exc:
        print(f"ci_fetch: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        reason = str(exc)
        if not a.fallback_file:
            print(f"ci_fetch: every route failed for {a.url}: {exc}", file=sys.stderr)
            return 1
        route = "vendored"
    else:
        # the destination is inside deps/<port>/tools/, which a fresh runner has not
        # created yet -- creating it here is what makes the call sites one-liners
        os.makedirs(os.path.dirname(a.dest) or ".", exist_ok=True)
        with open(a.dest, "wb") as fh:
            fh.write(data)
        if not a.quiet:
            print(f"route={route} bytes={len(data)} dest={a.dest}")
        return 0

    if not os.path.isfile(a.fallback_file):
        print(f"ci_fetch: no route worked and the fallback {a.fallback_file} is missing"
              f" ({reason})", file=sys.stderr)
        return 1
    with open(a.fallback_file, "rb") as fh:
        data = fh.read()
    bad = verify(data, min_bytes=a.min_bytes,
                 marker=a.fallback_marker or a.marker, sha256=a.sha256)
    if bad:
        # The substitute does not satisfy what the caller asked to check, so the
        # caller must hear about it -- but say which file was checked.
        print(f"ci_fetch: fallback {a.fallback_file} {bad} (routes failed: {reason})",
              file=sys.stderr)
        return 1
    os.makedirs(os.path.dirname(a.dest) or ".", exist_ok=True)
    with open(a.dest, "wb") as fh:
        fh.write(data)
    print(f"route=vendored bytes={len(data)} dest={a.dest} note={a.fallback_file} "
          f"(upstream routes failed: {reason})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
