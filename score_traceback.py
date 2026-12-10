"""Recover the first two affine paths from an already computed local score table.

Scores are exact integers: match 20, mismatch -30, gap open -60, extension -1,
and wildcard N zero. Three-state traceback prefers match, deletion, insertion.
Only two paths are visited, irrespective of the number of tied alternatives.
"""
import numpy as np


class ScoreTraceback:
    def __init__(self, reference, query, scores):
        self.reference, self.query = reference, query
        self.h = scores
        self.rows, self.cols = scores.shape
        self.deletions, self.insertions = {}, {}

    def _h(self, row, col):
        return int(self.h[row - 1, col - 1]) if row > 0 and col > 0 else 0

    def _m(self, row, col):
        if row <= 0 or col <= 0:
            return 0
        a, b = self.reference[row - 1], self.query[col - 1]
        return max(0, self._h(row - 1, col - 1) + (0 if "N" in (a, b) else 20 if a == b else -30))

    def _d(self, row, col):
        if row <= 0 or col <= 0:
            return -1_000_000_000
        if col not in self.deletions:
            offsets = np.arange(self.rows, dtype=np.int32)
            values = np.zeros(self.rows, dtype=np.int32)
            values[1:] = self.h[:self.rows - 1, col - 1]
            values = np.maximum.accumulate(values + offsets) - offsets - 60
            self.deletions[col] = values
        return int(self.deletions[col][row - 1])

    def _i(self, row, col):
        if row <= 0 or col <= 0:
            return -1_000_000_000
        if row not in self.insertions:
            offsets = np.arange(self.cols, dtype=np.int32)
            values = np.zeros(self.cols, dtype=np.int32)
            values[1:] = self.h[row - 1, :self.cols - 1]
            values = np.maximum.accumulate(values + offsets) - offsets - 60
            self.insertions[row] = values
        return int(self.insertions[row][col - 1])

    def _matching_states(self, row, col, score):
        parents = []
        if self._m(row, col) == score:
            parents.append((0, row, col))
        # A gap state can never exceed the neighboring best score minus its
        # cheapest extension. Most matching columns need no gap calculation.
        if row > 0 and self._h(row - 1, col) - 1 >= score and self._d(row, col) == score:
            parents.append((1, row, col))
        if col > 0 and self._h(row, col - 1) - 1 >= score and self._i(row, col) == score:
            parents.append((2, row, col))
        return parents

    def _step(self, node):
        state, row, col = node
        if state == 0:
            value = self._m(row, col)
            if value <= 0:
                return None
            a, b = self.reference[row - 1], self.query[col - 1]
            score = value - (0 if "N" in (a, b) else 20 if a == b else -30)
            row, col = row - 1, col - 1
            parents = self._matching_states(row, col, score)
        elif state == 1:
            a, b = self.reference[row - 1], "-"
            score = self._d(row, col)
            row -= 1
            candidates = (self._m(row, col) - 60, self._d(row, col) - 1,
                self._i(row, col) - 60 if self._h(row, col - 1) - 61 >= score else -1_000_000_000)
            parents = [(kind, row, col) for kind, value in enumerate(candidates) if value == score]
        else:
            a, b = "-", self.query[col - 1]
            score = self._i(row, col)
            col -= 1
            candidates = (self._m(row, col) - 60,
                self._d(row, col) - 60 if self._h(row - 1, col) - 61 >= score else -1_000_000_000,
                self._i(row, col) - 1)
            parents = [(kind, row, col) for kind, value in enumerate(candidates) if value == score]
        if not parents:
            raise ValueError("Native score table has no consistent affine predecessor")
        return a, b, parents

    def first_two(self, ref_end, read_end):
        node = (0, ref_end, read_end)
        ref_rev, read_rev = [], []
        alternate = None
        while True:
            step = self._step(node)
            if step is None:
                break
            a, b, parents = step
            ref_rev.append(a)
            read_rev.append(b)
            if len(parents) > 1:
                # The next path first differs at the branch nearest the start.
                alternate = (len(ref_rev), parents[1])
            node = parents[0]
        first = ("".join(reversed(ref_rev)), "".join(reversed(read_rev)), node[1], node[2])
        if alternate is None:
            return [first]
        length, node = alternate
        ref_rev, read_rev = ref_rev[:length], read_rev[:length]
        while True:
            step = self._step(node)
            if step is None:
                break
            a, b, parents = step
            ref_rev.append(a)
            read_rev.append(b)
            node = parents[0]
        second = ("".join(reversed(ref_rev)), "".join(reversed(read_rev)), node[1], node[2])
        return [first, second]


def affine_path_score(reference, read):
    score = 0.0
    previous_gap = None
    for r, q in zip(reference, read):
        gap = "read" if q == "-" else "reference" if r == "-" else None
        score += (-0.1 if gap == previous_gap else -6) if gap else (0 if "N" in (r, q) else 2 if r == q else -3)
        previous_gap = gap
    return score
