"""Ring circuit with designer hints added as extra outputs.

The ring is the same as tests/ring.py "safe": n latches, latch 1 starts at 1,
latch i+1 takes the value of latch i, latch 1 takes the value of latch n.
The property output is (latch1 AND latch2). Every hint "latches i and j are
never both set" becomes one more output (latch_i AND latch_j). The engine
already treats every output as bad, so it checks property and hints together.

Modes:
  adj     hints for all adjacent pairs (i, i+1) and (n, 1); together inductive
  adjgap  adj without one pair in the middle; true but NOT inductive together
  all     hints for all pairs i < j (except the property pair 1,2)
  false   adj plus one false hint: "latch n is never set" (fails at depth n-1)

Usage: python3 ringhint.py <n> <mode> <out.aag>
"""
import sys

n, mode, dst = int(sys.argv[1]), sys.argv[2], sys.argv[3]
if n < 3 or mode not in ("adj", "adjgap", "all", "false"):
    sys.exit("usage: ringhint.py <n>=3 adj|adjgap|all|false <out.aag>")

def lit(i):          # latch i (1-based) -> AIGER literal
    return 2 * i

if mode == "all":
    pairs = [(i, j) for i in range(1, n + 1) for j in range(i + 1, n + 1)]
else:
    pairs = [(i, i + 1) for i in range(1, n)] + [(1, n)]
    if mode == "adjgap":
        gap = n // 2
        pairs.remove((gap, gap + 1))
pairs = [p for p in pairs if p != (1, 2)]   # (1,2) is the property itself

ands = [(1, 2)] + pairs                     # first AND gate = property
M = n + len(ands)
outputs = [2 * (n + k + 1) for k in range(len(ands))]
if mode == "false":
    outputs.append(lit(n))                  # bad when latch n is set

L = ["aag %d 0 %d %d %d" % (M, n, len(outputs), len(ands))]
L.append("%d %d 1" % (lit(1), lit(n)))      # latch 1: next = latch n, reset 1
for i in range(1, n):
    L.append("%d %d" % (lit(i + 1), lit(i)))
L += ["%d" % o for o in outputs]
for k, (i, j) in enumerate(ands):
    L.append("%d %d %d" % (2 * (n + k + 1), lit(i), lit(j)))
open(dst, "w").write("\n".join(L) + "\n")
