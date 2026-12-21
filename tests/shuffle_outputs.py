"""Shuffle the order of the hint outputs of an ASCII AIGER file.

The first output (the property) stays first; outputs 2.. are permuted with
the given seed. Nothing else changes.

Usage: python3 shuffle_outputs.py <in.aag> <out.aag> <seed>
"""
import random
import sys

src, dst, seed = sys.argv[1], sys.argv[2], int(sys.argv[3])
lines = open(src).read().split("\n")
h = [int(x) for x in lines[0].split()[1:]]
I, L, O = h[1], h[2], h[3]
first = 1 + I + L
hints = lines[first + 1:first + O]
random.Random(seed).shuffle(hints)
lines[first + 1:first + O] = hints
open(dst, "w").write("\n".join(lines))
