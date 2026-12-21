#!/bin/bash
# Step 4 experiments on designer hints. No engine change.
#
#   tests/hint_exp.sh 4a [n ...]   prove-first versus co-targets
#   tests/hint_exp.sh 4b           does the order of the hints matter?
#   tests/hint_exp.sh 4c [n ...]   mixed hints: some inductive, some only true
#
# 4a. For each family and size n, the engine runs on:
#   base  the property alone (no hints)
#   co    property + hints as extra checked outputs (co-targets)
#   pf    "prove first": tests/hint_prep.py proves what it can, proven hints
#         become AIGER constraints, the rest stay outputs; the engine runs on
#         that file
# Families: ring   (tests/ring.py / ringhint.py adj; preprocessing proves the
#                   property outright, so pf only shows the engine on top)
#           ringcnt (tests/ringcnt.py; ring hints are proven, the property is
#                   not, so the engine still has to work on the counter)
# 4c. ringcnt with mixed hints (tests/ringcnt.py mixed / gap): base, then
#     co-targets and prove-first for "mixed" (ring hints proven, counter
#     hints stay candidates), and co-targets for "gap" (nothing is proven, so
#     the prove-first file has the same outputs; only the prep line is shown).
# 4b. Hints in co-target mode with the output order shuffled (seeds 1-3, plus
#     the original order), ring adj and all, n = 8, 9, 10.
#
# Every fixpoint is checked with tests/certify.py (with constraints for pf:
# the certificate R is checked relative to the proven hints, which
# hint_prep.py proved inductive). Every verdict is compared with ABC pdr; for
# pf the reference is ABC on the base file, since only the property is left.
# Output: tests/results_hint_exp_4a_<sizes>.txt or tests/results_hint_exp_4b.txt
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BMC="$ROOT/bmc"; A2B="$ROOT/aiger-1.9.9/aigtoaig"
W=/tmp/hint_exp
export BMC_WORKDIR=/tmp/adiag ITP_MAXCROSS=10000000
TLIMIT="${TLIMIT:-300}"
mkdir -p $W /tmp/adiag
[ -d /tmp/adiag/minisatp ] || cp -r "$ROOT/minisatp" /tmp/adiag/
for t in "$BMC" "$A2B" /usr/bin/time; do [ -x "$t" ] || { echo "missing $t"; exit 2; }; done
command -v yosys-abc >/dev/null || { echo "missing yosys-abc"; exit 2; }
PY="${PY:-$HOME/venv-itp/bin/python}"; [ -x "$PY" ] || PY=python3
"$PY" -c "import pysat" 2>/dev/null || { echo "missing python-sat (set PY=)"; exit 2; }
T="$ROOT/tests"

abc_pdr() {   # aag -> proved / counterexample / timeout
  "$A2B" "$1" "${1%.aag}.aig" 2>/dev/null || { echo aigtoaig-failed; return; }
  local r
  r=$(timeout 60 yosys-abc -c "read_aiger ${1%.aag}.aig; pdr" 2>&1 | grep -E "Property proved|was asserted" | tail -1)
  case "$r" in *proved*) echo proved;; *asserted*) echo counterexample;; *) echo timeout;; esac
}

run() {   # label aag reference-aag
  local label=$1 f=${2%.aag} ref=$3 verdict bound queries largest secs kb cert="" abc
  rm -f $f.time $f.cert
  ITP_CERT=$f.cert timeout $TLIMIT /usr/bin/time -f "%e %M" -o $f.time "$BMC" 40 $f.aag > $f.log 2>/dev/null
  verdict=$(grep -E "Fixpoint reached|Counterexample found|Safe up to bound" $f.log | tail -1)
  [ -z "$verdict" ] && verdict="TIMEOUT/ERROR"
  bound=$(grep -oE "Checking bound [0-9]+" $f.log | tail -1 | grep -oE '[0-9]+')
  queries=$(grep -c "Interpolant:" $f.log)
  largest=$(grep -oE "Interpolant: [0-9]+" $f.log | grep -oE '[0-9]+' | sort -n | tail -1)
  read secs kb < <(tail -1 $f.time 2>/dev/null)
  case "$verdict" in *Fixpoint*) cert=" | cert: $("$PY" -I "$T/certify.py" $f.aag $f.cert 2>&1 | head -1)";; esac
  abc=$(abc_pdr "$ref")
  echo "$label | $verdict$cert | last bound=${bound:-?} | interpolation queries=$queries | largest interpolant=${largest:-0} | time=${secs:-?}s peakmem=${kb:-?}KB | abc pdr: $abc"
}

prep() {   # in.aag out.aag -> one-line summary
  "$PY" -I "$T/hint_prep.py" "$1" "$2" --report "${2%.aag}.rep" | grep "refuted:" | sed 's/   */ /g'
}

case "$1" in
4a)
  shift
  NS="${*:-6 8 10 11 12 14 16}"
  OUT="$T/results_hint_exp_4a_$(echo $NS | tr ' ' '_').txt"
  echo "step 4a prove-first vs co-targets $(date +%F), ITP_MAXCROSS=$ITP_MAXCROSS, timeout ${TLIMIT}s" | tee "$OUT"
  for n in $NS; do
    # ring
    b=$W/ring_base_$n.aag; c=$W/ring_co_$n.aag; p=$W/ring_pf_$n.aag
    python3 "$T/ring.py" $n safe $b
    python3 "$T/ringhint.py" $n adj $c
    echo "ring n=$n prep: $(prep $c $p)" | tee -a "$OUT"
    run "ring n=$n | base" $b $b | tee -a "$OUT"
    run "ring n=$n | co  " $c $c | tee -a "$OUT"
    run "ring n=$n | pf  " $p $b | tee -a "$OUT"
    # ring + counter
    b=$W/rc_base_$n.aag; c=$W/rc_co_$n.aag; p=$W/rc_pf_$n.aag
    python3 "$T/ringcnt.py" $n base $b
    python3 "$T/ringcnt.py" $n adj $c
    echo "ringcnt n=$n prep: $(prep $c $p)" | tee -a "$OUT"
    run "ringcnt n=$n | base" $b $b | tee -a "$OUT"
    run "ringcnt n=$n | co  " $c $c | tee -a "$OUT"
    run "ringcnt n=$n | pf  " $p $b | tee -a "$OUT"
  done
  ;;
4b)
  OUT="$T/results_hint_exp_4b.txt"
  echo "step 4b hint order (co-targets) $(date +%F), ITP_MAXCROSS=$ITP_MAXCROSS, timeout ${TLIMIT}s" | tee "$OUT"
  for mode in adj all; do
    for n in 8 9 10; do
      o=$W/ord_${mode}_${n}_s0.aag
      python3 "$T/ringhint.py" $n $mode $o
      run "ring $mode n=$n | original order" $o $o | tee -a "$OUT"
      for s in 1 2 3; do
        f=$W/ord_${mode}_${n}_s$s.aag
        python3 "$T/shuffle_outputs.py" $o $f $s
        run "ring $mode n=$n | shuffle $s     " $f $f | tee -a "$OUT"
      done
    done
  done
  ;;
4c)
  shift
  NS="${*:-8 10 11 12 14 16}"
  OUT="$T/results_hint_exp_4c_$(echo $NS | tr ' ' '_').txt"
  echo "step 4c mixed hints (ringcnt) $(date +%F), ITP_MAXCROSS=$ITP_MAXCROSS, timeout ${TLIMIT}s" | tee "$OUT"
  for n in $NS; do
    b=$W/mx_base_$n.aag; c=$W/mx_co_$n.aag; p=$W/mx_pf_$n.aag
    g=$W/gap_co_$n.aag; gp=$W/gap_pf_$n.aag
    python3 "$T/ringcnt.py" $n base $b
    python3 "$T/ringcnt.py" $n mixed $c
    python3 "$T/ringcnt.py" $n gap $g
    echo "mixed n=$n prep: $(prep $c $p)" | tee -a "$OUT"
    echo "gap   n=$n prep: $(prep $g $gp)" | tee -a "$OUT"
    run "ringcnt n=$n | base     " $b $b | tee -a "$OUT"
    run "ringcnt n=$n | mixed co " $c $c | tee -a "$OUT"
    run "ringcnt n=$n | mixed pf " $p $c | tee -a "$OUT"
    run "ringcnt n=$n | gap co   " $g $g | tee -a "$OUT"
  done
  ;;
*)
  echo "usage: tests/hint_exp.sh 4a [n ...] | 4b | 4c [n ...]"; exit 2;;
esac
