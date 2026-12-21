"""Ring plus counter: a design where hints are only partly inductive.

Ring: n latches, latch 1 starts at 1, the single token moves one place per
step (latch i+1 takes latch i, latch 1 takes latch n), as in tests/ring.py.
Counter: k bits, starts at 0, adds 2 (mod 2^k) in every step where latch 1
is set, so it only ever holds even values.

Property (one output, bad when 1):  (latch1 AND latch2)  OR  (counter == 1)
It is true, but not inductive even with the ring hints: from counter 2^k - 1
with latch 1 set the next counter value is 1. The model checker has to learn
that the counter stays even, so preprocessing cannot finish the proof.

Hints, extra outputs "latches i and j are never both set":
  base   none
  adj    all n adjacent pairs (i, i+1) and (n, 1); inductive on their own
  false  adj plus one false hint "latch n is never set" (fails at depth n-1)
Mixed hints (true but not all inductive), as real designers would write them:
  mixed  adj plus "counter is never 3" and "counter is never 7": the ring
         hints are inductive, the counter hints are true but not inductive
         (from 5 the counter can step to 7 as far as induction knows)
  gap    adj without the pair (n/2, n/2+1), plus the two counter hints:
         every hint is true, none is inductive, alone or together

Usage: python3 ringcnt.py <n> base|adj|false|mixed|gap <out.aag> [k=4]
"""
import sys

n, mode, dst = int(sys.argv[1]), sys.argv[2], sys.argv[3]
k = int(sys.argv[4]) if len(sys.argv) > 4 else 4
if n < 3 or k < 2 or mode not in ("base", "adj", "false", "mixed", "gap"):
    sys.exit("usage: ringcnt.py <n>=3 base|adj|false|mixed|gap <out.aag> [k>=3]")
if mode in ("mixed", "gap") and k < 3:
    sys.exit("mixed/gap need k >= 3 (counter value 7)")

ring = [2 * i for i in range(1, n + 1)]            # ring[i-1] = latch i
cnt = [2 * (n + b + 1) for b in range(k)]          # counter bit b (bit 0 = LSB)
nextvar = n + k + 1
ands = []

def AND(a, b):
    global nextvar
    lhs = 2 * nextvar
    nextvar += 1
    ands.append((lhs, a, b))
    return lhs

def OR(a, b):
    return AND(a ^ 1, b ^ 1) ^ 1

def XOR(a, b):
    return OR(AND(a, b ^ 1), AND(a ^ 1, b))

# counter next state: bit 0 unchanged, bits 1.. get +1 when latch 1 is set
cnext = [cnt[0]]
carry = ring[0]
for b in range(1, k):
    cnext.append(XOR(cnt[b], carry))
    carry = AND(cnt[b], carry)

# property: (latch1 AND latch2) OR counter == 1
is_one = cnt[0]
for b in range(1, k):
    is_one = AND(is_one, cnt[b] ^ 1)
outputs = [OR(AND(ring[0], ring[1]), is_one)]

def equals(v):
    lit = None
    for b in range(k):
        x = cnt[b] if (v >> b) & 1 else cnt[b] ^ 1
        lit = x if lit is None else AND(lit, x)
    return lit

if mode in ("adj", "false", "mixed", "gap"):
    pairs = [(i, i + 1) for i in range(1, n)] + [(1, n)]
    if mode == "gap":
        pairs.remove((n // 2, n // 2 + 1))
    outputs += [AND(ring[i - 1], ring[j - 1]) for i, j in pairs]
if mode == "false":
    outputs.append(ring[n - 1])
if mode in ("mixed", "gap"):
    outputs += [equals(3), equals(7)]

M = nextvar - 1
L = ["aag %d 0 %d %d %d" % (M, n + k, len(outputs), len(ands))]
L.append("%d %d 1" % (ring[0], ring[n - 1]))
for i in range(1, n):
    L.append("%d %d" % (ring[i], ring[i - 1]))
for b in range(k):
    L.append("%d %d" % (cnt[b], cnext[b]))
L += ["%d" % o for o in outputs]
L += ["%d %d %d" % g for g in ands]
open(dst, "w").write("\n".join(L) + "\n")
