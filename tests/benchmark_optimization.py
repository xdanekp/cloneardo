"""Profile the live pipeline or compare it with an explicit complete Git snapshot."""
import argparse
import cProfile
import hashlib
import json
from pathlib import Path
import pstats
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
from benchmark_snapshot import historical_analysis


def current_analysis(reference, reads, form):
    started = time.perf_counter()
    with Path(reads).open(encoding='utf-8') as stream, app.app.app_context():
        response = app.app.make_response(app.run_analysis(reference, form.get('guide', ''), stream, form))
        data = response.get_json()
    return {'status': response.status_code, 'result': data, 'seconds': time.perf_counter() - started,
            'source_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(app.__file__).parent.glob('*.py')}}


def calls(report):
    data = report['result']
    return {'status': report['status'], 'good_reads': data.get('good_reads'),
            'outcomes': data.get('outcome_counts'), 'screening': data.get('screening'),
            'alleles': sorted((g['net_length'], g['effect'], g['read_count']) for g in data.get('groups', []))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reads', type=Path)
    parser.add_argument('--reference', type=Path, default=Path(__file__).parent / 'data/atg5_reference.fasta')
    parser.add_argument('--guide', default='GCTTCAATTGCATCCTTAGA')
    parser.add_argument('--cut-site', type=int)
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--baseline-ref', help='Required for comparisons; use a revision available in git log')
    parser.add_argument('--require-match', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not args.profile and not args.baseline_ref:
        parser.error('Supply --baseline-ref explicitly, or use --profile for a current-only run.')
    reference = args.reference.read_text(encoding='utf-8')
    form = {'guide': args.guide, **({'cut_site': str(args.cut_site)} if args.cut_site else {})}
    if args.profile:
        profiler = cProfile.Profile()
        report = {'current': profiler.runcall(current_analysis, reference, args.reads, form)}
        pstats.Stats(profiler).strip_dirs().sort_stats('cumulative').print_stats(30)
    else:
        try:
            baseline = historical_analysis(args.baseline_ref, reference, args.reads, form)
        except ValueError as exc:
            parser.error(str(exc))
        current = current_analysis(reference, args.reads, form)
        report = {'baseline': baseline, 'current': current, 'calls_match': calls(baseline) == calls(current),
                  'speedup': baseline['seconds'] / max(current['seconds'], 1e-9)}
    print(json.dumps({k: v for k, v in report.items() if k not in ('current', 'baseline')}, indent=2))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    if args.require_match and not report.get('calls_match'):
        raise SystemExit('Analysis calls differ; inspect the saved report.')


if __name__ == '__main__':
    main()
