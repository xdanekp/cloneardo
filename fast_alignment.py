"""SIMD local alignment with linear-memory scoring and cropped traceback.

Parasail: Daily J. (2016), BMC Bioinformatics 17:81.
https://doi.org/10.1186/s12859-016-0930-z
"""
from dataclasses import dataclass
import re

import numpy as np
import parasail
from score_traceback import ScoreTraceback, affine_path_score


class AlignmentResourceLimit(ValueError):
    """One read exceeds the bounded native alignment workload."""


@dataclass
class AlignmentPath:
    reference: str
    read: str
    ref_start: int
    score: float
    strand: str
    read_start: int
    ambiguous: bool = False
    repetitive: bool = False
    endpoints_tied: bool | None = None


class FastAligner:
    # Trace storage is roughly one byte per cell, with SIMD padding. Scoring
    # keeps only a few rows, so long adapters no longer trigger a matrix limit.
    max_trace_cells = 32_000_000
    max_score_cells = 250_000_000

    def __init__(self, reference):
        self.reference = reference
        self.matrix = parasail.matrix_create("ACGTN", 20, -30)
        for index in range(self.matrix.size):
            self.matrix[4, index] = 0
            self.matrix[index, 4] = 0
        self.profile16 = parasail.profile_create_16(reference, self.matrix)
        self.profile32 = None

    def score(self, query):
        result = parasail.sw_scan_profile_16(self.profile16, query, 60, 1)
        if result.saturated:
            if self.profile32 is None:
                self.profile32 = parasail.profile_create_32(self.reference, self.matrix)
            result = parasail.sw_scan_profile_32(self.profile32, query, 60, 1)
        return result

    def has_tied_boundaries(self, query):
        """Check all optimal end/start cells before trusting one native path.

        With unique optimum cells in both directions, every optimal path has
        the same boundaries. Internal gap ties are checked separately by the
        caller. Bounded score tables make this check SIMD-fast as well.
        """
        if len(self.reference) * len(query) > self.max_trace_cells:
            return True  # request the bounded detailed check instead
        result = parasail.sw_table_scan_profile_16(self.profile16, query, 60, 1)
        if result.saturated:
            if self.profile32 is None:
                self.profile32 = parasail.profile_create_32(self.reference, self.matrix)
            result = parasail.sw_table_scan_profile_32(self.profile32, query, 60, 1)
        if np.count_nonzero(result.score_table == result.score) > 1:
            return True
        reversed_ref = self.reference[:result.end_query + 1][::-1]
        reversed_read = query[:result.end_ref + 1][::-1]
        del result
        beginning = parasail.sw_table_scan_16(reversed_ref, reversed_read, 60, 1, self.matrix)
        if beginning.saturated:
            beginning = parasail.sw_table_scan_32(reversed_ref, reversed_read, 60, 1, self.matrix)
        return np.count_nonzero(beginning.score_table == beginning.score) > 1

    def recover_paths(self, query, path):
        """Reuse one native table for canonical traceback and ambiguity checks."""
        if len(self.reference) * len(query) > 2_000_000:
            return None
        result = parasail.sw_table_diag_16(self.reference, query, 60, 1, self.matrix)
        if result.saturated:
            result = parasail.sw_table_diag_32(self.reference, query, 60, 1, self.matrix)
        if np.count_nonzero(result.score_table == result.score) > 1:
            path.endpoints_tied = True
            return None
        ref_end, read_end = result.end_query + 1, result.end_ref + 1
        tracer = ScoreTraceback(self.reference, query, result.score_table[:ref_end, :read_end])
        recovered = []
        try:
            for ref_text, read_text, ref_start, read_start in tracer.first_two(ref_end, read_end):
                score = affine_path_score(ref_text, read_text)
                if abs(score - path.score) > 1e-6:
                    return None
                recovered.append(AlignmentPath(ref_text, read_text, ref_start, score,
                                                path.strand, read_start))
        except (ValueError, IndexError):
            # Preserve the established path checker for any unsupported table.
            return None
        return recovered

    def align(self, forward, reverse):
        if not forward:
            return None
        if len(self.reference) * len(forward) > self.max_score_cells:
            raise AlignmentResourceLimit("Read exceeds the per-read alignment work budget.")
        sense = self.score(forward)
        antisense = self.score(reverse)
        result, query, strand = ((antisense, reverse, "antisense") if antisense.score > sense.score
                                 else (sense, forward, "sense"))
        if result.score <= 0:
            return None
        ambiguous = sense.score == antisense.score
        ref_end, read_end = result.end_query + 1, result.end_ref + 1

        # Reverse a prefix ending at the optimum to locate the beginning using
        # another linear-memory pass, before allocating any traceback matrix.
        reversed_ref = self.reference[:ref_end][::-1]
        reversed_read = query[:read_end][::-1]
        beginning = parasail.sw_scan_16(reversed_ref, reversed_read, 60, 1, self.matrix)
        if beginning.saturated:
            beginning = parasail.sw_scan_32(reversed_ref, reversed_read, 60, 1, self.matrix)
        ref_start = ref_end - beginning.end_query - 1
        read_start = read_end - beginning.end_ref - 1
        local_ref = self.reference[ref_start:ref_end]
        local_read = query[read_start:read_end]
        if len(local_ref) * len(local_read) > self.max_trace_cells:
            raise AlignmentResourceLimit("Aligned region exceeds the per-read traceback memory budget.")
        traced = parasail.sw_trace_scan_16(local_ref, local_read, 60, 1, self.matrix)
        if traced.saturated:
            traced = parasail.sw_trace_scan_32(local_ref, local_read, 60, 1, self.matrix)
        if beginning.score != result.score or traced.score != result.score:
            raise AlignmentResourceLimit("Could not recover a consistent bounded alignment path.")
        traceback = traced.traceback  # keep the native result alive while copying
        ref_text, read_text = traceback.query, traceback.ref
        ref_start += traced.end_query + 1 - (len(ref_text) - ref_text.count("-"))
        read_start += traced.end_ref + 1 - (len(read_text) - read_text.count("-"))

        # Repeated exact anchors can conceal alternative reference placements.
        # These rare candidates receive the existing ambiguity check separately.
        runs = list(re.finditer(r"\|+", traceback.comp))
        longest = max(runs, key=lambda match: match.end()-match.start(), default=None)
        repetitive = False
        if longest is not None:
            seed = ref_text[longest.start():longest.end()]
            if seed:
                first = self.reference.find(seed)
                repetitive = self.reference.find(seed, first + 1) >= 0
        return AlignmentPath(ref_text, read_text, ref_start, result.score / 10,
                             strand, read_start, ambiguous, repetitive)
