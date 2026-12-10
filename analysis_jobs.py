"""Bounded background analyses for the single-process Flask deployment."""
import io
import shutil
import tempfile
from collections import OrderedDict, deque
from threading import Lock, Thread
from time import monotonic
from uuid import uuid4

from flask import jsonify, request

from usage import record_upload, make_receipt, opaque_id


def register_analysis_jobs(app, analyze):
    app.config.setdefault("ANALYSIS_JOB_TIMEOUT_SECONDS", 3600)
    app.config.setdefault("ANALYSIS_QUEUE_SIZE", 8)
    jobs = {}
    pending = OrderedDict()
    finished = deque()
    lock = Lock()
    worker_running = False
    admitted = 0  # Includes uploads being copied, queued jobs and the running job.

    def prune_finished():
        cutoff = monotonic() - 3600
        while finished and (len(finished) > 32 or jobs[finished[0]]["finished"] < cutoff):
            del jobs[finished.popleft()]

    def update_progress(job_id, done, total):
        with lock:
            jobs[job_id].update(processed=done, total=total)

    def work(job_id, inputs, uploaded_file):
        try:
            with inputs["reads_text"], app.app_context():
                response = app.make_response(analyze(**inputs, progress=lambda done, total:
                    update_progress(job_id, done, total)))
                receipt = None
                if uploaded_file and response.status_code == 200:
                    if inputs['form'].get('_durable_job'):
                        receipt = make_receipt(inputs['form'])
                    else:
                        record_upload(inputs["form"])
                completion = {"state": "complete" if response.status_code == 200 else "failed",
                        "result": response.get_json(), "status_code": response.status_code}
                if receipt:
                    completion['usage_receipt'] = receipt
                return completion
        except Exception:
            app.logger.exception("Background analysis failed")
            return {"state": "failed", "status_code": 500,
                    "result": {"error": "Analysis failed unexpectedly. See the server log for details."}}

    def drain_queue():
        nonlocal worker_running, admitted
        while True:
            with lock:
                if not pending:
                    worker_running = False
                    return
                job_id, (inputs, uploaded_file) = pending.popitem(last=False)
                jobs[job_id]["state"] = "running"
            completion = work(job_id, inputs, uploaded_file)
            with lock:
                jobs[job_id].update(completion, finished=monotonic())
                finished.append(job_id)
                prune_finished()
                admitted -= 1

    @app.post("/api/analysis-jobs")
    def start_analysis():
        nonlocal worker_running, admitted
        if len(request.files.getlist('fastq')) > 1:
            return jsonify(error='Send one fastq file per analysis request; multiple files are not combined.'), 400
        durable_id = opaque_id(request.headers.get('X-Cloneardo-Job-Id'))
        job_id = durable_id or uuid4().hex
        with lock:
            if job_id in jobs:
                return jsonify(job_id=job_id), 202
            if admitted >= 1 + app.config["ANALYSIS_QUEUE_SIZE"]:
                return jsonify({"error": "The analysis queue is full. Please try again later."}), 429
            admitted += 1
            jobs[job_id] = {'state': 'uploading', 'processed': 0, 'total': None}
        reads = None
        try:
            uploaded = request.files.get("fastq")
            if uploaded:
                # The request stream closes when the upload response returns.
                # Keep an owned disk spool for the worker, not a decoded copy
                # of the entire FASTQ plus all its split quality lines.
                reads = tempfile.TemporaryFile(mode="w+b")
                shutil.copyfileobj(uploaded.stream, reads, length=1024 * 1024)
                reads.seek(0)
                reads = io.TextIOWrapper(reads, encoding="utf-8")
            else:
                reads = io.StringIO(request.form.get("reads", ""))
            parameters = request.form.to_dict()
            parameters.pop("reads", None)
            parameters.pop('_durable_job', None)
            if durable_id:
                parameters.update(_durable_job=True, usage_sample=durable_id)
            inputs = {"reference_text": request.form.get("reference", ""),
                      "guide_text": request.form.get("guide", ""), "reads_text": reads,
                      "form": parameters,
                      "timeout_seconds": app.config["ANALYSIS_JOB_TIMEOUT_SECONDS"]}
            with lock:
                prune_finished()
                if not worker_running:
                    Thread(target=drain_queue, daemon=True).start()
                    worker_running = True
                jobs[job_id] = {"state": "queued", "processed": 0, "total": None}
                pending[job_id] = (inputs, bool(uploaded))
        except Exception:
            with lock:
                admitted -= 1
                jobs.pop(job_id, None)
            if reads is not None:
                reads.close()
            raise
        return jsonify({"job_id": job_id}), 202

    @app.get("/api/analysis-jobs/<job_id>")
    def analysis_status(job_id):
        with lock:
            prune_finished()
            job = jobs.get(job_id)
            if job is None:
                return jsonify({"error": "Analysis expired or the server restarted. Please retry."}), 404
            payload = {key: value for key, value in job.items() if key != "finished"}
            if job_id in pending:
                payload["queue_position"] = list(pending).index(job_id) + 1
        return jsonify(payload)
