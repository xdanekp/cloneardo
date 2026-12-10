"""Major-allele, input and display regressions from the second audit."""
import random
import unittest

import app
from anchored_engine import Anchored, rc, variant
from anchored_results import allele_display, screening_result
from test_correctness import sequence, fastq


class MediumCorrectnessTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.ref = sequence(600)

    def analyze(self, sequences, **fields):
        return self.client.post('/api/analyze', data={
            'reference': self.ref, 'cut_site': '301', 'reads': fastq(sequences), **fields})

    def test_no_call_target_bases_are_unassigned_not_an_inframe_allele(self):
        for size in (5, 10, 40):
            with self.subTest(size=size):
                read = self.ref[:280] + 'N' * size + self.ref[280 + size:]
                data = self.analyze([read] * 100).get_json()
                self.assertEqual(data['unassigned_reads'], 100)
                self.assertEqual(data['groups'], [])
                self.assertEqual(data['outcome_counts']['in-frame'], 0)
                self.assertEqual(data['analysis_confidence']['no_call_reads'], 100)
                self.assertEqual(data['screening']['label'], 'Review needed')

    def test_small_no_call_population_does_not_obscure_a_major_allele(self):
        ko = self.ref[:300] + 'A' + self.ref[300:]
        unknown = self.ref[:295] + 'N' * 10 + self.ref[305:]
        for n, label in ((4, 'Potential KO'), (5, 'Review needed')):
            data = self.analyze([ko] * (100 - n) + [unknown] * n).get_json()
            self.assertEqual(data['screening']['label'], label)
            self.assertEqual(data['frameshift_reads'], 100 - n)
            self.assertEqual(data['unassigned_reads'], n)

    def test_reference_no_calls_cannot_establish_a_definite_allele(self):
        reference = self.ref[:298] + 'NNNNN' + self.ref[303:]
        data = self.analyze([self.ref] * 100, reference=reference).get_json()
        self.assertEqual(data['unassigned_reads'], 100)
        self.assertEqual(data['screening']['label'], 'Review needed')
        display = allele_display(self.ref, 300, (298, 303, 'NNNNN'), 'unresolved')
        self.assertIsNone(display['events'])

    def test_cut_marker_stays_inside_deletion_spanning_the_cut(self):
        for start, stop, cut, column in ((140, 170, 150, 40), (500, 550, 532, 48)):
            view = allele_display(self.ref, cut, (start, stop, ''), 'in-frame')['alignment_view']
            self.assertEqual(view['cut_index'], column)
            self.assertEqual(view['reference'][column], self.ref[cut])
            self.assertEqual(view['allele'][view['cut_index']], '-')
        view = allele_display(self.ref, 300, (100, 103, ''), 'in-frame')['alignment_view']
        self.assertEqual(view['cut_index'], -1)  # Do not invent a cut at the preview edge.

    def test_bom_and_prefix_whitespace_keep_fastq_records_and_quality(self):
        for prefix in ('\ufeff', '  ', '\n \ufeff\n\t'):
            for q in (0, 2, 40):
                with self.subTest(prefix=repr(prefix), quality=q):
                    reads = ''.join(f'@r{i}\n{self.ref}\n+\n{chr(33+q)*600}\n' for i in range(5))
                    response = self.analyze([], reads=prefix + reads)
                    data = response.get_json()
                    self.assertEqual(data['parsed_reads'], 5)
                    self.assertEqual(data['quality_filtered_reads'], 5 if q == 40 else 0)
                    self.assertEqual(response.status_code, 200 if q == 40 else 400)

    def test_fasta_prefixes_do_not_change_reference_or_merge_records(self):
        for prefix in ('\ufeff', '  ', '\n \ufeff\n\t'):
            self.assertEqual(app.clean_sequence(prefix + '>reference\n' + self.ref), self.ref)
            with self.assertRaises(ValueError):
                app.clean_sequence(prefix + '>first\n' + self.ref[:300] + '\n  >second\n' + self.ref[300:])
        reads = app.parse_reads(' \ufeff>one\nACGT\n  >two\nTGCA\n')
        self.assertEqual([r.sequence for r in reads], ['ACGT', 'TGCA'])

    def test_integral_decimal_parameters_are_applied_not_defaulted(self):
        for value in ('1.0', '1e0'):
            data = self.analyze([self.ref] * 5, max_reads=value).get_json()
            self.assertEqual(data['analyzed_reads'], 1)
        data = self.analyze([self.ref] * 5, min_read_quality='20.0', cut_site='301.0').get_json()
        self.assertEqual(data['parameters']['min_read_quality'], 20)
        self.assertEqual(data['cut_site'], 301)
        response = self.analyze([self.ref] * 5, min_read_quality='5e1')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['quality_filtered_reads'], 0)

    def test_invalid_numeric_parameters_are_errors(self):
        for field in ('min_read_quality', 'max_reads', 'min_allele_frequency', 'cut_site'):
            for value in ('abc', 'nan', 'inf', '-1', '1e1000000'):
                self.assertEqual(self.analyze([self.ref], **{field: value}).status_code, 400)
        for field in ('min_read_quality', 'max_reads', 'cut_site'):
            self.assertEqual(self.analyze([self.ref], **{field: '1.2'}).status_code, 400)

    def test_pam_and_non20_guides_cannot_shift_automatic_target(self):
        guide = rc(self.ref[150:170])
        cut, strand = app.infer_cut_site(self.ref, guide, None)
        self.assertEqual((cut, strand), (153, 'guide_antisense'))
        for invalid in (guide + 'AGG', guide[:-1], self.ref[150:169]):
            with self.assertRaises(ValueError):
                app.infer_cut_site(self.ref, invalid, None)

    def test_homopolymer_indel_is_one_major_allele_across_read_lengths(self):
        ref = sequence(140) + 'A' * 25 + sequence(435, 19)
        allele = ref[:150] + ref[151:]
        reads = [allele, allele[80:240], rc(allele[100:260]), allele[60:300]]
        for population in ([r] * 100 for r in reads):
            result = Anchored(ref, 150).batch([(str(i), r, None) for i, r in enumerate(population)])
            self.assertEqual([(a['net'], a['reads']) for a in result['alleles']], [(-1, 100)])
        result = Anchored(ref, 150).batch([(str(i), r, None) for i, r in enumerate(reads * 25)])
        self.assertEqual(result['unassigned'], {})
        self.assertEqual([(a['net'], a['reads']) for a in result['alleles']], [(-1, 100)])

    def test_palindrome_is_not_directional_inversion_evidence(self):
        rng = random.Random(9217)
        seq = lambda n: ''.join(rng.choices('ACGT', k=n))
        half = seq(18)
        ref = seq(150) + half + rc(half) + seq(414)
        snp = next(b for b in 'ACGT' if b != ref[189])
        allele = ref[:149] + 'A' + ref[149:189] + snp + ref[190:]
        key = variant(ref, allele, 0)
        self.assertEqual(Anchored(ref, 150).describe(key)['effect'], 'frameshift')
        data = self.analyze([allele] * 100, reference=ref, cut_site='151').get_json()
        self.assertEqual(data['frameshift_reads'], 100)
        self.assertEqual(data['screening']['label'], 'Potential KO')

    def test_exact_decimal_frequency_includes_equal_but_not_lower_counts(self):
        ko = self.ref[:300] + 'A' + self.ref[300:]
        data = self.analyze([ko] * 342 + [self.ref] * 33, min_allele_frequency='8.8').get_json()
        self.assertEqual(data['hidden_reads'], 0)
        self.assertEqual(len(data['groups']), 2)
        self.assertEqual(screening_result(data['groups'], 375, 0, floor=8.8)['label'], 'Heterozygous')
        self.assertEqual(screening_result(data['groups'], 375, 0, floor=8.800000000000002)['label'], 'Potential KO')
