"""Compare complete 11,000-distinct-read analyses in isolated processes.

python -B tests/benchmark_large_upload.py --baseline-ref HEAD --output large-upload.json
"""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.environ.get('CLONEARDO_BENCHMARK_ROOT', str(Path(__file__).resolve().parents[1])))
import app
from benchmark_snapshot import snapshot


def peak_memory_mib():
    if sys.platform != "win32":
        import resource
        divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / divisor, 1)
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "peak_working_set", "working_set", "peak_paged", "paged",
                "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile")]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return round(counters.peak_working_set / (1024 * 1024), 1)


def run_worker():
    program = app
    rng = random.Random(19)
    reference = "".join(rng.choice("ACGT") for _ in range(1200))
    started = time.perf_counter()
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as reads:
        for index in range(11000):
            # Unique adapter sequence; retain a complete, cut-spanning amplicon.
            barcode = "".join("ACGT"[(index >> shift) & 3] for shift in range(0, 16, 2))
            amplicon = reference if index % 2 == 0 else reference[:600] + "AC" + reference[600:]
            read = barcode + amplicon
            reads.write(f"@read_{index}\n{read}\n+\n{'I' * len(read)}\n")
        reads.seek(0)
        with program.app.app_context():
            response = program.app.make_response(program.run_analysis(
                reference, "", reads, {"cut_site": "601"}))
            result = response.get_json()
    seconds = round(time.perf_counter() - started, 3)
    for key in ("timestamp", "elapsed_seconds"):
        result.pop(key, None)
    assert response.status_code == 200, result
    assert result["parsed_reads"] == result["good_reads"] == 11000, result
    assert all(result['outcome_counts'].get(key, 0) == value for key, value in
               {'wt': 5500, 'in-frame': 0, 'frameshift': 5500, 'unresolved': 0, 'unassigned': 0}.items()), result
    assert sum(result['outcome_counts'].values()) == 11000
    assert result["filter_breakdown"]["not_analyzed_read_limit"] == 0
    return {"seconds": seconds, "peak_process_memory_mib": peak_memory_mib(),
            "parsed_reads": result["parsed_reads"], "accepted_reads": result["good_reads"],
            "outcome_counts": result["outcome_counts"],
            "alleles": sorted((g['net_length'], g['effect'], g['read_count']) for g in result['groups']),
            "source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(app.__file__).parent.glob('*.py')},
            "response_sha256": hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-ref")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument('--require-match', action='store_true')
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(run_worker()))
        return
    command = [sys.executable, "-B", __file__, "--worker"]
    current = json.loads(subprocess.check_output(command, text=True))
    report = {"synthetic_distinct_reads": 11000, "reference_bases": 1200, "current": current}
    if args.baseline_ref:
        try:
            with snapshot(args.baseline_ref) as (root, commit):
                baseline = json.loads(subprocess.check_output(command, text=True, cwd=root,
                    env={**os.environ, 'CLONEARDO_BENCHMARK_ROOT': str(root)}))
        except ValueError as exc:
            parser.error(str(exc))
        report.update(baseline_ref=args.baseline_ref, baseline_revision=commit, baseline=baseline,
                      calls_match=all(current[key] == baseline[key] for key in ('accepted_reads', 'outcome_counts', 'alleles')))
    print(json.dumps(report, indent=2))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.require_match and not report.get('calls_match'):
        raise SystemExit('Analysis calls differ; inspect the saved report.')


if __name__ == "__main__":
    main()
