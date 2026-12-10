"""Audit sequencing controls with the current anchored pipeline and supplied designs.

Run with --inputs <FASTQ folder> --designs <SnapGene folder> --output <folder>.
Reported allele counts use the default 5% floor; hidden and unassigned reads are
accounted for separately. Retired affine-window instrumentation is not used.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import time

from Bio import SeqIO
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app

CONTROLS = [('D1','del1'),('WT','WT'),('D3','del3'),('D10','del10'),
            ('D30','del30'),('D100','del100'),('in1','ins1'),('in5','ins5'),('JUNK',None)]


def analyze(reference, guide, reads, name, cut):
    with app.app.app_context():
        response = app.app.make_response(app.run_analysis(reference, guide, reads,
            {'sample_name': name, 'cut_site': str(cut + 1)}, timeout_seconds=3600))
        return response.status_code, response.get_json()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--designs', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cut-site', type=int)
    parser.add_argument('--only', nargs='+', choices=[name for name, _ in CONTROLS])
    args = parser.parse_args()
    selected = [(name, design, args.inputs / f'{name}.rawdata.fastq') for name, design in CONTROLS
                if not args.only or name in args.only]
    if any(not path.is_file() for _, _, path in selected):
        parser.error('Missing input FASTQ(s); use --only to select the available controls.')
    wt = SeqIO.read(args.designs / 'EMX1_amp_WT.dna', 'snapgene')
    reference = app.clean_sequence(str(wt.seq))
    feature = next((f for f in wt.features if f.qualifiers.get('label') == ['sgRNA']), None)
    guide = app.clean_sequence(str(feature.extract(wt.seq))) if feature else ''
    try:
        cut, source = app.infer_cut_site(reference, guide, str(args.cut_site) if args.cut_site else None)
    except ValueError as exc:
        parser.error(str(exc))
    designs, perfect = {}, []
    for _, name, _ in selected:
        if name is None or name in designs:
            continue
        sequence = app.clean_sequence(str(SeqIO.read(args.designs / f'EMX1_amp_{name}.dna', 'snapgene').seq))
        net = len(sequence) - len(reference)
        effect = 'wt' if sequence == reference else 'in-frame' if net % 3 == 0 else 'frameshift'
        designs[name] = {'net': net, 'effect': effect}
        for strand, read in [('sense', sequence), ('antisense', app.reverse_complement(sequence))]:
            status, data = analyze(reference, guide, f'>design\n{read}\n', name, cut)
            observed = [(g['net_length'], g['effect'], g['read_count']) for g in data.get('groups', [])]
            perfect.append({'design': name, 'strand': strand, 'expected': designs[name],
                            'observed': observed, 'passed': status == 200 and observed == [(net, effect, 1)]})
    summary = {'engine': 'anchored_edlib_v2', 'cut_site': cut + 1, 'cut_site_source': source,
               'scope': 'Default major-allele reporting; no calling-window reclassification',
               'perfect_design_controls': perfect, 'files': []}
    args.output.mkdir(parents=True, exist_ok=True)
    for name, design, path in selected:
        started = time.perf_counter()
        with path.open(encoding='utf-8') as stream:
            status, data = analyze(reference, guide, stream, name, cut)
        groups = data.get('groups', [])
        net_counts = Counter()
        for group in groups:
            net_counts[group['net_length']] += group['read_count']
        entry = {'file': path.name, 'status': status, 'expected': designs.get(design),
                 'elapsed_seconds': round(time.perf_counter()-started, 3),
                 **{key: data.get(key) for key in ('analysis_engine','parsed_reads','good_reads','outcome_counts',
                    'displayed_reads','hidden_reads','unassigned_reads','filter_breakdown','screening','error')},
                 'reported_net_counts': dict(net_counts),
                 'reported_alleles': [{key: g[key] for key in ('net_length','effect','read_count','events','events_complete')}
                                     for g in groups]}
        if status == 200:
            assert sum(data['outcome_counts'].values()) == data['good_reads']
            assert data['displayed_reads'] + data['hidden_reads'] + data['unassigned_reads'] == data['good_reads']
        summary['files'].append(entry)
        (args.output / f'{name}.json').write_text(json.dumps(entry, indent=2)+'\n', encoding='utf-8')
        print(name, status, data.get('screening'), flush=True)
    (args.output / 'summary.json').write_text(json.dumps(summary, indent=2)+'\n', encoding='utf-8')
    if not all(row['passed'] for row in perfect):
        raise SystemExit('Some perfect-design controls failed; inspect summary.json.')


if __name__ == '__main__':
    main()
