"""Send success receipts only when the hosted container enables usage counting."""
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
from contextlib import contextmanager
from threading import Lock, Thread
from datetime import datetime, timezone
from http.client import HTTPException
from time import sleep
from urllib.request import Request, urlopen
from uuid import UUID, uuid4


def opaque_id(value):
    try:
        identifier = UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None
    return identifier.hex if identifier.version == 4 else None


def make_receipt(form):
    return {
        "sample": opaque_id(form.get("usage_sample")) or uuid4().hex,
        "batch": opaque_id(form.get("usage_batch")),
        "month": datetime.now(timezone.utc).strftime("%Y-%m"),
    }


_replay_lock = Lock()
_replay_running = False


@contextmanager
def receipt_database():
    path = Path(os.environ.get('CLONEARDO_USAGE_OUTBOX', str(Path(tempfile.gettempdir()) / 'cloneardo-usage.sqlite3')))
    connection = sqlite3.connect(path, timeout=10)
    try:
        with connection:
            connection.execute('CREATE TABLE IF NOT EXISTS outbox (sample TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            yield connection
    finally:
        connection.close()


def replay_receipts():
    if os.environ.get('CLONEARDO_USAGE') != '1':
        return
    with receipt_database() as db:
        pending = list(db.execute('SELECT sample, payload FROM outbox LIMIT 16'))
    for sample, payload in pending:
        request = Request('http://usage.internal/completed', data=payload.encode(),
                          headers={'Content-Type': 'application/json'}, method='POST')
        for attempt in range(3):
            try:
                with urlopen(request, timeout=2) as response:
                    if response.status == 204:
                        with receipt_database() as db:
                            db.execute('DELETE FROM outbox WHERE sample = ?', (sample,))
                        break
            except (OSError, HTTPException):
                pass
            if attempt < 2:
                sleep(0.2 * (attempt + 1))
        else:
            logging.getLogger(__name__).warning('Usage receipt retained for replay after delivery failure')


def start_receipt_replay():
    global _replay_running
    if os.environ.get('CLONEARDO_USAGE') != '1':
        return
    with _replay_lock:
        if _replay_running:
            return
        _replay_running = True
    def replay():
        global _replay_running
        try:
            while os.environ.get('CLONEARDO_USAGE') == '1':
                # Event.wait is deliberately independent of the short retry sleep.
                from threading import Event
                Event().wait(30)
                try:
                    replay_receipts()
                except (OSError, sqlite3.Error):
                    logging.getLogger(__name__).exception('Usage replay will retry')
        finally:
            with _replay_lock:
                _replay_running = False
    Thread(target=replay, daemon=True).start()


def record_upload(form):
    if os.environ.get('CLONEARDO_USAGE') != '1':
        return
    receipt = make_receipt(form)
    with receipt_database() as db:
        db.execute('INSERT OR IGNORE INTO outbox VALUES (?, ?)', (receipt['sample'], json.dumps(receipt)))
    replay_receipts()
    start_receipt_replay()
