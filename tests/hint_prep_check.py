#!/usr/bin/env python3
"""Soundness check for tests/hint_prep.py on small random circuits.

For each random circuit (inputs, latches with reset 0/1/free, optional
constraint, several properties) it runs hint_prep.py and compares every
verdict with exhaustive explicit-state reachability:
  - a REFUTED hint must be violated in some reachable state, and its trace
    must replay: it starts in an initial state, follows the transition
    relation, satisfies the constraints at every step and ends in a violation;
  - a PROVEN hint must hold in every reachable state;
  - the output file must keep the same reachable behaviour for the
    remaining outputs (checked by running the exhaustive check on it).

Usage: hint_prep_check.py [count] [first_seed]
Settings passed to hint_prep.py come from HINT_PREP_ARGS
(default "--runs 64 --steps 20 --bmc 4").
"""
import itertools
import os
import re
import random
import subprocess
import sys
import tempfile

EXTRA = os.environ.get("HINT_PREP_ARGS", "--runs 64 --steps 20 --bmc 4")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hint_prep import parse_aag, topo_ands   # noqa: E402


def gen(seed, path):
    r = random.Random(seed)
    I, L = r.randint(0, 2), r.randint(2, 6)
    lits = [2 * (k + 1) for k in range(I + L)]
    ands, nxt = [], I + L + 1
    for _ in range(r.randint(4, 20)):
        a, b = r.choice(lits) ^ r.randint(0, 1), r.choice(lits) ^ r.randint(0, 1)
        ands.append((2 * nxt, a, b)); lits.append(2 * nxt); nxt += 1
    pick = lambda: r.choice(lits + [0]) ^ r.randint(0, 1)
    latches = []
    for k in range(L):
        cur = 2 * (I + k + 1)
        rst = r.choice([0, 0, 1, cur])
        latches.append("%d %d %d" % (cur, pick(), rst))
    outs = [pick() for _ in range(r.randint(2, 7))]
    cons = [pick() | 0 for _ in range(r.choice([0, 0, 1]))]
    cons = [c for c in cons if c != 0]
    M = nxt - 1
    head = "aag %d %d %d %d %d" % (M, I, L, len(outs), len(ands))
    if cons:
        head += " 0 %d" % len(cons)
    lines = [head] + ["%d" % (2 * (k + 1)) for k in range(I)] + latches
    lines += ["%d" % o for o in outs] + ["%d" % c for c in cons]
    lines += ["%d %d %d" % g for g in ands]
    open(path, "w").write("\n".join(lines) + "\n")


def step_fn(aig):
    order = topo_ands(aig)
    def ev(state, inp):
        v = {0: 0}
        for (cur, _, _), x in zip(aig["latches"], state):
            v[cur >> 1] = x
        for lit, x in zip(aig["inputs"], inp):
            v[lit >> 1] = x
        val = lambda l: (v[l >> 1] if l > 1 else 0) ^ (l & 1)
        for lhs, a, b in order:
            v[lhs >> 1] = val(a) & val(b)
        return val
    return ev


def violated_set(aig):
    """Indices of properties that are violated in some constrained-reachable state."""
    ev = step_fn(aig)
    nin = len(aig["inputs"])
    choices = [[0] if r == 0 else [1] if r == 1 else [0, 1] for _, _, r in aig["latches"]]
    frontier = set(itertools.product(*choices))
    seen = set(frontier)
    bad = set()
    while frontier:
        new = set()
        for s in frontier:
            for inp in itertools.product([0, 1], repeat=nin):
                val = ev(s, inp)
                if not all(val(c) for c in aig["constraints"]):
                    continue
                for j, p in enumerate(aig["props"]):
                    if val(p):
                        bad.add(j)
                t = tuple(val(nx) for _, nx, _ in aig["latches"])
                if t not in seen:
                    seen.add(t); new.add(t)
        frontier = new
    return bad


def replay(aig, j, trace):
    ev = step_fn(aig)
    state = [int(c) for c in trace[0][0]]
    for (_, _, r), x in zip(aig["latches"], state):
        if r is not None and r != x:
            return "trace does not start in an initial state"
    for t, (lat, ins) in enumerate(trace):
        if [int(c) for c in lat] != state:
            return "trace step %d does not follow the transition relation" % t
        val = ev(state, [int(c) for c in ins])
        if not all(val(c) for c in aig["constraints"]):
            return "constraint fails at step %d" % t
        if t == len(trace) - 1:
            return None if val(aig["props"][j]) else "no violation at the last step"
        state = [val(nx) for _, nx, _ in aig["latches"]]


def parse_report(path):
    verdict, traces, cur = {}, {}, None
    for line in open(path):
        line = line.rstrip("\n")
        m = re.match(r"(property|hint) \d+: ", line)
        if m:
            j = int(line.split()[1].rstrip(":"))
            verdict[j] = line.split(": ", 1)[1].split()[0]
            cur = j if verdict[j] == "REFUTED" else None
            if cur is not None:
                traces[j] = []
        elif line.startswith("    step") and cur is not None:
            parts = line.split()
            lat = parts[3] if parts[3] != "-" else ""
            ins = parts[5] if parts[5] != "-" else ""
            traces[cur].append((lat, ins))
    return verdict, traces


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    first = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    tmp = tempfile.mkdtemp()
    stats = dict(REFUTED=0, PROVEN=0, candidate=0)
    fails = 0
    for seed in range(first, first + count):
        src, out, rep = (os.path.join(tmp, x) for x in ("in.aag", "out.aag", "rep.txt"))
        gen(seed, src)
        res = subprocess.run([sys.executable, os.path.join(HERE, "hint_prep.py"), src, out,
                              "--report", rep] + EXTRA.split(),
                             capture_output=True, text=True)
        if res.returncode != 0:
            print("seed %d: hint_prep failed: %s" % (seed, res.stdout + res.stderr)); fails += 1; continue
        aig = parse_aag(src)
        bad = violated_set(aig)
        verdict, traces = parse_report(rep)
        problems = []
        for j, v in verdict.items():
            stats[v] = stats.get(v, 0) + 1
            if v == "REFUTED":
                if j not in bad:
                    problems.append("prop %d refuted but never violated" % j)
                why = replay(aig, j, traces[j])
                if why:
                    problems.append("prop %d: %s" % (j, why))
            elif v == "PROVEN" and j in bad:
                problems.append("prop %d proven but violated" % j)
        # Output file: real property and candidates stay outputs; check they
        # are violated exactly when they were violated in the original.
        out_aig = parse_aag(out)
        kept = [j for j in sorted(verdict) if j == 0 or verdict[j] == "candidate"]
        out_bad = violated_set(out_aig)
        for k, j in enumerate(kept):
            if (k in out_bad) != (j in bad):
                problems.append("output file changes the verdict of prop %d" % j)
        if problems:
            fails += 1
            print("seed %d: %s" % (seed, "; ".join(problems)))
    print("checked %d circuits: refuted %d, proven %d, candidates %d, FAILURES %d"
          % (count, stats["REFUTED"], stats["PROVEN"], stats["candidate"], fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
