"""Deterministic known-truth controls; optionally compare a saved previous engine.

python tests/benchmark_correctness.py --output .test-deps/correctness-benchmark.json
Use --baseline path/to/anchored_engine.py to compare that version on identical reads.
This is a synthetic validation panel, not a real-data accuracy estimate.
"""
import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path
import random
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from anchored_engine import Anchored, rc


def controls():
    for seed in range(3):
        rng = random.Random(631 + seed)
        ref = ''.join(rng.choices('ACGT', k=1000))
        for net in (0, 1, 3, -3, -45, 101):
            allele = (ref[:500] + ''.join(rng.choices('ACGT', k=net)) + ref[500:]
                      if net > 0 else ref[:500] + ref[500-net:])
            for indel_noise in (False, True):
                reads = []
                for i in range(100):
                    parts = []
                    for base in allele:
                        if indel_noise and rng.random() < .005:
                            continue
                        if indel_noise and rng.random() < .005:
                            parts.append(rng.choice('ACGT'))
                        parts.append(rng.choice([b for b in 'ACGT' if b != base]) if rng.random() < .03 else base)
                    read = ''.join(parts)[rng.randrange(100):]
                    read = read[:len(read)-rng.randrange(1,100)]
                    reads.append((str(i), rc(read) if i % 2 else read, None))
                yield f'seed{seed}_net{net:+d}_indelnoise{int(indel_noise)}', ref, net, reads


def evaluate(engine, ref, expected, reads):
    started = time.perf_counter()
    result = engine(ref, 500).batch(reads)
    counts = Counter()
    for allele in result['alleles']:
        counts[allele['net']] += allele['reads']
    return {'seconds': round(time.perf_counter()-started, 4),
            'input': len(reads), 'accepted': result['informative'],
            'correct_net_reads': counts[expected],
            'wrong_net_reads': sum(n for net, n in counts.items() if net != expected),
            'unassigned': sum(result['unassigned'].values()),
            'net_counts': dict(counts), 'rejected': result['rejected']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    baseline = None
    if args.baseline:
        spec = importlib.util.spec_from_file_location('baseline', args.baseline)
        baseline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(baseline)
    rows = []
    for name, ref, net, reads in controls():
        row = {'name': name, 'expected_net': net, 'current': evaluate(Anchored, ref, net, reads)}
        if baseline:
            row['baseline'] = evaluate(baseline.Anchored, ref, net, reads)
        rows.append(row)
        print(name, row['current'], flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rows, indent=2)+'\n')


if __name__ == '__main__':
    main()
