import io
import json
import unittest
import tempfile
from unittest.mock import patch
from uuid import uuid4

from app import app
from usage import record_upload, replay_receipts, receipt_database


class HostedUsageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = patch.dict('os.environ', {'CLONEARDO_USAGE_OUTBOX': folder.name + '/receipts.sqlite3'})
        settings.start()
        self.addCleanup(settings.stop)

    @patch("usage.urlopen")
    @patch.dict("os.environ", {"CLONEARDO_USAGE": "0"})
    def test_local_runs_send_nothing(self, send):
        record_upload({})
        send.assert_not_called()

    @patch("usage.sleep")
    @patch("usage.urlopen")
    @patch.dict("os.environ", {"CLONEARDO_USAGE": "1"})
    def test_retry_reuses_receipt_and_sends_only_opaque_values(self, send, sleep):
        send.side_effect = OSError("offline")
        batch = uuid4()
        with self.assertLogs("usage", level="WARNING"):
            record_upload({"usage_batch": str(batch), "usage_sample": "not-an-id", "sample_name": "secret"})
        receipts = [json.loads(call.args[0].data) for call in send.call_args_list]
        self.assertEqual(receipts, [receipts[0]] * 3)
        self.assertEqual(set(receipts[0]), {"sample", "batch", "month"})
        self.assertEqual(receipts[0]["batch"], batch.hex)
        self.assertRegex(receipts[0]["sample"], r"^[0-9a-f]{32}$")
        with receipt_database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0], 1)
        send.side_effect = None
        send.return_value.__enter__.return_value.status = 204
        replay_receipts()
        self.assertEqual(json.loads(send.call_args.args[0].data), receipts[0])
        with receipt_database() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0], 0)

    @patch("app.record_upload")
    def test_sync_durable_upload_returns_receipt_for_gateway(self, record):
        identifier, batch = uuid4().hex, uuid4().hex
        with patch('app.run_analysis', return_value={}):
            response = app.test_client().post('/api/analyze',
                data={'fastq': (io.BytesIO(b'reads'), 'reads.fq'), 'usage_batch': batch},
                headers={'X-Cloneardo-Job-Id': identifier})
        self.assertEqual(response.status_code, 200)
        receipt = json.loads(response.headers['X-Cloneardo-Usage-Receipt'])
        self.assertEqual(receipt['sample'], identifier)
        self.assertEqual(receipt['batch'], batch)
        record.assert_not_called()

    @patch("app.record_upload")
    def test_sync_upload_excludes_demo_failed_and_text_only_runs(self, record):
        client = app.test_client()
        self.assertEqual(client.post("/api/analyze-example").status_code, 200)
        with patch("app.run_analysis", side_effect=[({}, 400), {}, {}]):
            def upload():
                return client.post("/api/analyze", data={"fastq": (io.BytesIO(b"reads"), "reads.fq")})
            self.assertEqual(upload().status_code, 400)
            self.assertEqual(client.post("/api/analyze", data={"reads": "inline"}).status_code, 200)
            record.assert_not_called()
            self.assertEqual(upload().status_code, 200)
            record.assert_called_once()
