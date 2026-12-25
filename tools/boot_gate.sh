#!/usr/bin/env bash
# D51: the headless boot judgement, as an auditable and testable script.
#
# It used to live inline in .github/workflows/build-contrast-apk.yml, which cost
# ~5k characters of a step that GitHub refuses past ~23.5k and, worse, could only
# ever be tested by burning a CI run. Measured across five runs of near-identical
# code the guest-side boot produced 1, 2, 3, 16 and 118 [frametime] windows at
# 45.7, 10.2, 5.3 and 92.8 fps -- the spread comes from how many raw SPU job
# binaries the previous boot happened to reveal (jobdump bins=2 vs bins=3), which
# changes how deep the boot gets, not whether the port is correct. So the caller
# now re-boots and asks this script again (best-of-N), and the bars themselves are
# the ones a runner can actually establish:
#
#   * at least 10 [frametime] windows in the boot budget (progress, not rate);
#   * none of the fatal signatures the device crash produced -- `OOM ` printed by
#     the game, `ENOMEM: window exhausted` from sys_memory (D48), or the guest
#     calling sys_process_exit inside the budget;
#   * no EDAT refusal (that is the license-input mistake: dispatch rap_hex must be
#     the OWNER .rap, tools/rap2rifkey.py D9CF42... -> 616AB1..., not the RIF key);
#   * the chronologically LAST window still >= 1 fps, so a wedged boot is caught
#     even when the earlier windows look fine.
#
# Sustained >= 30 fps is judged on the device log by tools/device_fps.py.
#
# Usage: tools/boot_gate.sh <game-boot log>      exit 0 = pass, 1 = refuse, 2 = usage
set -u

LOG=${1:-}
if [ -z "$LOG" ] || [ ! -f "$LOG" ]; then
  echo "GATE FAIL: no such log: ${LOG:-<none>}"
  exit 2
fi

FPSRE='[0-9][0-9.]* fps'
WINDOWS=$(grep -c "\[frametime\]" "$LOG" 2>/dev/null || true)
LAST=$(grep -o "$FPSRE" "$LOG" 2>/dev/null | tail -1 | awk '{print $1}')
STATS=$(grep -o "$FPSRE" "$LOG" 2>/dev/null | awk '{v[n++]=$1} END{
  if (n==0) { printf "median=NA best=NA"; exit }
  for (i=0;i<n;i++) for (q=i+1;q<n;q++) if (v[q]<v[i]) {t=v[i];v[i]=v[q];v[q]=t}
  med=(n%2)?v[(n-1)/2]:(v[n/2-1]+v[n/2])/2
  printf "median=%.2f best=%.2f", med, v[n-1]
}')
[ -n "$WINDOWS" ] || WINDOWS=0
[ -n "$LAST" ] || LAST=0

OOM=$(grep -cF "OOM " "$LOG" 2>/dev/null || true)
ENOM=$(grep -cF "ENOMEM: window exhausted" "$LOG" 2>/dev/null || true)
EXITED=$(grep -cF "sys_process_exit" "$LOG" 2>/dev/null || true)
EDAT=$(grep -ciE "\[edat\].*(refus|wrong key|block hash)" "$LOG" 2>/dev/null || true)
RESERV=$(grep -cF "RESERVATION window" "$LOG" 2>/dev/null || true)

echo "gate windows=$WINDOWS $STATS last=$LAST sig[oom=$OOM enomem=$ENOM exit=$EXITED edatrefused=$EDAT reservation=$RESERV]"

fail() { echo "GATE FAIL: $1"; exit 1; }

[ "$OOM" != "0" ] && fail "the game printed OOM -- its allocator gave up (the D48 signature)"
[ "$ENOM" != "0" ] && fail "sys_memory refused an allocation with ENOMEM (the D48 signature)"
[ "$EXITED" != "0" ] && fail "the guest quit by itself inside the boot budget (sys_process_exit)"
[ "$EDAT" != "0" ] && fail "the EDAT layer refused a file -- dispatch rap_hex must be the OWNER .rap, not the derived RIF key"
[ "$WINDOWS" -lt 10 ] && fail "only $WINDOWS [frametime] windows in the budget -- cannot establish sustained progress (needs >= 10)"
awk -v l="$LAST" 'BEGIN{exit !(l>=1)}' || fail "boot wedged: last window $LAST fps over $WINDOWS windows (${STATS})"

echo "GATE PASS"
exit 0
