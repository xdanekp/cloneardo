import unittest

from filter_synthetic_controls_local import event_haplotype, expected_target_indels


class LocalControlFilterTests(unittest.TestCase):
    def test_deletion_plus_extra_insertion_is_rejected_even_if_net_zero(self):
        reference = 'ACGTTAGCCATG'
        deletion = {'type': 'deletion', 'position': 5, 'size': 1, 'sequence': 'T'}
        extra = {'type': 'insertion', 'position': 9, 'size': 1, 'sequence': 'A'}
        expected = reference[:4] + reference[5:]
        self.assertTrue(expected_target_indels(reference, [deletion], expected, 1))
        self.assertFalse(expected_target_indels(reference, [deletion, extra], expected, 1))

    def test_repeated_base_gap_positions_are_equivalent(self):
        reference = 'CCGAAATCGG'
        expected = 'CCGAATCGG'
        for position in (4, 5, 6):
            event = {'type': 'deletion', 'position': position, 'size': 1, 'sequence': 'A'}
            self.assertTrue(expected_target_indels(reference, [event], expected, 1))

    def test_wrong_same_length_edit_is_rejected(self):
        reference = 'ACGTTAGCCATG'
        wrong = {'type': 'deletion', 'position': 8, 'size': 1, 'sequence': 'C'}
        expected = reference[:4] + reference[5:]
        self.assertFalse(expected_target_indels(reference, [wrong], expected, 1))

    def test_insertions_use_boundary_after_the_named_reference_base(self):
        reference = 'ACGTTAGCCATG'
        event = {'type': 'insertion', 'position': 5, 'size': 2, 'sequence': 'CG'}
        self.assertEqual(event_haplotype(reference, [event]), reference[:5] + 'CG' + reference[5:])

    def test_wt_keeps_no_indels_but_rejects_compensating_gap_calls(self):
        reference = 'CCGAAATCGG'
        self.assertTrue(expected_target_indels(reference, [], reference, 0))
        events = [{'type': 'deletion', 'position': 4, 'size': 1, 'sequence': 'A'},
                  {'type': 'insertion', 'position': 5, 'size': 1, 'sequence': 'A'}]
        self.assertFalse(expected_target_indels(reference, events, reference, 0))


if __name__ == '__main__':
    unittest.main()
