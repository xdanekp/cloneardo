import copy
import unittest

from app import app
from scripts.check_example import validate_example


class DeploymentSmokeTests(unittest.TestCase):
    def test_example_gate_checks_allele_calls_and_rejects_all_wt_mutation(self):
        response = app.test_client().post('/api/analyze-example')
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        validate_example(data)
        broken = copy.deepcopy(data)
        broken['frameshift_reads'] = 0
        broken['outcome_counts'] = dict(wt=8, frameshift=0, **{'in-frame': 0, 'unresolved': 0, 'unassigned': 0})
        for group in broken['groups']:
            group.update(effect='wt', net_length=0)
        with self.assertRaises(ValueError):
            validate_example(broken)
