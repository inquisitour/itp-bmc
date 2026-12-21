#!/usr/bin/env python3
"""Independent check of an itp-bmc "Fixpoint reached!" certificate.

Usage: certify.py <model.aag> <certificate.txt>

The certificate describes R = init OR F1 OR ... OR Fm over the latches
(written by the engine when ITP_CERT is set). This script does not use any
engine code or MiniSat: it parses the ASCII AIGER file itself and asks CaDiCaL
(python-sat) three questions. All three must be unsatisfiable:

  1. init:        some initial state is outside R
  2. consecution: some state in R (with the constraints holding) steps outside R
  3. safety:      some state in R (with the constraints holding) makes an output
                  or bad property true (the property and every hint)

If all three are unsatisfiable, R contains every reachable state and no
reachable state violates any output, so the "proved" verdict is correct.

Exit code: 0 certified, 1 certificate invalid, 2 usage or parse error.
"""
import sys
from pysat.solvers import Cadical153


def parse_aag(path):
    toks = open(path).read().split("\n")
    head = toks[0].split()
    if not head or head[0] != "aag":
        raise ValueError("only ASCII AIGER ('aag') is supported")
    nums = [int(x) for x in head[1:]] + [0] * 9
    M, I, L, O, A, B, C, J, F = nums[:9]
    if J or F:
        raise ValueError("justice/fairness properties are not supported")
    pos = 1
    def take(n):
        nonlocal pos
        out = [toks[pos + i].split() for i in range(n)]
        pos += n
        return out
    inputs = [int(t[0]) for t in take(I)]
    latches = []
    for t in take(L):
        cur, nxt = int(t[0]), int(t[1])
        rst = int(t[2]) if len(t) > 2 else 0
        if rst not in (0, 1):
            rst = None                       # reset equal to itself: free
        latches.append((cur, nxt, rst))
    outputs = [int(t[0]) for t in take(O)]
    bads = [int(t[0]) for t in take(B)]
    constraints = [int(t[0]) for t in take(C)]
    ands = [tuple(int(x) for x in t[:3]) for t in take(A)]
    return dict(M=M, inputs=inputs, latches=latches, props=outputs + bads,
                constraints=constraints, ands=ands)


def parse_cert(path):
    disj, cur = [], None
    for line in open(path):
        w = line.split()
        if not w or w[0] in ("c", "disjuncts"):
            continue
        if w[0] == "F":
            cur = []
            disj.append(cur)
            continue
        lits = [int(x) for x in w]
        if lits[-1] != 0:
            raise ValueError("clause line must end with 0: " + line.strip())
        cur.append(lits[:-1])
    return disj


class Enc:
    """One copy of the circuit: input, latch and gate variables of one frame."""
    def __init__(self, aig):
        self.cls = []
        self.top = 1                         # variable 1 = constant TRUE
        self.cls.append([1])
        self.var = {}                        # AIGER variable -> CNF variable
        for lit in aig["inputs"]:
            self.var[lit >> 1] = self.new()
        for cur, _, _ in aig["latches"]:
            self.var[cur >> 1] = self.new()
        for lhs, _, _ in aig["ands"]:
            self.var[lhs >> 1] = self.new()
        for lhs, r0, r1 in aig["ands"]:
            o, a, b = self.lit(lhs), self.lit(r0), self.lit(r1)
            self.cls += [[-o, a], [-o, b], [o, -a, -b]]

    def new(self):
        self.top += 1
        return self.top

    def lit(self, aiglit):
        v = aiglit >> 1
        base = 1 if v == 0 else self.var[v]   # AIGER var 0 is constant FALSE
        pos = -base if v == 0 else base
        return -pos if aiglit & 1 else pos

    def add_in(self, set_lits, disj, aig):
        """Assert that the state given by set_lits (latch index -> CNF lit) is in R."""
        sels = [self.new() for _ in range(len(disj) + 1)]
        self.cls.append(sels[:])
        for i, (_, _, rst) in enumerate(aig["latches"]):
            if rst is not None:
                l = set_lits[i]
                self.cls.append([-sels[0], l if rst == 1 else -l])
        for j, Fj in enumerate(disj):
            for c in Fj:
                self.cls.append([-sels[j + 1]] + [self.cert_lit(x, set_lits) for x in c])

    def add_out(self, set_lits, disj, aig):
        """Assert that the state given by set_lits is NOT in R."""
        not_init = []
        for i, (_, _, rst) in enumerate(aig["latches"]):
            if rst is not None:
                l = set_lits[i]
                not_init.append(-l if rst == 1 else l)
        self.cls.append(not_init)            # empty clause if init is every state
        for Fj in disj:
            viol = []
            for c in Fj:
                a = self.new()
                viol.append(a)
                for x in c:
                    self.cls.append([-a, -self.cert_lit(x, set_lits)])
            self.cls.append(viol)            # empty clause if Fj is TRUE

    @staticmethod
    def cert_lit(x, set_lits):
        l = set_lits[abs(x) - 1]
        return -l if x < 0 else l


def unsat(cls):
    with Cadical153(bootstrap_with=cls) as s:
        return not s.solve()


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    try:
        aig = parse_aag(sys.argv[1])
        disj = parse_cert(sys.argv[2])
    except (OSError, ValueError, IndexError) as e:
        print("CERT ERROR:", e)
        return 2
    nl = len(aig["latches"])
    for Fj in disj:
        for c in Fj:
            if any(abs(x) < 1 or abs(x) > nl for x in c):
                print("CERT ERROR: latch index out of range")
                return 2

    def frame():
        e = Enc(aig)
        cur = [e.lit(c) for c, _, _ in aig["latches"]]
        nxt = [e.lit(n) for _, n, _ in aig["latches"]]
        cons = [[e.lit(c)] for c in aig["constraints"]]
        return e, cur, nxt, cons

    # 1. init: an initial state outside R
    e, cur, _, _ = frame()
    for i, (_, _, rst) in enumerate(aig["latches"]):
        if rst is not None:
            e.cls.append([cur[i] if rst == 1 else -cur[i]])
    e.add_out(cur, disj, aig)
    ok1 = unsat(e.cls)

    # 2. consecution: from R, under the constraints, one step leaves R
    e, cur, nxt, cons = frame()
    e.add_in(cur, disj, aig)
    e.cls += cons
    e.add_out(nxt, disj, aig)
    ok2 = unsat(e.cls)

    # 3. safety: a state in R, under the constraints, makes an output true
    e, cur, _, cons = frame()
    e.add_in(cur, disj, aig)
    e.cls += cons
    e.cls.append([e.lit(p) for p in aig["props"]])
    ok3 = unsat(e.cls) if aig["props"] else True

    if ok1 and ok2 and ok3:
        print("CERTIFIED (%d disjuncts, %d clauses)" % (len(disj), sum(len(F) for F in disj)))
        return 0
    failed = [n for n, ok in (("init", ok1), ("consecution", ok2), ("safety", ok3)) if not ok]
    print("CERT INVALID: " + ", ".join(failed))
    return 1


if __name__ == "__main__":
    sys.exit(main())
