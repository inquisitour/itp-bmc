#!/bin/bash
# Step 1 experiment: does checking designer hints together with the property
# help IMC on the ring family? No engine change: hints are extra outputs.
# Every verdict is cross-checked with ABC pdr (and bmc3 depth for "false").
#
# Usage: tests/ring_hints.sh [n ...]        (default: 6 7 8 9 10 11 12 14 16)
# Output: one line per run, also saved to tests/results_ring_hints_<sizes>.txt
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BMC="$ROOT/bmc"; A2B="$ROOT/aiger-1.9.9/aigtoaig"
W=/tmp/ring_hints
export BMC_WORKDIR=/tmp/adiag ITP_MAXCROSS=10000000
TLIMIT=300
mkdir -p $W /tmp/adiag
[ -d /tmp/adiag/minisatp ] || cp -r "$ROOT/minisatp" /tmp/adiag/
for t in "$BMC" "$A2B" /usr/bin/time; do [ -x "$t" ] || { echo "missing $t"; exit 2; }; done
command -v yosys-abc >/dev/null || { echo "missing yosys-abc"; exit 2; }
PY="${PY:-$HOME/venv-itp/bin/python}"; [ -x "$PY" ] || PY=python3

NS="${*:-6 7 8 9 10 11 12 14 16}"
OUT="$ROOT/tests/results_ring_hints_$(echo $NS | tr ' ' '_').txt"
echo "ring hints $(date +%F), ITP_MAXCROSS=$ITP_MAXCROSS, timeout ${TLIMIT}s" | tee "$OUT"
for n in $NS; do
  for mode in base adj adjgap all false; do
    f=$W/${mode}_$n
    if [ $mode = base ]; then python3 "$ROOT/tests/ring.py" $n safe $f.aag
    else python3 "$ROOT/tests/ringhint.py" $n $mode $f.aag; fi
    "$A2B" $f.aag $f.aig 2>/dev/null || { echo "n=$n $mode: aigtoaig failed" | tee -a "$OUT"; continue; }

    rm -f $f.time
    ITP_CERT=$f.cert timeout $TLIMIT /usr/bin/time -f "%e %M" -o $f.time "$BMC" 40 $f.aag > $f.log 2>/dev/null
    verdict=$(grep -E "Fixpoint reached|Counterexample found|Safe up to bound" $f.log | tail -1)
    [ -z "$verdict" ] && verdict="TIMEOUT/ERROR"
    bound=$(grep -oE "Checking bound [0-9]+" $f.log | tail -1 | grep -oE '[0-9]+')
    queries=$(grep -c "Interpolant:" $f.log)
    largest=$(grep -oE "Interpolant: [0-9]+" $f.log | grep -oE '[0-9]+' | sort -n | tail -1)
    # /usr/bin/time adds a "Command exited with non-zero status" line when
    # the engine returns 1 (counterexample); the numbers are on the last line.
    read secs kb < <(tail -1 $f.time 2>/dev/null)

    abc=$(timeout 60 yosys-abc -c "read_aiger $f.aig; pdr" 2>&1 | grep -E "Property proved|was asserted" | tail -1)
    case "$abc" in *proved*) abc=proved;; *asserted*) abc=counterexample;; *) abc=timeout;; esac
    extra=""
    if [ $mode = false ]; then
      d=$(timeout 60 yosys-abc -c "read_aiger $f.aig; bmc3 -F 40" 2>&1 | grep asserted | grep -oE "frame [0-9]+" | tail -1 | grep -oE '[0-9]+')
      extra=" | abc bmc3 depth=${d:-?}"
    fi
    cert=""
    case "$verdict" in *Fixpoint*) cert=" | cert: $("$PY" -I "$ROOT/tests/certify.py" $f.aag $f.cert 2>&1 | head -1)";; esac
    echo "n=$n | $mode | $verdict$cert | last bound=${bound:-?} | interpolation queries=$queries | largest interpolant=${largest:-0} | time=${secs:-?}s peakmem=${kb:-?}KB | abc pdr: $abc$extra" | tee -a "$OUT"
  done
done
