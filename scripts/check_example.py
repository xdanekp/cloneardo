"""Validate the known example's biological calls, not just its read totals.

Usage: curl .../api/analyze-example | python scripts/check_example.py
"""
import json
import sys


def validate_example(data):
    expected = [(-1, 3, 'frameshift'), (0, 2, 'wt'), (2, 3, 'frameshift')]
    actual = sorted((g['net_length'], g['read_count'], g['effect']) for g in data.get('groups', []))
    if (data.get('parsed_reads') != 10 or data.get('good_reads') != 8
            or data.get('frameshift_reads') != 6 or actual != expected
            or data.get('outcome_counts') != {'wt': 2, 'in-frame': 0, 'frameshift': 6, 'unresolved': 0, 'unassigned': 0}):
        raise ValueError('Example analysis does not reproduce the expected WT, -1 and +2 allele calls.')


if __name__ == '__main__':
    validate_example(json.load(sys.stdin))
    print('Example allele calls verified.')
