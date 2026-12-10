"""Two-sided target anchoring and supported-allele assignment.

Derived from the independently benchmarked prototype. Edlib (MIT) and
Biopython notices are retained in licenses/. No legacy-engine fallback.
"""

from collections import Counter
from difflib import SequenceMatcher
import math, time
from Bio.Align import PairwiseAligner
import edlib
from allele_thresholds import meets_fraction

COMP = str.maketrans("ACGTN", "TGCAN")


def rc(s):
    return s.translate(COMP)[::-1]


def variant(ref, query, start):
    a = 0
    while a < min(len(ref), len(query)) and ref[a] == query[a]:
        a += 1
    b = 0
    while b < min(len(ref), len(query)) - a and ref[-1 - b] == query[-1 - b]:
        b += 1
    return (
        start + a,
        start + len(ref) - b,
        query[a : len(query) - b if b else len(query)],
    )


class AnalysisDeadlineExceeded(RuntimeError):
    pass


class Anchored:
    MAX_READ_LENGTH = 250_000
    MAX_INNER_LENGTH = 20_000
    MAX_DISCOVERY_VARIANTS = 512

    def __init__(
        self,
        reference,
        cut,
        anchor_length=20,
        max_anchor_edits=1,
        strict200=False,
        near_gap=20,
    ):
        self.ref = reference
        self.cut = cut
        self.n = anchor_length
        self.k = max_anchor_edits
        self.strict200 = strict200
        self.near_gap = near_gap
        distances = list(range(near_gap, min(650, len(reference)), 10))
        self.left = []
        self.right = []
        self.ambiguous_anchors = [[], []]
        self.last_rejection = None
        reverse_reference = rc(reference)
        for d in distances:
            for target, p in [
                (self.left, cut - d - anchor_length),
                (self.right, cut + d),
            ]:
                if p >= 0 and p + anchor_length <= len(reference):
                    s = reference[p : p + anchor_length]
                    if (
                        "N" not in s
                        and max(Counter(s).values()) / anchor_length < 0.7
                    ):
                        # Competing sites within twice the read error budget can
                        # become indistinguishable after sequencing substitutions.
                        forward = self.substitution_hits(s, reference, 2 * self.k)
                        reverse = self.substitution_hits(s, reverse_reference, 2 * self.k)
                        if len(forward) == 1 and not reverse:
                            target.append((p, s))
                        else:
                            self.ambiguous_anchors[0 if target is self.left else 1].append((p, s))
        self.description = PairwiseAligner(
            mode="global",
            match_score=2,
            mismatch_score=-3,
            open_gap_score=-6,
            extend_gap_score=-0.1,
        )

    @staticmethod
    def substitution_hits(needle, sequence, budget, limit=2):
        """All gap-free Hamming matches (up to limit), including overlaps.

        At most k substitutions leave one of k+1 disjoint seeds intact. Seed
        searches run in native str.find; verification never uses an indel path.
        Exact hits do not hide competing one-substitution hits.
        """
        n = len(needle)
        candidates, hits = set(), []
        for part in range(budget + 1):
            lo, hi = part * n // (budget + 1), (part + 1) * n // (budget + 1)
            seed = needle[lo:hi]
            if not seed:
                raise ValueError("Anchor error budget must be smaller than its length.")
            found = sequence.find(seed)
            while found >= 0:
                start = found - lo
                if 0 <= start <= len(sequence) - n and start not in candidates:
                    candidates.add(start)
                    errors = sum(a != b for a, b in zip(needle, sequence[start:start + n]))
                    if errors <= budget:
                        hits.append((start, start + n - 1, errors))
                        if len(hits) >= limit:
                            return sorted(hits)
                found = sequence.find(seed, found + 1)
        return sorted(hits)

    def find(self, needle, s):
        hits = self.substitution_hits(needle, s, self.k)
        return hits if len(hits) == 1 else []

    def supported_hits(self, anchors, query, left):
        matches, seen = [], False
        for i, (p, anchor) in enumerate(anchors):
            hits = self.substitution_hits(anchor, query, self.k)
            seen |= bool(hits)
            if len(hits) == 1:
                matches.append((p, hits[0], i))
        supported = []
        for p, hit, index in matches:
            offset = hit[0] - p
            # A disjoint outer anchor confirms the boundary. This prevents an
            # anchor shifted across an edge indel from hiding that indel.
            corroborated = any(
                other[0] - q == offset and
                (p - q >= self.n if left else q - p >= self.n)
                for q, other, _ in matches)
            available = min(p, hit[0]) if left else min(
                len(self.ref) - p - self.n, len(query) - hit[1] - 1)
            if not corroborated and available < self.n:
                # Short reads and reference ends cannot supply a second anchor.
                # Verify all remaining outer context instead of requiring a
                # longer fragment or silently ignoring contradictory bases.
                if left:
                    r, q = self.ref[p-available:p], query[hit[0]-available:hit[0]]
                else:
                    r = self.ref[p+self.n:p+self.n+available]
                    q = query[hit[1]+1:hit[1]+1+available]
                corroborated = sum(a != b for a, b in zip(r, q)) <= available // 10
            if corroborated:
                supported.append((p, hit, index))
        return supported, seen

    def extract(self, s):
        s = s.upper()
        solutions, target_evidence = [], False
        self.last_rejection = "no_unique_anchor_pair"
        for strand, query in (("sense", s), ("antisense", rc(s))):
            left, left_seen = self.supported_hits(self.left, query, True)
            right, right_seen = self.supported_hits(self.right, query, False)
            target_evidence |= left_seen and right_seen
            pairs = [(li + ri, L, lh, R, rh) for L, lh, li in left
                     for R, rh, ri in right if rh[0] > lh[1]]
            if not pairs:
                # Reads from a repeated/inverted locus are not evidence of WT
                # or a target edit, but their loss must be visible to screening.
                if not target_evidence:
                    target_evidence = all(any(self.find(a, query) for _, a in side)
                                          for side in self.ambiguous_anchors)
                continue
            steps, L, lh, R, rh = min(pairs)
            offsets = {(hleft[0] - pleft, hright[0] - pright)
                       for rank, pleft, hleft, pright, hright in pairs if rank == steps}
            if len(offsets) != 1:
                # Equally proximal corroborated pairs disagree about placement.
                # Do not let tuple ordering choose a different biological edit.
                target_evidence = True
                continue
            core = query[lh[1] + 1:rh[0]]
            start, stop = L + self.n, R
            read_span, ref_span = rh[1] - lh[0] + 1, R + self.n - L
            if self.strict200 and (read_span > 200 or ref_span > 200):
                continue
            if len(core) > self.MAX_INNER_LENGTH:
                continue
            solutions.append(dict(
                strand=strand, start=start, stop=stop, core=core,
                key=variant(self.ref[start:stop], core, start),
                anchor_errors=lh[2] + rh[2], anchor_steps=steps,
                read_span=read_span, reference_span=ref_span,
                net=len(core) - (stop - start)))
        if len(solutions) != 1:
            if target_evidence or solutions:
                self.last_rejection = "uncertain_mapping"
            return None
        self.last_rejection = None
        return solutions[0]

    def describe(self, key):
        a, b, alt = key
        net = len(alt) - (b - a)
        if a == b and not alt:
            return dict(net=0, effect="wt", structural=False)
        if "N" in alt or "N" in self.ref[a:b]:
            return dict(net=net, effect="unresolved", structural=True)
        # Reverse-complement evidence is a flag, not a reconstruction of biological history.
        context = self.ref[max(0, a - 150):min(len(self.ref), b + 150)]
        reverse = rc(alt)
        match = SequenceMatcher(None, context, reverse, autojunk=False).find_longest_match() if len(alt) >= 30 else None
        # A palindrome (or a sequence present in both orientations) supplies no
        # directional evidence. Require a reverse-only matched segment.
        inv = match.size if match and match.size >= 30 and rc(reverse[match.b:match.b + match.size]) not in context else 0
        if inv >= 30:
            return dict(
                net=net, effect="unresolved", structural=True, reverse_match=inv
            )
        x = self.ref[a:b]
        if not x or not alt:
            gapped = True
        elif len(x) * len(alt) > 8_000_000:
            return dict(net=net, effect="unresolved", structural=True)
        else:
            al = self.description.align(x, alt)[0]
            gapped = "-" in al[0] or "-" in al[1]
        effect = "wt" if not gapped else "in-frame" if net % 3 == 0 else "frameshift"
        return dict(net=net, effect=effect, structural=False)

    def indel_evidence(self, key):
        """Pool a shared indel haplotype despite independent substitution noise.

        Construct a reference-relative sequence from the complete gap pattern,
        retaining insertions/deletions and restoring substituted reference bases.
        This is indel evidence, not a claim that the read has no substitutions.
        Structural sequences retain their original evidence; they are not forced
        into a simple-indel consensus. Canonical full sequences remove equivalent
        gap-position differences in repeats without merging different lengths.
        """
        a, b, alt = key
        original = self.ref[a:b]
        if not original or not alt:
            sequence = self.ref[:a] + alt + self.ref[b:]
        elif self.describe(key)["structural"]:
            return key
        else:
            alignment = self.description.align(original, alt)[0]
            restored = ''.join(y if x == '-' else x
                               for x, y in zip(alignment[0], alignment[1]) if y != '-')
            sequence = self.ref[:a] + restored + self.ref[b:]
        if sequence == self.ref:
            return (self.cut, self.cut, "")
        return variant(self.ref, sequence, 0)

    def insertion_consensuses(self, counts, minimum, check):
        """Recover substitution-noisy insertions without merging allele lengths.

        Only pure insertions at the same canonical boundary and of the same
        length are pooled. Every consensus base needs 80% support. Existing
        supported sequences remain separate candidates. This deliberately does
        not assemble arbitrary structures or collapse one-base-apart alleles.
        """
        buckets = {}
        for key, count in counts.items():
            a, b, alt = key
            if a == b and 4 <= len(alt) <= 2000:
                buckets.setdefault((a, len(alt)), []).append((alt, count))
        inferred = {}
        # Bound consensus work independently of the number of unique reads.
        ranked = sorted(buckets.items(), key=lambda item: (-sum(n for _, n in item[1]), item[0]))
        for (position, length), rows in ranked[:self.MAX_DISCOVERY_VARIANTS]:
            check()
            total = sum(n for _, n in rows)
            if total < max(3, minimum) or len(rows) < 3:
                continue
            # Equal-length strings may still contain compensating sequencing
            # indels. Exclude shifted strings from position-wise voting using a
            # bounded medoid neighbourhood; never pool different net lengths.
            representatives = sorted(rows, key=lambda row: (-row[1], row[0]))[:64]
            medoid = min(representatives, key=lambda row: (
                sum(n * sum(a != b for a, b in zip(row[0], alt))
                    for alt, n in representatives), row[0]))[0]
            coherent = [(alt, n) for alt, n in rows
                        if sum(a != b for a, b in zip(medoid, alt)) <= max(2, math.ceil(.12 * length))]
            coherent_total = sum(n for _, n in coherent)
            if coherent_total < max(3, minimum) or coherent_total < .6 * total:
                continue
            rows, total = coherent, coherent_total
            # Pure insertion strings can be counted without quadratic alignments.
            columns = [Counter() for _ in range(length)]
            for index, (alt, n) in enumerate(rows):
                if index % 64 == 0:
                    check()
                for column, base in zip(columns, alt):
                    column[base] += n
            best = [column.most_common(1)[0] for column in columns]
            if any(base == 'N' or n < .8 * total for base, n in best):
                continue
            consensus = ''.join(base for base, _ in best)
            key = variant(self.ref, self.ref[:position] + consensus + self.ref[position:], 0)
            inferred[key] = max(inferred.get(key, 0), total)
        return inferred

    def batch(self, records, min_frequency=0.05, progress=None, deadline=None):
        if not math.isfinite(min_frequency) or not 0 <= min_frequency <= 1:
            raise ValueError("Allele frequency must be between 0 and 1.")
        starttime = time.perf_counter()
        observed = []
        counts = Counter()
        parsed = 0
        rejected = Counter()
        extraction_cache = {}
        evidence_cache = {}

        def check():
            if deadline is not None and time.monotonic() >= deadline:
                raise AnalysisDeadlineExceeded("Analysis exceeded the time limit.")

        total = len(records)
        check()
        if progress:
            progress(0, total)
        for name, s, q in records:
            parsed += 1
            check()
            if progress and (parsed % 25 == 0 or parsed == total):
                progress(parsed, total)
            if len(s) > self.MAX_READ_LENGTH:
                rejected["resource"] += 1
                continue
            if q and (sum(q.encode("ascii")) - 33 * len(q)) / len(q) < 7:
                rejected["low_quality"] += 1
                continue
            if s not in extraction_cache:
                extracted = self.extract(s)
                extraction_cache[s] = (extracted, self.last_rejection)
            extracted, reason = extraction_cache[s]
            e = dict(extracted) if extracted is not None else None
            if e is None:
                rejected["no_unique_anchor_pair"] += 1
                if reason == "uncertain_mapping":
                    rejected["uncertain_mapping"] += 1
                continue
            e["name"] = name
            e["index"] = parsed
            e["no_call"] = "N" in e["core"] or "N" in self.ref[e["start"]:e["stop"]]
            observed.append(e)
            counts[e["key"]] += 1
        informative = len(observed)
        wt = (self.cut, self.cut, "")
        # Canonicalize exact WT independently of chosen outer anchors.
        for e in observed:
            if e["key"][0] == e["key"][1] and not e["key"][2]:
                e["key"] = wt
        counts = Counter(e["key"] for e in observed if not e["no_call"])
        for e in observed:
            check()
            if e["no_call"]:
                continue
            key = e["key"]
            if key not in evidence_cache:
                evidence_cache[key] = self.indel_evidence(key)
            e["indel_evidence"] = evidence_cache[key]
        evidence_counts = Counter(e["indel_evidence"] for e in observed if not e["no_call"])
        representatives = {}
        for key, count in counts.items():
            evidence = evidence_cache[key]
            previous = representatives.get(evidence)
            if previous is None or (-count, key) < (-counts[previous], previous):
                representatives[evidence] = key
        repeated_support = {key: counts[raw] for key, raw in representatives.items()}
        # Preserve discovery at the default 5% (and higher display thresholds).
        # Below 5%, look for rarer exact seeds before assigning noisy reads.
        # Minimum read support and assignment/anchor quality remain unchanged.
        discovery_frequency = min(min_frequency, 0.05)
        seed_frequency = discovery_frequency * 0.06
        minimum = max(
            1 if informative < 100 else 3, math.ceil(informative * seed_frequency)
        )
        variant_limit = (
            self.MAX_DISCOVERY_VARIANTS
            if discovery_frequency <= 32 * 0.05 / self.MAX_DISCOVERY_VARIANTS
            else min(
                self.MAX_DISCOVERY_VARIANTS, math.ceil(32 * 0.05 / discovery_frequency)
            )
        )
        # Removing substitutions pools more observations, but also pools rare
        # sequencing indels. Require the requested discovery frequency for these
        # pooled seeds; retain the lower original threshold for exact sequences.
        evidence_minimum = max(minimum, math.ceil(informative * discovery_frequency))
        consensus_support = self.insertion_consensuses(evidence_counts, evidence_minimum, check)
        discovery_counts = Counter({k: n for k, n in evidence_counts.items()
                                    if n >= evidence_minimum or repeated_support[k] >= minimum})
        for key, support in consensus_support.items():
            discovery_counts[key] = max(discovery_counts[key], support)
        ranked = sorted(discovery_counts.items(), key=lambda item: (-item[1], item[0]))
        candidates = [k for k, n in ranked[:variant_limit] if n >= minimum and k != wt]
        omitted_candidates = sum(
            n >= minimum and k != wt for k, n in ranked[variant_limit:]
        )
        candidate_evidence = [wt] + candidates
        # Preserve the sequence of an independently repeated raw haplotype.
        # Restoring substitutions is a discovery operation, not permission to
        # overwrite real bases in a known allele's assignment template.
        candidates = [wt] + [representatives[k] if repeated_support.get(k, 0) >= minimum else k
                             for k in candidates]
        selected_evidence = set(candidate_evidence)
        assigned = Counter()
        unassigned = Counter()
        details = []
        cache = {}
        for e in observed:
            check()
            signature = (e["start"], e["stop"], e["core"])
            if e["no_call"]:
                best, why, d = None, "no_call_bases", None
            elif signature in cache:
                best, why, d = cache[signature]
            else:
                fits = []
                limit = max(3, math.ceil(len(e["core"]) * 0.08))
                for j, k in enumerate(candidates):
                    # A supported haplotype omitted by the discovery cap must
                    # not be reassigned to WT or another known allele.
                    evidence = e["indel_evidence"]
                    if evidence in discovery_counts and evidence not in selected_evidence:
                        continue
                    a, b, alt = k
                    if k == wt:
                        target = self.ref[e["start"] : e["stop"]]
                    elif a < e["start"] or b > e["stop"]:
                        continue
                    else:
                        target = (
                            self.ref[e["start"] : a] + alt + self.ref[b : e["stop"]]
                        )
                    if abs(len(target) - len(e["core"])) > limit:
                        continue
                    d = edlib.align(
                        e["core"], target, mode="NW", task="distance", k=limit
                    )["editDistance"]
                    if d >= 0:
                        fits.append((d, j))
                fits.sort()
                best = None
                why = "poor_fit"
                d = None
                if fits:
                    d = fits[0][0]
                    if len(fits) > 1 and fits[1][0] == d:
                        why = "ambiguous_assignment"
                    else:
                        best = fits[0][1]
                        why = None
                cache[signature] = (best, why, d)
            if best is None:
                unassigned[why] += 1
            else:
                assigned[best] += 1
            details.append(
                dict(
                    index=e["index"],
                    name=e["name"],
                    strand=e["strand"],
                    candidate=best,
                    reason=why,
                    distance=d,
                    read_span=e["read_span"],
                    reference_span=e["reference_span"],
                    net=e["net"],
                )
            )
        alleles = []
        for j, n in assigned.most_common():
            k = candidates[j]
            description = self.describe(k)
            alleles.append(
                dict(
                    id=j,
                    key=k,
                    seed_exact_reads=counts[k],
                    seed_indel_reads=evidence_counts[candidate_evidence[j]],
                    consensus_support_reads=consensus_support.get(candidate_evidence[j], 0),
                    reads=n,
                    frequency=n / max(1, informative),
                    reported=meets_fraction(n, informative, min_frequency),
                    **description,
                )
            )
        check()
        return dict(
            parsed=parsed,
            informative=informative,
            rejected=dict(rejected),
            unassigned=dict(unassigned),
            alleles=alleles,
            seconds=time.perf_counter() - starttime,
            fast_window_reads=sum(
                e["read_span"] <= 200 and e["reference_span"] <= 200 for e in observed
            ),
            short_read_window_reads=sum(e["read_span"] <= 200 for e in observed),
            details=details,
            parameters=dict(
                discovery_policy="shared_indel_evidence_v2",
                anchor_length=self.n,
                near_gap=self.near_gap,
                max_anchor_edits=self.k,
                report_frequency=min_frequency,
                seed_minimum=minimum,
                indel_evidence_minimum=evidence_minimum,
                seed_frequency=seed_frequency,
                ranked_variant_limit=variant_limit,
                max_candidates=variant_limit + 1,
                candidates_considered=len(candidates),
                candidates_omitted=omitted_candidates,
                strict200=self.strict200,
            ),
        )
