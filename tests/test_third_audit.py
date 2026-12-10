import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from Bio.SeqFeature import SeqFeature, SimpleLocation
import app
from anchored_engine import Anchored, AnalysisDeadlineExceeded
from anchored_results import allele_display
from filter_synthetic_controls import feature_cut
from test_correctness import sequence, fastq


class ThirdAuditTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.ref = sequence(600)

    def test_api_oversized_inline_fields_return_json(self):
        for path in ('/api/analyze', '/api/analysis-jobs'):
            response = self.client.post(path, data={'reads': 'A' * 510000}, content_type='multipart/form-data')
            self.assertEqual(response.status_code, 413)
            self.assertTrue(response.is_json)
            self.assertIn('Upload reads', response.get_json()['error'])

    def test_api_rejects_multiple_files(self):
        for path in ('/api/analyze', '/api/analysis-jobs'):
            response = self.client.post(path, data={'fastq': [(io.BytesIO(b'ACGT'), 'a.fa'), (io.BytesIO(b'TGCA'), 'b.fa')]})
            self.assertEqual(response.status_code, 400)
            self.assertIn('one fastq file', response.get_json()['error'])

    def test_empty_invalid_fasta_records_and_wrong_fastq_titles_are_errors(self):
        for text in ('>empty\n>good\nACGT\n', '>good\nACGT\n>empty\n', '>empty\n \n', '>\nACGT\n',
                     '>bad\nRY\n>good\nACGT\n', '@name\nACGT\n+other\nIIII\n'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                app.parse_reads(text)
        self.assertEqual(len(app.parse_reads('@name details\nACGT\n+name details\nIIII\n')), 1)

    def test_timeout_keeps_last_reported_progress(self):
        progress = []
        def partial(engine, records, **kwargs):
            kwargs['progress'](3900, 4000)
            raise AnalysisDeadlineExceeded()
        with patch.object(Anchored, 'batch', partial), app.app.app_context():
            response = app.app.make_response(app.run_analysis(self.ref, '', fastq([self.ref]), {'cut_site': '301'},
                progress=lambda done, total: progress.append((done, total))))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(progress, [(3900, 4000)])
        self.assertEqual(response.get_json()['filter_breakdown']['processed'], 3900)
        self.assertTrue(response.get_json()['filter_breakdown']['incomplete'])

    def test_large_replacement_preview_does_not_claim_zero_indels(self):
        ref = sequence(4000)
        display = allele_display(ref, 2000, (200, 3200, sequence(3001, 21)), 'unresolved')
        self.assertEqual(display['net_length'], 1)
        self.assertIsNone(display['events'])
        self.assertIsNone(display['indel_size'])
        self.assertFalse(display['events_complete'])
        self.assertEqual(display['alignment_kind'], 'sequence_preview')

    def test_control_feature_cut_respects_strand(self):
        for strand, expected in ((1, 117), (-1, 103)):
            feature = SeqFeature(SimpleLocation(100, 120, strand=strand))
            self.assertEqual(feature_cut(feature), expected)

    def test_legacy_affine_flags_two_loci_despite_internal_gap_ties(self):
        locus = sequence(50, 901) + 'A' * 50 + sequence(70, 902)
        ref = locus + sequence(80, 999) + locus
        query = locus[:60] + locus[80:]
        result = app.affine_alignment(ref, query, 'sense', 'tied', 0, 75, 30)
        self.assertTrue(result.ambiguous_mapping)

    def test_templates_match_api_quality_range_and_focusable_scroll_regions(self):
        html = self.client.get('/').get_data(as_text=True)
        self.assertIn('value="7" min="0" max="93"', html)
        self.assertIn('class="chart-scroll" tabindex="0" role="region"', html)
        self.assertNotIn('github.com/xdanekp/crispeter', html)
        self.assertNotIn('github.com/xdanekp/crispeter', self.client.get('/about').get_data(as_text=True))
        self.assertIn('href="https://github.com/xdanekp/cloneardo"', html)
        with self.client.get('/license') as license_response:
            self.assertEqual(license_response.status_code, 200)
            self.assertIn('MIT License', license_response.get_data(as_text=True))

    def test_shipped_demo_contains_discovery_metadata(self):
        demo = json.loads(Path('static/demo-results.json').read_text(encoding='utf-8'))
        self.assertTrue(all(c['parameters']['allele_discovery']['discovery_policy'] for c in demo['clones']))
