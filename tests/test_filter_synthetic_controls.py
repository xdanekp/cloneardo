from pathlib import Path
import random
import tempfile
import unittest

from filter_synthetic_controls import Design, edit_interval, read_fastq, reverse_complement, select_read


class ExactControlFilteringTests(unittest.TestCase):
    def setUp(self):
        rng = random.Random(981)
        self.wt = ''.join(rng.choice('ACGT') for _ in range(240))
        self.deleted = self.wt[:120] + self.wt[121:]
        start, end = edit_interval(self.wt, self.deleted)
        self.designs = {'WT': Design('WT', self.wt, 120, 121),
                        'D1': Design('D1', self.deleted, start, end)}

    def test_exact_informative_read_passes_in_both_orientations(self):
        read = self.deleted[70:170]
        for sequence in (read, reverse_complement(read)):
            decision, match = select_read(sequence, 'D1', self.designs, [], 12)
            self.assertEqual(decision, 'keep')
            self.assertEqual(match[0], 'D1')

    def test_extra_base_change_is_not_corrected_or_accepted(self):
        read = self.deleted[70:170]
        changed = ('A' if read[0] != 'A' else 'C') + read[1:]
        self.assertEqual(select_read(changed, 'D1', self.designs, [], 12)[0], 'no_exact_expected_design_match')

    def test_wrong_control_and_nonspanning_fragments_are_rejected(self):
        self.assertEqual(select_read(self.wt[70:170], 'D1', self.designs, [], 12)[0], 'no_exact_expected_design_match')
        self.assertEqual(select_read(self.deleted[:70], 'D1', self.designs, [], 12)[0], 'does_not_span_edit_with_two_flanks')

    def test_ambiguous_design_assignment_is_rejected(self):
        duplicate = dict(self.designs, other=Design('other', self.deleted))
        self.assertEqual(select_read(self.deleted[70:170], 'D1', duplicate, [], 12)[0], 'also_matches_another_EMX1_design')

    def test_negative_control_uses_its_own_expected_sequence(self):
        junk = Design('junk', 'TCGACATG' * 20)
        self.assertEqual(select_read(junk.sequence, 'negative_control', self.designs, [junk], 12)[0], 'keep')
        self.assertEqual(select_read(self.wt, 'negative_control', self.designs, [junk], 12)[0], 'no_exact_negative_design_match')

    def test_wrapped_fastq_record_bytes_are_preserved(self):
        raw = b'@read1 metadata\r\nACTG\r\nACGT\r\n+read1 metadata\r\n@@@@\r\nIIII\r\n'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'read.fastq'
            path.write_bytes(raw)
            records = list(read_fastq(path))
        self.assertEqual(records, [('read1 metadata', 'ACTGACGT', raw)])

    def test_malformed_quality_is_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'bad.fastq'
            for raw in (b'@a\nACGT\n+\nIII', b'@a\nACGT\n+\nIIIII\n'):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    list(read_fastq(path))


if __name__ == '__main__':
    unittest.main()
