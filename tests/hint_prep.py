#!/usr/bin/env python3
"""Preprocess designer hints before interpolation-based model checking.

Usage:
  hint_prep.py <model.aag> <out.aag> [--props N] [--runs R] [--steps S]
               [--bmc D] [--report FILE]

Input: an ASCII AIGER file whose first N properties (outputs, then bad
properties; default N = 1) are the real properties, and every further
property is a designer hint, written as "bad when the hint is violated".

The hints go through four stages, cheapest first:
  1. reset check       a hint false in some initial state is refuted
  2. random simulation R runs of S steps from reset, bit-parallel
  3. short BMC         exact search for violations up to depth D
  4. Houdini           the largest set of the remaining hints (with the
                       properties) that is inductive, found in one
                       incremental SAT solver

Every refuted hint comes with a trace from an initial state. Hints in the
Houdini set are proven invariants. The rest are candidates: true as far as
the search went, but not provable by induction on their own.

Output file: the same circuit, where proven hints become AIGER invariant
constraints (sound, because they hold in every reachable state) and only the
properties and the candidate hints remain as checked outputs. Refuted hints
are dropped. AIGER constraints follow the usual semantics: they must hold at
every step up to and including a bad state.

Needs python-sat (CaDiCaL). Exit code 0 on success, 2 on usage or parse error.
"""
import argparse
import random
import sys
from pysat.solvers import Cadical153


# ----------------------------------------------------------------- AIGER --

def parse_aag(path):
    lines = open(path).read().split("\n")
    head = lines[0].split()
    if not head or head[0] != "aag":
        raise ValueError("only ASCII AIGER ('aag') is supported")
    nums = [int(x) for x in head[1:]] + [0] * 9
    M, I, L, O, A, B, C, J, F = nums[:9]
    if J or F:
        raise ValueError("justice/fairness properties are not supported")
    pos = 1
    def take(n):
        nonlocal pos
        out = [lines[pos + i].split() for i in range(n)]
        pos += n
        return out
    inputs = [int(t[0]) for t in take(I)]
    latches = []
    for t in take(L):
        cur, nxt = int(t[0]), int(t[1])
        rst = int(t[2]) if len(t) > 2 else 0
        latches.append((cur, nxt, rst if rst in (0, 1) else None))
    outputs = [int(t[0]) for t in take(O)]
    bads = [int(t[0]) for t in take(B)]
    constraints = [int(t[0]) for t in take(C)]
    ands = [tuple(int(x) for x in t[:3]) for t in take(A)]
    return dict(M=M, inputs=inputs, latches=latches, props=outputs + bads,
                constraints=constraints, ands=ands)


def write_aag(path, aig, props, constraints):
    head = "aag %d %d %d %d %d" % (aig["M"], len(aig["inputs"]), len(aig["latches"]),
                                   len(props), len(aig["ands"]))
    L = [head + (" 0 %d" % len(constraints) if constraints else "")]
    L += ["%d" % i for i in aig["inputs"]]
    for cur, nxt, rst in aig["latches"]:
        L.append("%d %d %d" % (cur, nxt, cur if rst is None else rst))
    L += ["%d" % p for p in props]
    L += ["%d" % c for c in constraints]
    L += ["%d %d %d" % g for g in aig["ands"]]
    L += ["c", "written by tests/hint_prep.py"]
    open(path, "w").write("\n".join(L) + "\n")


def topo_ands(aig):
    """AND gates in an order where inputs come before outputs."""
    gate = {lhs >> 1: (lhs, r0, r1) for lhs, r0, r1 in aig["ands"]}
    order, state = [], {}
    for v in gate:
        if v in state:
            continue
        stack = [(v, False)]
        while stack:
            u, done = stack.pop()
            if done:
                state[u] = 2
                order.append(gate[u])
                continue
            if state.get(u) == 2:
                continue
            if state.get(u) == 1:
                raise ValueError("combinational cycle in AND gates")
            state[u] = 1
            stack.append((u, True))
            for r in gate[u][1:]:
                w = r >> 1
                if w in gate and state.get(w) != 2:
                    stack.append((w, False))
    return order


# ------------------------------------------------------------ simulation --

def simulate(aig, order, nprops, runs, steps, refuted, rng):
    """Bit-parallel random simulation: one bit per run."""
    MASK = (1 << runs) - 1
    def val(v, lit):
        x = v[lit >> 1] if lit > 1 else 0
        return x ^ MASK if lit & 1 else x
    lat = []
    for cur, _, rst in aig["latches"]:
        lat.append(0 if rst == 0 else MASK if rst == 1 else rng.getrandbits(runs))
    alive = MASK
    hist = []                                    # per step: (latch ints, input ints)
    todo = [j for j in range(len(aig["props"])) if j not in refuted]
    for t in range(steps):
        v = {0: 0}
        for (cur, _, _), x in zip(aig["latches"], lat):
            v[cur >> 1] = x
        ins = [rng.getrandbits(runs) for _ in aig["inputs"]]
        for lit, x in zip(aig["inputs"], ins):
            v[lit >> 1] = x
        for lhs, r0, r1 in order:
            v[lhs >> 1] = val(v, r0) & val(v, r1)
        hist.append((lat, ins))
        for c in aig["constraints"]:
            alive &= val(v, c)
        if not alive:
            break
        for j in list(todo):
            hit = val(v, aig["props"][j]) & alive
            if hit:
                r = (hit & -hit).bit_length() - 1      # lowest run that hit
                trace = [(bits(l, r), bits(i, r)) for l, i in hist]
                refuted[j] = ("simulation", t, trace)
                todo.remove(j)
        if not todo:
            break
        lat = [val(v, nxt) for _, nxt, _ in aig["latches"]]


def bits(ints, r):
    return "".join("1" if (x >> r) & 1 else "0" for x in ints)


# -------------------------------------------------------------- SAT side --

class Frames:
    """Unrolled copies of the circuit in one incremental CaDiCaL instance."""
    def __init__(self, aig, order, solver):
        self.aig, self.order, self.s = aig, order, solver
        self.top = 1
        self.s.add_clause([1])                   # variable 1 is TRUE
        self.frames = []

    def new(self):
        self.top += 1
        return self.top

    def add_frame(self, latch_lits=None):
        """Add a time frame; latch values given, or fresh variables."""
        aig = self.aig
        v = {}
        if latch_lits is None:
            latch_lits = [self.new() for _ in aig["latches"]]
        for (cur, _, _), l in zip(aig["latches"], latch_lits):
            v[cur >> 1] = l
        ins = [self.new() for _ in aig["inputs"]]
        for lit, x in zip(aig["inputs"], ins):
            v[lit >> 1] = x
        f = dict(v=v, latches=latch_lits, inputs=ins)
        for lhs, r0, r1 in self.order:
            o, a, b = self.new(), self.lit(f, r0), self.lit(f, r1)
            v[lhs >> 1] = o
            self.s.add_clause([-o, a]); self.s.add_clause([-o, b]); self.s.add_clause([o, -a, -b])
        f["next"] = [self.lit(f, nxt) for _, nxt, _ in aig["latches"]]
        self.frames.append(f)
        return f

    @staticmethod
    def lit(f, aiglit):
        x = -1 if aiglit >> 1 == 0 else f["v"][aiglit >> 1]
        return -x if aiglit & 1 else x

    def trace(self, model, upto):
        val = set(l for l in model if l > 0)
        def b(l):
            return "1" if (l > 0 and l in val) or (l < 0 and -l not in val) else "0"
        return [("".join(b(l) for l in f["latches"]), "".join(b(i) for i in f["inputs"]))
                for f in self.frames[:upto + 1]]


def bmc(aig, order, depth, refuted, frame0_only=False, start=None):
    """Find violations of not-yet-refuted properties up to `depth`."""
    s = Cadical153()
    fr = Frames(aig, order, s)
    f = fr.add_frame()
    for l, (_, _, rst) in zip(f["latches"], aig["latches"]):
        if rst is not None:
            s.add_clause([l if rst == 1 else -l])
    for t in range(depth + 1):
        if t > 0:
            f = fr.add_frame(fr.frames[-1]["next"])
        for c in aig["constraints"]:
            s.add_clause([fr.lit(f, c)])
        while True:
            todo = [j for j in range(len(aig["props"])) if j not in refuted]
            if not todo:
                s.delete()
                return
            g = fr.new()
            s.add_clause([-g] + [fr.lit(f, aig["props"][j]) for j in todo])
            if not s.solve(assumptions=[g]):
                s.add_clause([-g])
                break
            model = s.get_model()
            mset = set(model)
            tr = fr.trace(model, t)
            for j in todo:
                if fr.lit(f, aig["props"][j]) in mset:
                    refuted[j] = ("reset check" if t == 0 else "BMC", t, tr)
            s.add_clause([-g])
        if frame0_only:
            break
    s.delete()


def houdini(aig, order, cands):
    """Largest subset of `cands` (property indices) whose 'never bad' is inductive.

    All candidates already hold in every initial state (reset check). One
    solver: frame A (any state, constraints hold) and frame B (its successor).
    A candidate is assumed at A through an activation literal; each round
    asks whether some active candidate is violated at B, and drops every
    candidate the counterexample violates.
    """
    s = Cadical153()
    fr = Frames(aig, order, s)
    A = fr.add_frame()
    B = fr.add_frame(A["next"])
    for c in aig["constraints"]:
        s.add_clause([fr.lit(A, c)])
        s.add_clause([fr.lit(B, c)])
    act, viol = {}, {}
    for j in cands:
        act[j], viol[j] = fr.new(), fr.new()
        s.add_clause([-act[j], -fr.lit(A, aig["props"][j])])   # j holds at A
        s.add_clause([-viol[j], fr.lit(B, aig["props"][j])])   # j fails at B
    active = list(cands)
    rounds = 0
    while active:
        rounds += 1
        g = fr.new()
        s.add_clause([-g] + [viol[j] for j in active])
        if not s.solve(assumptions=[g] + [act[j] for j in active]):
            s.add_clause([-g])
            break
        mset = set(s.get_model())
        drop = [j for j in active if fr.lit(B, aig["props"][j]) in mset]
        active = [j for j in active if j not in drop]
        s.add_clause([-g])
    s.delete()
    return active, rounds


# ------------------------------------------------------------------ main --

def main():
    ap = argparse.ArgumentParser(description="Preprocess designer hints (see module doc).")
    ap.add_argument("model"); ap.add_argument("out")
    ap.add_argument("--props", type=int, default=1, help="number of real properties (first ones)")
    ap.add_argument("--runs", type=int, default=1000)
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--bmc", type=int, default=10, help="BMC depth")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--report", default=None)
    a = ap.parse_args()
    try:
        aig = parse_aag(a.model)
        order = topo_ands(aig)
    except (OSError, ValueError, IndexError) as e:
        print("PREP ERROR:", e)
        return 2
    P = a.props
    n = len(aig["props"])
    if P < 0 or P > n:
        print("PREP ERROR: --props larger than the number of properties")
        return 2
    hints = list(range(P, n))
    refuted = {}                                    # index -> (stage, depth, trace)

    bmc(aig, order, 0, refuted, frame0_only=True)                    # 1
    simulate(aig, order, P, a.runs, a.steps, refuted, random.Random(a.seed))  # 2
    bmc(aig, order, a.bmc, refuted)                                  # 3
    cands = [j for j in range(n) if j not in refuted]
    proven, rounds = houdini(aig, order, cands)                      # 4

    prop_proven = [j for j in range(P) if j in proven]
    prop_failed = [j for j in range(P) if j in refuted]
    hint_proven = [j for j in hints if j in proven]
    hint_cand = [j for j in hints if j not in refuted and j not in proven]
    hint_ref = [j for j in hints if j in refuted]

    out_props = [aig["props"][j] for j in range(P)] + [aig["props"][j] for j in hint_cand]
    out_cons = aig["constraints"] + [aig["props"][j] ^ 1 for j in hint_proven]
    write_aag(a.out, aig, out_props, out_cons)

    R = []
    R.append("hint preprocessing: %s" % a.model)
    R.append("settings: %d simulation runs x %d steps, BMC depth %d, seed %d"
             % (a.runs, a.steps, a.bmc, a.seed))
    R.append("properties: %d   hints: %d" % (P, len(hints)))
    R.append("hints refuted: %d   proven (inductive set): %d   candidates: %d   Houdini rounds: %d"
             % (len(hint_ref), len(hint_proven), len(hint_cand), rounds))
    if prop_failed:
        R.append("PROPERTY FAILS: %s (see trace below)" % prop_failed)
    elif prop_proven and len(prop_proven) == P:
        R.append("property already proven: inductive together with the proven hints")
    R.append("output %s: %d checked outputs (properties + candidates), %d constraints (%d original + %d proven hints)"
             % (a.out, len(out_props), len(out_cons), len(aig["constraints"]), len(hint_proven)))
    for j in range(n):
        kind = "property" if j < P else "hint"
        if j in refuted:
            stage, depth, tr = refuted[j]
            R.append("%s %d: REFUTED by %s at depth %d" % (kind, j, stage, depth))
            for t, (lat, ins) in enumerate(tr):
                R.append("    step %d: latches %s inputs %s" % (t, lat or "-", ins or "-"))
        elif j in proven:
            R.append("%s %d: PROVEN (in the inductive set)" % (kind, j))
        else:
            R.append("%s %d: candidate (not refuted, not inductive with the others)" % (kind, j))
    text = "\n".join(R)
    if a.report:
        open(a.report, "w").write(text + "\n")
    head = next(i for i, l in enumerate(R) if l.startswith("output "))
    print("\n".join(R[:head + 1]))
    for l in R[head + 1:]:
        if "REFUTED" in l:
            print(l)
    return 0


if __name__ == "__main__":
    sys.exit(main())
