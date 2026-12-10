import io
import json
from pathlib import Path
import random
import unittest
from unittest.mock import patch

import app
from anchored_engine import Anchored


def fastq(sequences):
    return "".join(f"@r{i}\n{s}\n+\n{'I' * len(s)}\n" for i, s in enumerate(sequences))


class AnchoredIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.fixture = json.loads(
            (Path(__file__).parent / "data/anchored_regressions.json").read_text()
        )
        self.reference = self.fixture["reference"]
        self.cut = self.fixture["cut"]

    def analyze(self, sequences, **extra):
        response = self.client.post(
            "/api/analyze",
            data={
                "reference": self.reference,
                "cut_site": str(self.cut + 1),
                "fastq": (io.BytesIO(fastq(sequences).encode()), "clone.fastq"),
                **extra,
            },
        )
        self.addCleanup(response.request.environ["wsgi.input"].close)
        self.assertEqual(response.status_code, 200, response.get_json())
        data = response.get_json()
        self.assertEqual(data["analysis_engine"], "anchored_edlib_v2")
        self.assertEqual(sum(data["outcome_counts"].values()), data["good_reads"])
        self.assertEqual(
            data["displayed_reads"] + data["hidden_reads"] + data["unassigned_reads"],
            data["good_reads"],
        )
        self.assertEqual(
            sum(g["sense_reads"] + g["antisense_reads"] for g in data["groups"]),
            data["displayed_reads"],
        )
        return data

    def test_y7_complete_deletion_and_insertion_are_ko_candidates(self):
        deletion = self.fixture["sequences"]["PLD3_Y_7.rawdata__length418"]
        insertion = self.reference[: self.cut] + "TT" + self.reference[self.cut :]
        data = self.analyze([deletion] * 60 + [app.reverse_complement(insertion)] * 40)
        self.assertEqual(
            {g["net_length"]: g["read_count"] for g in data["groups"]},
            {-212: 60, 2: 40},
        )
        self.assertEqual(data["screening"]["label"], "Potential KO")
        self.assertEqual(data["outcome_counts"]["frameshift"], 100)

    def test_y6_distinct_one_base_apart_alleles_are_not_merged(self):
        d6 = self.reference[: self.cut] + self.reference[self.cut + 6 :]
        d7 = self.reference[: self.cut] + self.reference[self.cut + 7 :]
        data = self.analyze([d6] * 50 + [d7] * 50, min_allele_frequency="60")
        self.assertEqual(data["groups"], [])
        self.assertEqual(data["hidden_reads"], 100)
        self.assertEqual(data["screening"]["label"], "Heterozygous")

    def test_y12_target_event_excludes_distal_homopolymer_difference(self):
        sequence = self.fixture["sequences"]["PLD3_Y_12.rawdata__length276"]
        data = self.analyze([sequence] * 50 + [app.reverse_complement(sequence)] * 50)
        self.assertEqual(data["groups"][0]["net_length"], -353)
        self.assertEqual(data["groups"][0]["effect"], "frameshift")

    def test_y8_inversion_like_sequence_is_not_a_frame_call(self):
        sequence = self.fixture["sequences"]["PLD3_Y_8.rawdata__length186"]
        data = self.analyze([sequence] * 100)
        self.assertEqual(data["unresolved_reads"], 100)
        self.assertEqual(data["frameshift_reads"], 0)
        self.assertEqual(data["screening"]["label"], "Review needed")
        self.assertEqual(data["groups"][0]["effect"], "unresolved")

    def test_equal_fit_remains_unassigned_and_is_not_wt(self):
        seq = (
            lambda base: self.reference[: self.cut] + base + self.reference[self.cut :]
        )
        data = self.analyze([seq("A")] * 100 + [seq("C")] * 100 + [seq("G")])
        self.assertEqual(data["good_reads"], 201)
        self.assertEqual(data["unassigned_reads"], 1)
        self.assertEqual(data["outcome_counts"]["wt"], 0)
        self.assertEqual(data["filter_breakdown"]["unassigned_ambiguous"], 1)

    def test_five_percent_threshold_is_not_rounded_up(self):
        insertion = self.reference[: self.cut] + "A" + self.reference[self.cut :]
        data = self.analyze([self.reference] * 1901 + [insertion] * 99)
        self.assertEqual(data["min_allele_frequency"], 5)
        self.assertEqual([g["effect"] for g in data["groups"]], ["wt"])
        self.assertEqual(data["hidden_reads"], 99)
        self.assertEqual(data["screening"]["label"], "WT-like")

    def test_anchor_errors_do_not_swallow_real_boundary_indels(self):
        engine = Anchored(self.reference, self.cut)
        for offset in (-30, -25, -20, -1, 0, 1, 19, 20, 25, 30):
            for size in (1, 3):
                pos = self.cut + offset
                sequence = self.reference[:pos] + self.reference[pos + size :]
                for read in (sequence, app.reverse_complement(sequence)):
                    with self.subTest(offset=offset, size=size):
                        self.assertEqual(engine.extract(read)["net"], -size)

    def test_minor_assigned_reads_remain_accounted_for(self):
        insertion = self.reference[: self.cut] + "A" + self.reference[self.cut :]
        data = self.analyze([insertion] * 100 + [self.reference] * 4)
        self.assertEqual(data["screening"]["label"], "Potential KO")
        self.assertEqual(data["hidden_reads"], 4)
        self.assertEqual(data["outcome_counts"]["wt"], 4)

    def test_bad_frequency_and_reference_are_rejected(self):
        response = self.client.post(
            "/api/analyze",
            data={
                "reference": self.reference,
                "cut_site": str(self.cut + 1),
                "reads": fastq([self.reference]),
                "min_allele_frequency": "nan",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Allele frequency", response.get_json()["error"])
        response = self.client.post(
            "/api/analyze",
            data={"reference": "A" * 20001, "cut_site": "601", "reads": fastq([self.reference])},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("20,000", response.get_json()["error"])

    def test_random_and_duplicate_anchors_do_not_make_wt_reads(self):
        rng = random.Random(184)
        engine = Anchored(self.reference, self.cut)
        for _ in range(50):
            self.assertIsNone(engine.extract("".join(rng.choices("ACGT", k=1000))))
        self.assertIsNone(engine.extract(self.reference * 2))

    def test_sync_upload_rejects_invalid_encoding(self):
        response = self.client.post(
            "/api/analyze",
            data={
                "reference": self.reference,
                "fastq": (io.BytesIO(b"\xff\xfe"), "invalid.fastq"),
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("UTF-8", response.get_json()["error"])

    def test_page_exposes_only_current_analysis_controls(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn('id="koAlleleThreshold"', html)
        self.assertIn('value="5"', html)
        for field in (
            "indel_window",
            "min_coverage",
            "min_identity",
            "min_local_identity",
            "engine",
        ):
            self.assertNotIn(f'name="{field}"', html)

    def test_lower_frequency_discovers_noisy_minor_allele_from_recurrent_seeds(self):
        allele = self.reference[: self.cut] + "ACGTT" + self.reference[self.cut :]
        noisy = []
        for position in range(self.cut - 18, self.cut - 1):
            replacement = next(base for base in "ACGT" if base != allele[position])
            noisy.append(allele[:position] + replacement + allele[position + 1 :])
        reads = [self.reference] * 1980 + [allele] * 3 + noisy
        baseline = self.analyze(reads)
        sensitive = self.analyze(reads, min_allele_frequency="1")
        self.assertEqual(baseline["parameters"]["allele_discovery"]["seed_minimum"], 6)
        self.assertEqual(baseline["unassigned_reads"], 20)
        self.assertEqual(sensitive["parameters"]["allele_discovery"]["seed_minimum"], 3)
        minor = next(g for g in sensitive["groups"] if g["net_length"] == 5)
        self.assertEqual((minor["read_count"], minor["seed_exact_reads"]), (20, 3))
        self.assertEqual(minor["allele_percentage"], 1)
        self.assertEqual(sensitive["unassigned_reads"], 0)
        self.assertEqual(sensitive["good_reads"], baseline["good_reads"])
        self.assertEqual(sensitive["screening"]["label"], "WT-like")
        self.assertEqual([g["effect"] for g in sensitive["screening_alleles"]], ["wt"])

    def test_low_frequency_expands_discovery_beyond_original_candidate_limit(self):
        reads = [self.reference] * 60
        for size in range(4, 44):
            allele = (
                self.reference[: self.cut] + "A" * size + self.reference[self.cut :]
            )
            reads.extend([allele] * 3)
        data = self.analyze(reads, min_allele_frequency="1")
        edited = [g for g in data["groups"] if g["effect"] != "wt"]
        self.assertEqual(len(edited), 40)
        self.assertTrue(all(g["read_count"] == 3 for g in edited))
        self.assertEqual(
            data["parameters"]["allele_discovery"]["ranked_variant_limit"], 160
        )
        with patch.object(Anchored, "MAX_DISCOVERY_VARIANTS", 4):
            bounded = self.analyze(reads, min_allele_frequency="1")
        self.assertGreater(
            bounded["parameters"]["allele_discovery"]["candidates_omitted"], 0
        )
        self.assertTrue(
            any("discovery limit" in warning for warning in bounded["warnings"])
        )

    def test_zero_frequency_keeps_minimum_read_support(self):
        allele = self.reference[: self.cut] + "ACGTT" + self.reference[self.cut :]
        data = self.analyze(
            [self.reference] * 1980 + [allele] * 2, min_allele_frequency="0"
        )
        policy = data["parameters"]["allele_discovery"]
        self.assertEqual(policy["seed_minimum"], 3)
        self.assertEqual(policy["ranked_variant_limit"], 512)
        self.assertEqual([g["effect"] for g in data["groups"]], ["wt"])
        self.assertEqual(data["unassigned_reads"], 2)

    def test_higher_reporting_floor_preserves_discovery_and_screening(self):
        allele = self.reference[: self.cut] + "ACGTT" + self.reference[self.cut :]
        baseline = self.analyze([self.reference] * 990 + [allele] * 10)
        raised = self.analyze(
            [self.reference] * 990 + [allele] * 10, min_allele_frequency="100"
        )
        self.assertEqual(baseline["outcome_counts"], raised["outcome_counts"])
        self.assertEqual(baseline["screening_alleles"], raised["screening_alleles"])
        for name in ("seed_minimum", "ranked_variant_limit"):
            self.assertEqual(
                baseline["parameters"]["allele_discovery"][name],
                raised["parameters"]["allele_discovery"][name],
            )
        self.assertEqual(raised["groups"], [])


if __name__ == "__main__":
    unittest.main()
