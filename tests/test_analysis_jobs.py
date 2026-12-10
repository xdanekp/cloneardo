import io
import unittest
from queue import Queue
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from flask import Flask

from analysis_jobs import register_analysis_jobs


class AnalysisQueueTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, ANALYSIS_QUEUE_SIZE=2)
        self.client = self.app.test_client()
        self.started = Queue()
        self.gates = {}

        def analyze(reads_text, **kwargs):
            name = reads_text.read()
            self.started.put((name, reads_text))
            if name in self.gates and not self.gates[name].wait(5):
                raise TimeoutError("Test did not release job")
            if name == "broken":
                raise ValueError("Simulated analysis failure")
            return {"name": name}

        register_analysis_jobs(self.app, analyze)

    def hold(self, name):
        self.gates[name] = Event()
        self.addCleanup(self.gates[name].set)

    def submit(self, name):
        return self.client.post("/api/analysis-jobs", data={
            "fastq": (io.BytesIO(name.encode()), "file.fastq")})

    def accept(self, name):
        response = self.submit(name)
        self.assertEqual(response.status_code, 202)
        return response.get_json()["job_id"]

    def status(self, job_id):
        return self.client.get(f"/api/analysis-jobs/{job_id}").get_json()

    def started_stream(self, name):
        actual, stream = self.started.get(timeout=5)
        self.assertEqual(actual, name)
        return stream

    def test_fifo_positions_capacity_and_recovery_from_failure(self):
        self.hold("broken")
        self.hold("second")
        self.hold("third")
        broken = self.accept("broken")
        broken_stream = self.started_stream("broken")
        second = self.accept("second")
        third = self.accept("third")

        self.assertEqual(self.status(broken)["state"], "running")
        self.assertEqual(self.status(second)["state"], "queued")
        self.assertEqual(self.status(second)["queue_position"], 1)
        self.assertEqual(self.status(third)["queue_position"], 2)
        full = self.submit("extra")
        self.assertEqual(full.status_code, 429)
        self.assertIn("queue is full", full.get_json()["error"])

        with self.assertLogs(self.app.logger, level="ERROR"):
            self.gates["broken"].set()
            second_stream = self.started_stream("second")
        self.assertTrue(broken_stream.closed)
        self.assertEqual(self.status(broken)["state"], "failed")
        self.assertEqual(self.status(second)["state"], "running")
        self.assertEqual(self.status(third)["queue_position"], 1)
        extra = self.accept("extra")
        self.assertEqual(self.status(extra)["queue_position"], 2)

        self.gates["second"].set()
        self.started_stream("third")
        self.assertTrue(second_stream.closed)
        self.assertEqual(self.status(second)["result"], {"name": "second"})
        self.gates["third"].set()
        self.started_stream("extra")
        self.assertEqual(self.status(third)["state"], "complete")

    @patch("analysis_jobs.record_upload")
    def test_receipt_only_once_even_without_polling(self, record):
        # The next job starting means the single worker finished the preceding one.
        self.hold("barrier")
        first = self.accept("success")
        self.started.get(timeout=5)
        self.accept("barrier")
        self.started_stream("barrier")
        self.assertEqual(self.status(first)["state"], "complete")
        self.assertEqual(self.status(first)["state"], "complete")
        record.assert_called_once()
        self.gates["barrier"].set()

    def test_interrupted_upload_releases_its_reservation(self):
        self.app.config["ANALYSIS_QUEUE_SIZE"] = 0
        with patch("analysis_jobs.shutil.copyfileobj", side_effect=OSError("interrupted upload")):
            with self.assertRaises(OSError):
                self.submit("incomplete")
        self.accept("retry")
        self.started_stream("retry")

    @patch('analysis_jobs.record_upload')
    def test_durable_job_id_is_idempotent_and_expiration_is_enforced_on_get(self, record):
        identifier = uuid4().hex
        self.hold('held')
        def submit():
            return self.client.post('/api/analysis-jobs', data={'fastq': (io.BytesIO(b'held'), 'held.fq')},
                                    headers={'X-Cloneardo-Job-Id': identifier})
        self.assertEqual(submit().get_json()['job_id'], identifier)
        self.started_stream('held')
        self.assertEqual(submit().get_json()['job_id'], identifier)
        self.assertTrue(self.started.empty())
        self.gates['held'].set()
        self.hold('barrier')
        self.accept('barrier')
        self.started_stream('barrier')
        self.assertEqual(self.status(identifier)['state'], 'complete')
        self.assertEqual(self.status(identifier)['usage_receipt']['sample'], identifier)
        record.assert_not_called()
        with patch('analysis_jobs.monotonic', return_value=10**12):
            self.assertEqual(self.client.get(f'/api/analysis-jobs/{identifier}').status_code, 404)
