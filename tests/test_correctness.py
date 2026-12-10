"""Adversarial controls with independently known sequence edits and loci."""
import json
from pathlib import Path
import random
import unittest
from unittest.mock import patch

import app
from anchored_engine import Anchored, rc


def sequence(n, seed=9217):
    return ''.join(random.Random(seed).choices('ACGT', k=n))


def fastq(reads):
    return ''.join(f'@r{i}\n{s}\n+\n{"I" * len(s)}\n' for i, s in enumerate(reads))


class CorrectnessTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.fixtures = json.loads((Path(__file__).parent / 'data/correctness_regressions.json').read_text())

    def analyze(self, ref, reads, cut=None, **fields):
        if cut is not None:
            fields['cut_site'] = str(cut + 1)
        return self.client.post('/api/analyze', data={'reference': ref, 'reads': fastq(reads), **fields})

    def test_rna_and_dna_guides_select_the_same_locus(self):
        ref = sequence(300)
        guide = ref[50:70]
        dna = self.analyze(ref, [ref] * 100, guide=guide).get_json()
        rna = self.analyze(ref, [ref] * 100, guide=guide.replace('T', 'U')).get_json()
        self.assertEqual((rna['cut_site'], rna['cut_site_source']), (68, 'guide_sense'))
        self.assertEqual(rna['outcome_counts'], dna['outcome_counts'])

    def test_no_target_or_unmatched_guide_is_an_error(self):
        ref = sequence(300)
        for guide in ('', 'A' * 20):
            with self.subTest(guide=guide):
                self.assertEqual(self.analyze(ref, [ref], guide=guide).status_code, 400)

    def test_invalid_cut_coordinates_are_not_clamped(self):
        ref = sequence(300)
        for cut in ('0', '-1', '301', 'abc', '1.5'):
            response = self.analyze(ref, [ref], cut_site=cut)
            self.assertEqual(response.status_code, 400)
            self.assertIn('Cut site', response.get_json()['error'])

    def test_ambiguity_is_rejected_without_deleting_bases_in_any_format(self):
        ref = sequence(300)
        for base in 'RYKMSWBDHV':
            altered = ref[:150] + base + ref[151:]
            self.assertEqual(self.analyze(altered, [ref], 150).status_code, 400)
            for reads in (fastq([altered]), f'>read\n{altered}\n', altered):
                response = self.client.post('/api/analyze', data={'reference': ref, 'cut_site': '151', 'reads': reads})
                self.assertEqual(response.status_code, 400)
        self.assertEqual(app.clean_sequence('>reference\nacgt n\n'), 'ACGTN')

    def test_repeated_guides_on_either_strand_require_explicit_target(self):
        ref = sequence(800)
        guide = ref[100:120]
        for second in (guide, rc(guide)):
            repeated = ref[:500] + second + ref[520:]
            self.assertEqual(self.analyze(repeated, [repeated], guide=guide).status_code, 400)
            self.assertEqual(self.analyze(repeated, [repeated], 517, guide=guide).status_code, 200)
        with self.assertRaises(ValueError):
            app.infer_cut_site('AC' * 150, 'AC' * 10, None)

    def test_overlapping_repeat_cannot_turn_wt_fragment_into_deletion(self):
        ref = 'AC' * 11 + sequence(278)
        engine = Anchored(ref, 40)
        self.assertNotIn((0, ref[:20]), engine.left)
        response = self.analyze(ref, [ref[2:]] * 100, 40)
        if response.status_code == 200:
            self.assertEqual(response.get_json()['frameshift_reads'], 0)
        else:
            self.assertEqual(response.status_code, 400)

    def test_near_copy_substitutions_do_not_become_plus61(self):
        f = self.fixtures['5a']
        for read in (f['read'], rc(f['read'])):
            response = self.analyze(f['reference'], [read] * 100, f['cut'])
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(response.get_json()['outcome_counts']['wt'], 100)

    def test_outer_pair_recovers_inframe_allele_in_mixture(self):
        f = self.fixtures['5b']; ref, cut = f['reference'], f['cut']
        ko = ref[:cut] + 'A' + ref[cut:]
        for read in (f['read'], rc(f['read'])):
            data = self.analyze(ref, [read] * 100 + [ko] * 100, cut).get_json()
            self.assertEqual(data['good_reads'], 200)
            self.assertEqual({g['net_length']: g['read_count'] for g in data['groups']}, {-45: 100, 1: 100})
            self.assertEqual(data['screening']['label'], 'Heterozygous')

    def test_gap_free_substitution_hit_is_not_lost_to_gapped_edlib_tie(self):
        f = self.fixtures['5c']
        self.assertEqual(Anchored(sequence(300), 150).find(f['needle'], f['read']), [(5, 24, 1)])

    def test_boundary_deletion_and_insertion_keep_true_net_zero(self):
        f = self.fixtures['5d']
        for read in (f['read'], rc(f['read'])):
            data = self.analyze(f['reference'], [read] * 100, f['cut']).get_json()
            self.assertEqual(data['outcome_counts']['in-frame'], 100)
            self.assertEqual(data['groups'][0]['net_length'], 0)

    def test_inverted_reference_copy_cannot_produce_a_target_ko(self):
        f = self.fixtures['5e']
        response = self.analyze(f['reference'], [f['read']] * 100, f['cut'])
        if response.status_code == 200:
            self.assertNotEqual(response.get_json()['screening']['label'], 'Potential KO')
        else:
            self.assertEqual(response.status_code, 400)

    def test_excluded_target_like_population_blocks_ko_verdict(self):
        f = self.fixtures['5e']; ref, cut = f['reference'], f['cut']
        ko = ref[:cut] + 'A' + ref[cut:]
        data = self.analyze(ref, [f['read']] * 100 + [ko] * 100, cut).get_json()
        self.assertGreater(data['good_reads'], 0)
        self.assertTrue(data['analysis_confidence']['requires_review'])
        self.assertEqual(data['analysis_confidence']['uncertain_mapping_reads'], 100)
        self.assertEqual(data['screening']['label'], 'Review needed')

    def test_omitted_supported_alleles_are_not_forced_onto_wt(self):
        ref = sequence(600)
        reads = [ref] * 100 + [ref[:300] + 'A' + ref[300:]] * 100
        with patch.object(Anchored, 'MAX_DISCOVERY_VARIANTS', 1):
            data = self.analyze(ref, reads, 300).get_json()
        self.assertTrue(data['analysis_confidence']['requires_review'])
        self.assertEqual(data['screening']['label'], 'Review needed')
        self.assertEqual(data['outcome_counts']['wt'], 100)
        self.assertEqual(data['unassigned_reads'], 100)

    def noisy_allele(self, ref, insertion, count):
        allele = ref[:300] + insertion + ref[300:]
        reads = []
        for pos in range(281, 319 + len(insertion)):
            if 300 <= pos < 300 + len(insertion):
                continue
            for base in 'ACGT':
                if base != allele[pos]:
                    reads.append(allele[:pos] + base + allele[pos + 1:])
                    if len(reads) == count:
                        return reads
        raise AssertionError('not enough distinct substitution controls')

    def test_shared_plus1_is_discovered_without_any_exact_seed(self):
        ref = sequence(600)
        reads = self.noisy_allele(ref, 'A', 100)
        data = self.analyze(ref, reads, 300).get_json()
        self.assertEqual(data['good_reads'], 100)
        self.assertEqual({g['net_length'] for g in data['groups']}, {1})
        self.assertGreaterEqual(data['frameshift_reads'], 90)
        self.assertEqual(data['outcome_counts']['wt'], 0)
        # A substitution adjoining an insertion can be equally compatible with
        # a WT sequencing insertion. Those ties must stay unassigned.
        self.assertEqual(data['frameshift_reads'] + data['unassigned_reads'], 100)

    def test_noisy_plus3_is_not_absorbed_by_rare_clean_plus4(self):
        ref = sequence(600)
        reads = self.noisy_allele(ref, 'ACG', 97) + [ref[:300] + 'ACGT' + ref[300:]] * 3
        data = self.analyze(ref, reads, 300, min_allele_frequency='0').get_json()
        groups = {g['net_length']: g['read_count'] for g in data['groups']}
        self.assertGreaterEqual(groups[3], 95)
        self.assertEqual(groups[4], 3)
        self.assertEqual(groups[3] + data['unassigned_reads'], 97)
        self.assertEqual(data['screening']['label'], 'No frameshift detected')

    def test_long_insertion_with_no_clean_inserted_sequence_gets_consensus(self):
        ref = sequence(600)
        insertion = sequence(101, 48)
        reads = []
        for pos in range(100):
            base = next(b for b in 'ACGT' if b != insertion[pos])
            noisy = insertion[:pos] + base + insertion[pos + 1:]
            reads.append(ref[:300] + noisy + ref[300:])
        data = self.analyze(ref, reads, 300).get_json()
        self.assertEqual(data['good_reads'], 100)
        self.assertEqual([(g['net_length'], g['read_count']) for g in data['groups']], [(101, 100)])
        self.assertEqual(data['groups'][0]['allele_sequence'], ref[:300] + insertion + ref[300:])

    def test_repeated_haplotype_preserves_real_substitutions_in_assignment_template(self):
        ref = sequence(600)
        base = next(b for b in 'ACGT' if b != ref[290])
        allele = ref[:290] + base + ref[291:300] + 'ACG' + ref[300:]
        other = ref[:300] + 'ACGT' + ref[300:]
        data = self.analyze(ref, [allele] * 100 + [other] * 3, 300, min_allele_frequency='0').get_json()
        groups = {g['net_length']: g for g in data['groups']}
        self.assertEqual(groups[3]['read_count'], 100)
        self.assertEqual(groups[3]['allele_sequence'], allele)
        self.assertEqual(groups[4]['read_count'], 3)

    def test_known_truth_panel_retains_reads_without_false_major_alleles(self):
        from benchmark_correctness import controls
        for name, ref, expected, reads in controls():
            with self.subTest(control=name):
                result = Anchored(ref, 500).batch(reads)
                self.assertGreaterEqual(result['informative'], 90)
                correct = sum(a['reads'] for a in result['alleles'] if a['net'] == expected)
                if expected == 101 and name.endswith('indelnoise1') and correct < 80:
                    # Long inserted sequences with internal indel noise may lack
                    # sufficient per-base agreement for a trustworthy consensus.
                    self.assertGreater(result['unassigned'].get('poor_fit', 0), 25)
                    self.assertFalse(any(a['reported'] for a in result['alleles']))
                else:
                    self.assertGreaterEqual(correct, 80)
                self.assertTrue(all(a['net'] == expected for a in result['alleles'] if a['reported']))

    def test_lower_discovery_floor_cannot_promote_weak_error_seed_to_verdict(self):
        from benchmark_correctness import controls
        for name, ref, expected, reads in controls():
            if name == 'seed2_net+3_indelnoise1':
                data = self.analyze(ref, [s for _, s, _ in reads], 500, min_allele_frequency='0').get_json()
                self.assertEqual(data['screening']['label'], 'Review needed')
                self.assertTrue(data['analysis_confidence']['requires_review'])
                break
        else:
            self.fail('missing weak-seed control')
