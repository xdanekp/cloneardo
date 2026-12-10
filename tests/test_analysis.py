import io
from itertools import islice
import json
import random
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import app as program
from anchored_engine import Anchored


def sequence(length, seed=19):
    rng = random.Random(seed)
    return "".join(rng.choice("ACGT") for _ in range(length))


def fastq(reads, quality="I"):
    return "".join(f"@read_{index}\n{read}\n+\n{quality * len(read)}\n"
                   for index, read in enumerate(reads))


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.client = program.app.test_client()
        self.reference = sequence(1200)
        self.cut = 600

    def analyze(self, reads, **parameters):
        return self.client.post("/api/analyze", data={
            "reference": self.reference, "cut_site": str(self.cut + 1),
            "reads": fastq(reads), **{key: str(value) for key, value in parameters.items()}})

    def test_original_fixture_counts_and_strands(self):
        response = self.client.post("/api/analyze-example")
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["good_reads"], 8)
        self.assertEqual(result["frameshift_reads"], 6)
        self.assertEqual({group["net_length"]: group["reads"] for group in result["groups"]},
                         {0: 2, -1: 3, 2: 3})
        self.assertEqual(sum(group["antisense_reads"] for group in result["groups"]), 2)

    def test_deletions_crossing_window_and_old_alignment_crop(self):
        for length in (1, 80, 401, 800):
            with self.subTest(length=length):
                start = self.cut - length // 2
                read = self.reference[:start] + self.reference[start + length:]
                result = self.analyze([read, program.reverse_complement(read)])
                self.assertEqual(result.status_code, 200, result.get_json())
                groups = result.get_json()["groups"]
                self.assertEqual(len(groups), 1)
                self.assertEqual(groups[0]["net_length"], -length)
                self.assertEqual(groups[0]["reads"], 2)
                self.assertEqual(groups[0]["antisense_reads"], 1)

    def test_half_insertion_half_wt_are_both_reported(self):
        insertion = self.reference[:self.cut] + "AC" + self.reference[self.cut:]
        response = self.analyze([insertion, self.reference] * 5)
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["outcome_counts"], {"wt": 5, "in-frame": 0, "frameshift": 5, "unassigned": 0, "unresolved": 0})
        self.assertEqual({g["effect"]: g["allele_percentage"] for g in result["groups"]},
                         {"wt": 50, "frameshift": 50})
        self.assertEqual(result["hidden_reads"], 0)
        self.assertEqual(result["displayed_reads"], 10)

    def test_outcomes_include_alleles_hidden_by_frequency_threshold(self):
        insertion = self.reference[:self.cut] + "AC" + self.reference[self.cut:]
        in_frame = self.reference[:self.cut] + self.reference[self.cut + 3:]
        reads = [insertion] * 2 + [in_frame, self.reference]
        for threshold, displayed in ((0, 4), (30, 2), (100, 0)):
            with self.subTest(threshold=threshold):
                response = self.analyze(reads, min_allele_frequency=threshold)
                self.assertEqual(response.status_code, 200)
                result = response.get_json()
                self.assertEqual(result["outcome_counts"], {"wt": 1, "in-frame": 1, "frameshift": 2, "unassigned": 0, "unresolved": 0})
                self.assertEqual(result["displayed_reads"], displayed)
                self.assertEqual(result["hidden_reads"], 4 - displayed)
                self.assertEqual(sum(g["read_count"] for g in result["groups"]), displayed)
                self.assertEqual(sum(result["outcome_counts"].values()), result["good_reads"])

    def test_major_allele_evidence_is_not_hidden_by_display_threshold(self):
        frameshift = self.reference[:self.cut] + self.reference[self.cut + 7:]
        in_frame = self.reference[:self.cut] + self.reference[self.cut + 6:]
        result = self.analyze([frameshift] * 55 + [in_frame] * 45,
                              min_allele_frequency=60).get_json()
        self.assertEqual(result["groups"], [])
        self.assertEqual([(g["effect"], g["net_length"], g["read_count"])
                          for g in result["screening_alleles"]],
                         [("frameshift", -7, 55), ("in-frame", -6, 45)])
        self.assertEqual(result["outcome_counts"], {"wt": 0, "in-frame": 45, "frameshift": 55, "unassigned": 0, "unresolved": 0})

    def test_excluded_reads_are_not_counted_as_wt(self):
        insertion = self.reference[:self.cut] + "AC" + self.reference[self.cut:]
        response = self.analyze([insertion, self.reference[:self.cut - 50]])
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["parsed_reads"], 2)
        self.assertEqual(result["good_reads"], 1)
        self.assertEqual(result["outcome_counts"], {"wt": 0, "in-frame": 0, "frameshift": 1, "unassigned": 0, "unresolved": 0})

    def test_large_insertions_preserve_full_length(self):
        for length in (2, 80, 1001, 2500):
            with self.subTest(length=length):
                read = self.reference[:self.cut] + sequence(length, 51) + self.reference[self.cut:]
                response = self.analyze([read, program.reverse_complement(read)])
                self.assertEqual(response.status_code, 200, response.get_json())
                result = response.get_json()
                self.assertEqual(result["groups"][0]["net_length"], length)
                self.assertEqual(result["groups"][0]["reads"], 2)
                self.assertLess(result["evidence"][0]["raw_identity"], 1)
                self.assertEqual(result["evidence"][0]["identity"], 1)

    def test_short_reads_with_two_flanks_and_adapters(self):
        partial = self.reference[self.cut - 40:self.cut + 40]
        adapted = sequence(100, 333) + self.reference + sequence(100, 777)
        response = self.analyze([partial, adapted])
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["good_reads"], 2)
        self.assertEqual(response.get_json()["groups"][0]["net_length"], 0)

    def test_zero_window_includes_insertion_at_cut_boundary(self):
        read = self.reference[:self.cut] + "AC" + self.reference[self.cut:]
        response = self.analyze([read], indel_window=0)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["groups"][0]["net_length"], 2)

    def test_legacy_window_does_not_truncate_complete_anchored_event(self):
        read = (self.reference[:self.cut] + self.reference[self.cut + 1:self.cut + 20]
                + "C" + self.reference[self.cut + 20:])
        reads = [read, program.reverse_complement(read)]
        broad = self.analyze(reads, indel_window=30).get_json()
        narrow = self.analyze(reads, indel_window=3).get_json()
        self.assertEqual(broad["outcome_counts"], {"wt": 0, "in-frame": 2, "frameshift": 0, "unassigned": 0, "unresolved": 0})
        self.assertEqual(narrow["outcome_counts"], broad["outcome_counts"])
        self.assertEqual(narrow["groups"][0]["net_length"], 0)
        self.assertEqual(narrow["analysis_engine"], "anchored_edlib_v2")

    def test_narrow_window_keeps_complete_large_deletions_crossing_cut(self):
        for length in (30, 100, 300):
            with self.subTest(length=length):
                start = self.cut - length // 2
                read = self.reference[:start] + self.reference[start + length:]
                response = self.analyze([read, program.reverse_complement(read)], indel_window=3)
                self.assertEqual(response.status_code, 200, response.get_json())
                self.assertEqual(response.get_json()["groups"][0]["net_length"], -length)

    def test_noisy_end_clipping_does_not_discard_unambiguous_cut(self):
        data_dir = Path("tests/data")
        reference = program.clean_sequence((data_dir / "noisy_end_clipping_reference.fasta").read_text())
        guide = (data_dir / "noisy_end_clipping_guide.txt").read_text()
        reads = program.parse_reads((data_dir / "noisy_end_clipping.fastq").read_text())
        selected = reads[0]
        response = self.client.post("/api/analyze", data={"reference": reference, "guide": guide,
            "reads": fastq([selected.sequence])})
        self.assertEqual(response.status_code, 200, response.get_json())

    def test_reads_with_only_one_flank_are_not_called_wt(self):
        response = self.analyze([self.reference[:self.cut + 2], self.reference[self.cut:]])
        self.assertEqual(response.status_code, 400)
        stats = response.get_json()["filter_breakdown"]
        self.assertEqual(stats["rejected_anchors"] + stats["rejected_cut_site"], 2)

    def test_quality_threshold_is_unchanged(self):
        response = self.client.post("/api/analyze", data={"reference": self.reference,
            "cut_site": self.cut + 1, "reads": fastq([self.reference], "!")})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["filter_breakdown"]["rejected_quality"], 1)

    def test_quality_boundaries_and_invalid_characters(self):
        quality = "".join(chr(33 + index) for index in range(94))
        self.assertEqual(program.mean_phred_quality(quality), sum(range(94)) / 94)
        for char in (" ", "\x7f", "é"):
            with self.subTest(char=repr(char)), self.assertRaises(ValueError):
                program.parse_reads(fastq([self.reference], char))
        response = self.client.post("/api/analyze", data={"reference": self.reference,
            "cut_site": self.cut + 1, "reads": fastq([self.reference], "(")})
        self.assertEqual(response.status_code, 200, response.get_json())

    def test_off_target_reads_do_not_pass(self):
        response = self.analyze([sequence(500, seed) for seed in range(100, 150)])
        self.assertEqual(response.status_code, 400, response.get_json())
        self.assertEqual(response.get_json()["filter_breakdown"]["aligned"], 0)

    def test_substitution_noise_does_not_create_indels(self):
        rng = random.Random(81)
        reads = []
        for _ in range(80):
            reads.append("".join(rng.choice([b for b in "ACGT" if b != base])
                                 if rng.random() < 0.04 else base for base in self.reference))
        response = self.analyze(reads)
        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        self.assertGreaterEqual(result["good_reads"], 70)
        self.assertEqual(result["frameshift_reads"], 0)

    def test_default_includes_more_than_5000_reads(self):
        response = self.analyze([self.reference] * 5001)
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["good_reads"], 5001)
        self.assertEqual(result["filter_breakdown"]["not_analyzed_read_limit"], 0)

    def test_explicit_limit_samples_the_whole_file_and_reports_exclusions(self):
        edited = self.reference[:self.cut] + "AC" + self.reference[self.cut:]
        reads = [self.reference] * 100 + [edited] * 100
        response = self.analyze(reads, max_reads=40)
        result = response.get_json()
        self.assertEqual(result["analyzed_reads"], 40)
        self.assertEqual(result["filter_breakdown"]["not_analyzed_read_limit"], 160)
        self.assertEqual({group["net_length"] for group in result["groups"]}, {0, 2})
        self.assertEqual(result["parameters"]["sampling"], "random_seed_0")

    def test_wrapped_fastq_and_quality_lines_starting_with_at(self):
        reads = program.parse_reads("@wrapped\nACGT\nACGT\n+\n@@@@\nIIII\n@normal\nTGCA\n+\nIIII\n")
        self.assertEqual([read.sequence for read in reads], ["ACGTACGT", "TGCA"])
        for malformed in ("@a\nACGT\n+\nIII", "@a\nACGT\nwrong\nIIII", "@a\nACGT\n+\nIIIII"):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                program.parse_reads(malformed)

    def test_stream_parser_does_not_read_entire_upload(self):
        class LineOnlyStream(io.StringIO):
            def read(self, *args):
                raise AssertionError("Parser must iterate records instead of copying the upload")

        text = "\n@wrapped\r\nACGT\r\nACGT\r\n+\r\n@@@@\r\nIIII\r\n\n"
        reads = program.parse_reads(LineOnlyStream(text))
        self.assertEqual(reads, [program.Read("wrapped", "ACGTACGT", 35.5)])
        self.assertEqual(program.parse_reads(LineOnlyStream(">a\nACGT\n>b\nTGCA\n")),
                         [program.Read("a", "ACGT"), program.Read("b", "TGCA")])

    def test_invalid_fastq_has_explicit_error(self):
        response = self.client.post("/api/analyze", data={"reference": self.reference,
            "reads": "@broken\nACGT\n+\nIII"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("lengths differ", response.get_json()["error"])

    def test_long_read_over_old_matrix_limit_is_aligned(self):
        read = sequence(6500, 111) + self.reference + sequence(6500, 112)
        response = self.analyze([read])
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["good_reads"], 1)
        self.assertEqual(response.get_json()["groups"][0]["net_length"], 0)
        self.assertEqual(response.get_json()["filter_breakdown"]["rejected_resource"], 0)

    def test_large_insertion_over_old_matrix_limit_is_preserved(self):
        read = self.reference[:self.cut] + sequence(6000, 211) + self.reference[self.cut:]
        response = self.analyze([read])
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["groups"][0]["net_length"], 6000)

    def test_exceptional_read_does_not_abort_other_results(self):
        supported = self.reference[self.cut-80:self.cut+80]
        with patch.object(Anchored, "MAX_READ_LENGTH", 200_000):
            response = self.analyze([supported, self.reference * 200, supported])
        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        self.assertEqual(result["good_reads"], 2)
        self.assertEqual(result["filter_breakdown"]["processed"], 3)
        self.assertEqual(result["filter_breakdown"]["rejected_resource"], 1)
        self.assertTrue(result["warnings"])

    def test_high_alignment_score_uses_32_bit_fallback(self):
        import fast_alignment
        reference = sequence(2400, 21)
        engine = fast_alignment.FastAligner(reference)
        with patch.object(fast_alignment.parasail, 'sw_scan_profile_32',
                          wraps=fast_alignment.parasail.sw_scan_profile_32) as fallback:
            score = engine.score(reference)
        fallback.assert_called_once()
        self.assertFalse(score.saturated)
        self.assertEqual(score.score, 48000)

    def test_time_limit_is_explicit(self):
        with patch.object(program, "MAX_ANALYSIS_SECONDS", -1):
            response = self.analyze([self.reference])
        self.assertEqual(response.status_code, 422)
        self.assertIn("time limit", response.get_json()["error"])

    def test_repeated_partial_mapping_is_rejected(self):
        self.reference = sequence(100, 23) * 8
        self.cut = 450
        response = self.analyze([self.reference[:100]])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["filter_breakdown"]["rejected_anchors"], 1)

    def test_noisy_experimental_fragments_without_two_anchors_are_excluded(self):
        data_dir = Path(__file__).parent / "data"
        self.reference = program.clean_sequence((data_dir / "atg5_reference.fasta").read_text())
        self.cut = 516
        reads = json.loads((data_dir / "atg5_path_regressions.json").read_text(encoding="utf-8-sig"))
        ambiguous = self.analyze([reads["ambiguous_complex"]])
        self.assertEqual(ambiguous.status_code, 400)
        self.assertEqual(ambiguous.get_json()["filter_breakdown"]["rejected_anchors"], 1)
        # These noisy short fragments lack two gap-free anchors. The old
        # affine tie-breaking test remains below; it is not a target call.
        rejected = self.analyze([reads["tied_deletions"]])
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(rejected.get_json()["filter_breakdown"]["rejected_anchors"], 1)

    def test_native_check_detects_alternative_boundaries(self):
        unique = sequence(160, 501)
        engine = program.FastAligner(unique)
        self.assertFalse(engine.has_tied_boundaries(unique))
        repeated = program.FastAligner(unique + sequence(60, 502) + unique)
        self.assertTrue(repeated.has_tied_boundaries(unique))

    def test_reused_table_recovers_first_two_repeated_gap_paths(self):
        reference = sequence(50, 901) + "A" * 50 + sequence(70, 902)
        query = reference[:60] + reference[80:]
        engine = program.FastAligner(reference)
        path = engine.align(query, program.reverse_complement(query))
        recovered = engine.recover_paths(query, path)
        self.assertIsNotNone(recovered)
        aligner = program.PairwiseAligner(mode="global", match_score=2, mismatch_score=-3,
                                          open_gap_score=-6, extend_gap_score=-0.1)
        alternatives = list(islice(aligner.align(reference, query), 2))
        self.assertEqual(len(recovered), 2)
        for actual, expected in zip(recovered, alternatives):
            self.assertEqual((actual.reference, actual.read), (expected[0], expected[1]))

    def test_reused_score_traceback_matches_full_affine_on_noisy_edits(self):
        rng = random.Random(903)
        recoveries = []
        original = program.FastAligner.recover_paths
        def recorded(engine, query, path):
            result = original(engine, query, path)
            if result:
                recoveries.append(result)
            return result
        with patch.object(program.FastAligner, "recover_paths", new=recorded):
            for index in range(32):
                reference = sequence(360, 1000 + index)
                query = reference[20:150] + sequence(3 + index % 13, 1100 + index) + reference[155 + index % 30:340]
                query = "".join(rng.choice("ACGT") if rng.random() < 0.04 else base for base in query)
                if index % 5 == 0:
                    query = query[:17] + "N" + query[18:]
                if index % 3 == 0:
                    query = sequence(19, 1200 + index) + query + sequence(19, 1300 + index)
                strand = "antisense" if index % 2 else "sense"
                read = program.Read("noisy", program.reverse_complement(query) if index % 2 else query)
                expected = program.affine_alignment(reference, query, strand, read.name, 0, 180, 30)
                actual = program.best_orientation_alignment(reference, read, 0, 180)
                with self.subTest(index=index):
                    self.assertEqual(actual.ref_aligned, expected.ref_aligned)
                    self.assertEqual(actual.read_aligned, expected.read_aligned)
                    self.assertEqual(actual.ref_start, expected.ref_start)
                    self.assertEqual(actual.ambiguous_mapping, expected.ambiguous_mapping)
                    self.assertAlmostEqual(actual.score, expected.score)
                    self.assertEqual(program.call_indels(actual, 180, 30), program.call_indels(expected, 180, 30))
            self.assertGreater(len(recoveries), 0)

    def test_duplicates_keep_counts_without_calling_the_old_engine(self):
        reads = [sequence(80, seed) for seed in range(400, 700)] + [self.reference, self.reference]
        with patch.object(program, "best_orientation_alignment", wraps=program.best_orientation_alignment) as align:
            response = self.analyze(reads)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(align.call_count, 0)
        self.assertEqual(response.get_json()["groups"][0]["reads"], 2)
        self.assertEqual(response.get_json()["groups"][0]["example_reads"], ["read_300", "read_301"])

    def test_only_anchored_engine_is_used(self):
        read = self.reference[:self.cut] + sequence(10, 111) + self.reference[self.cut:]
        with patch.object(program, "best_orientation_alignment", side_effect=AssertionError("legacy engine used")):
            response = self.analyze([read])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["groups"][0]["net_length"], 10)
        self.assertEqual(response.get_json()["analysis_engine"], "anchored_edlib_v2")

    def wait_for_job(self, job_id, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = self.client.get(f"/api/analysis-jobs/{job_id}").get_json()
            if result["state"] in ("complete", "failed"):
                return result
            time.sleep(0.01)
        self.fail("Background job did not finish")

    def test_background_job_finishes_and_reports_progress(self):
        response = self.client.post("/api/analysis-jobs", data={"reference": self.reference,
            "cut_site": self.cut + 1, "fastq": (io.BytesIO(fastq([self.reference]).encode()), "test.fastq")})
        self.assertEqual(response.status_code, 202)
        result = self.wait_for_job(response.get_json()["job_id"])
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["result"]["good_reads"], 1)

    def test_background_failure_is_visible(self):
        response = self.client.post("/api/analysis-jobs", data={"reference": "invalid", "reads": "ACGT"})
        result = self.wait_for_job(response.get_json()["job_id"])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["status_code"], 400)
        self.assertIn("Unsupported sequence symbol", result["result"]["error"])

    def test_background_upload_of_11000_reads_preserves_all_counts(self):
        insertion = self.reference[:self.cut] + "AC" + self.reference[self.cut:]
        # Multiple sequences and both strands, with duplicates as in an amplicon library.
        reads = [self.reference, insertion, program.reverse_complement(self.reference),
                 program.reverse_complement(insertion)] * 2750
        response = self.client.post("/api/analysis-jobs", data={"reference": self.reference,
            "cut_site": self.cut + 1, "fastq": (io.BytesIO(fastq(reads).encode()), "11000.fastq")})
        self.addCleanup(response.request.environ["wsgi.input"].close)
        self.assertEqual(response.status_code, 202)
        # Check complete read accounting without a machine-dependent 10s benchmark.
        job = self.wait_for_job(response.get_json()["job_id"], timeout=60)
        self.assertEqual(job["state"], "complete", job)
        result = job["result"]
        self.assertEqual(job["processed"], 11000)
        self.assertEqual(result["parsed_reads"], 11000)
        self.assertEqual(result["good_reads"], 11000)
        self.assertEqual(result["outcome_counts"], {"wt": 5500, "in-frame": 0, "frameshift": 5500, "unassigned": 0, "unresolved": 0})
        self.assertEqual(sum(g["antisense_reads"] for g in result["groups"]), 5500)
        self.assertEqual(result["filter_breakdown"]["not_analyzed_read_limit"], 0)
        self.assertEqual(len(result["evidence"]), 2)  # One representative per supported allele.

    def test_background_job_has_its_own_deadline(self):
        with patch.object(program, "MAX_ANALYSIS_SECONDS", -1):
            response = self.client.post("/api/analysis-jobs", data={"reference": self.reference,
                "cut_site": self.cut + 1, "reads": fastq([self.reference])})
            job = self.wait_for_job(response.get_json()["job_id"])
        self.assertEqual(job["state"], "complete", job)

    def test_background_deadline_is_still_explicit_and_releases_capacity(self):
        with patch.dict(program.app.config, {"ANALYSIS_JOB_TIMEOUT_SECONDS": -1}):
            response = self.client.post("/api/analysis-jobs", data={"reference": self.reference, "cut_site": self.cut + 1,
                "reads": fastq([self.reference])})
            job = self.wait_for_job(response.get_json()["job_id"])
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["status_code"], 422)
        self.assertTrue(job["result"]["incomplete"])
        self.test_background_job_finishes_and_reports_progress()

    def test_background_invalid_utf8_is_reported_and_releases_capacity(self):
        response = self.client.post("/api/analysis-jobs", data={"reference": self.reference,
            "fastq": (io.BytesIO(b"\xff\xfe"), "invalid.fastq")})
        job = self.wait_for_job(response.get_json()["job_id"])
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["status_code"], 400)
        self.assertIn("UTF-8", job["result"]["error"])
        self.test_background_job_finishes_and_reports_progress()

    def test_unknown_job_has_retry_message(self):
        response = self.client.get("/api/analysis-jobs/missing")
        self.assertEqual(response.status_code, 404)
        self.assertIn("retry", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
